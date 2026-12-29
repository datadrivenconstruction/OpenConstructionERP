//! Room for the reads: how many run at once, where they calculate, and what memory they leave behind.

use std::{
    sync::{
        Arc,
        atomic::{AtomicU8, Ordering},
    },
    time::Duration,
};

use tokio::{runtime::Handle, sync::Semaphore, task::spawn_blocking, time};

use crate::Stop;

/// How long a read waits for a place. Python would take longer than this for what is waited for.
const PATIENCE: Duration = Duration::from_secs(5);
const TIDY: Duration = Duration::from_secs(5);

/// As many places as the reads have database connections. A read that has fetched its rows then never
/// holds them while it waits for a connection to fetch more.
pub struct Room {
    places: Arc<Semaphore>,
    /// How often free memory is still to be given back. Twice after the last read, because its answer
    /// may be on the way when the first turn comes.
    untidy: Arc<AtomicU8>,
}

impl Room {
    #[must_use]
    pub fn new(places: usize) -> Self {
        Self { places: Arc::new(Semaphore::new(places.max(1))), untidy: Arc::default() }
    }

    /// Run a read on a thread of its own, so that a long calculation holds up no other request.
    pub async fn run<T, F>(&self, read: F) -> Result<T, Stop>
    where
        T: Send + 'static,
        F: Future<Output = Result<T, Stop>> + Send + 'static,
    {
        let Ok(Ok(place)) = time::timeout(PATIENCE, self.places.clone().acquire_owned()).await else {
            return Err(Stop::Forward("too many reads at once"));
        };
        let (runtime, untidy) = (Handle::current(), self.untidy.clone());
        let work = move || {
            let _place = place;
            let done = runtime.block_on(read);
            untidy.store(2, Ordering::Relaxed);
            done
        };
        spawn_blocking(work).await.unwrap_or(Err(Stop::Forward("the handler panicked")))
    }

    /// Give memory back for as long as the server runs, after reads only.
    pub async fn keep_tidy(&self) {
        loop {
            time::sleep(TIDY).await;
            let turn = self.untidy.fetch_update(Ordering::Relaxed, Ordering::Relaxed, |left| left.checked_sub(1));
            if turn.is_ok() {
                let _ = spawn_blocking(give_back).await;
            }
        }
    }
}

/// Say how much memory is in use.
#[cfg(all(target_os = "linux", target_env = "gnu"))]
#[allow(unsafe_code)]
pub fn held(what: &str) {
    // SAFETY: the function takes no pointer and may be called from any thread.
    let info = unsafe { libc::mallinfo2() };
    let kb = |bytes: usize| bytes / 1024;
    tracing::info!(what, used_kb = kb(info.uordblks + info.hblkhd), free_kb = kb(info.fordblks), "held");
}

#[cfg(not(all(target_os = "linux", target_env = "gnu")))]
pub const fn held(_: &str) {}

/// Hand free memory back to the system. The allocator of glibc keeps it otherwise.
#[cfg(all(target_os = "linux", target_env = "gnu"))]
#[allow(unsafe_code)]
pub fn give_back() {
    // SAFETY: the function takes no pointer and may be called from any thread.
    unsafe {
        libc::malloc_trim(0);
    }
}

#[cfg(not(all(target_os = "linux", target_env = "gnu")))]
pub const fn give_back() {}

#[cfg(test)]
mod tests {
    use std::{sync::atomic::AtomicUsize, time::Instant};

    use super::*;

    #[tokio::test]
    async fn a_calculation_holds_up_nobody() {
        let room = Room::new(1);
        let started = Instant::now();
        let long = room.run(async {
            std::thread::sleep(Duration::from_millis(600));
            Ok(())
        });
        let other = async {
            time::sleep(Duration::from_millis(20)).await;
            started.elapsed()
        };
        let (long, other) = tokio::join!(long, other);
        assert!(long.is_ok());
        assert!(other < Duration::from_millis(400), "{other:?}");
    }

    #[tokio::test]
    async fn only_so_many_run_at_once() {
        let room = Arc::new(Room::new(3));
        let (now, most) = (Arc::new(AtomicUsize::new(0)), Arc::new(AtomicUsize::new(0)));
        let reads: Vec<_> = (0..12)
            .map(|_| {
                let (room, now, most) = (room.clone(), now.clone(), most.clone());
                tokio::spawn(async move {
                    let read = async move {
                        most.fetch_max(now.fetch_add(1, Ordering::SeqCst) + 1, Ordering::SeqCst);
                        time::sleep(Duration::from_millis(20)).await;
                        now.fetch_sub(1, Ordering::SeqCst);
                        Ok(())
                    };
                    room.run(read).await.is_ok()
                })
            })
            .collect();
        for read in reads {
            assert!(read.await.unwrap());
        }
        assert_eq!(most.load(Ordering::SeqCst), 3);
    }

    #[tokio::test]
    async fn a_panic_goes_to_python_and_frees_the_place() {
        let room = Room::new(1);
        let broken = room.run(async { if true { panic!("on purpose") } else { Ok(()) } }).await;
        assert!(matches!(broken, Err(Stop::Forward(_))));
        assert!(room.run(async { Ok(()) }).await.is_ok());
    }
}
