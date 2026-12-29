//! What big reads cost in memory, alone in this process so that the numbers are theirs.
#![cfg(all(target_os = "linux", target_env = "gnu"))]

use std::{fs, io::Write, sync::Arc, time::Duration};

use oe_core::{
    Stop,
    room::{Room, give_back},
};
use serde_json::{Map, Value};

/// A line of `/proc/self/status` in MB.
fn mb(name: &str) -> u64 {
    let status = fs::read_to_string("/proc/self/status").unwrap();
    let line = status.lines().find_map(|line| line.strip_prefix(name)).unwrap();
    line.trim_matches([':', ' ', '\t']).split(' ').next().unwrap().parse::<u64>().unwrap() / 1024
}

/// Rows read, held during another query and written as JSON.
async fn read() -> Result<usize, Stop> {
    let row: Map<String, Value> = (0..30).map(|n| (format!("a field {n}"), format!("its value {n}").into())).collect();
    let row = serde_json::to_string(&row).unwrap();
    let rows: Vec<Value> = (0..2000).map(|_| serde_json::from_str(&row).unwrap()).collect();
    tokio::time::sleep(Duration::from_millis(300)).await;
    Ok(serde_json::to_vec(&rows).unwrap().len())
}

/// The highest memory during three rounds of 16 reads at once, and what is left after them.
async fn load(room: Option<Arc<Room>>) -> (u64, u64) {
    fs::write("/proc/self/clear_refs", "5").unwrap();
    for _ in 0..3 {
        let reads: Vec<_> = (0..16)
            .map(|_| {
                let room = room.clone();
                tokio::spawn(async move {
                    match room {
                        Some(room) => room.run(read()).await.is_ok(),
                        None => read().await.is_ok(),
                    }
                })
            })
            .collect();
        for read in reads {
            assert!(read.await.unwrap());
        }
    }
    (mb("VmHWM"), mb("VmRSS"))
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn big_reads_leave_no_memory_behind() {
    let start = mb("VmRSS");
    let (highest, left) = load(Some(Arc::new(Room::new(4)))).await;
    give_back();
    let tidy = mb("VmRSS");
    let (highest_free, left_free) = load(None).await;
    give_back();
    let tidy_free = mb("VmRSS");
    let told = format!(
        "memory in MB: {start} at the start; four places: {highest} at most, {left} after, {tidy} given back; \
         no limit: {highest_free} at most, {left_free} after, {tidy_free} given back\n"
    );
    // Straight to the log, also when the test passes.
    std::io::stderr().write_all(told.as_bytes()).unwrap();
    assert!(highest * 2 < highest_free, "{told}");
    assert!(tidy < start + 24 && tidy_free < start + 24, "{told}");
}
