//! Room for the reads: how many run at once, where they calculate, and what memory they leave behind.

use std::{
    cell::Cell,
    sync::{
        Arc,
        atomic::{AtomicU8, Ordering},
    },
    time::Duration,
};

use tokio::{
    runtime::Handle,
    sync::{OwnedSemaphorePermit, Semaphore},
    task::spawn_blocking,
    time,
};

use crate::Stop;

/// How long a read waits for a place. Python would take longer than this for what is waited for.
const PATIENCE: Duration = Duration::from_secs(5);
const TIDY: Duration = Duration::from_secs(5);
const FULL: Stop = Stop::Forward("too many reads at once");

/// The places a read holds until it is done.
struct Held {
    places: Arc<Semaphore>,
    big: Arc<Semaphore>,
    place: Cell<Option<OwnedSemaphorePermit>>,
    big_place: Cell<Option<OwnedSemaphorePermit>>,
}

tokio::task_local! {
    static HELD: Held;
}

async fn take(places: &Arc<Semaphore>) -> Result<OwnedSemaphorePermit, Stop> {
    match time::timeout(PATIENCE, places.clone().acquire_owned()).await {
        Ok(Ok(place)) => Ok(place),
        _ => Err(FULL),
    }
}

/// Called by a read that has found out that its answer is long, before it fetches the rows for it.
/// Such reads get half of the places at most. Until it is their turn they wait without a place, so
/// a short read never waits for all of them.
pub async fn big() -> Result<(), Stop> {
    let Ok((places, big)) = HELD.try_with(|held| {
        held.place.take();
        (held.places.clone(), held.big.clone())
    }) else {
        return Ok(());
    };
    let big_place = take(&big).await?;
    let place = take(&places).await?;
    HELD.with(|held| {
        held.big_place.set(Some(big_place));
        held.place.set(Some(place));
    });
    Ok(())
}

/// As many places as the reads have database connections. A read that has fetched its rows then never
/// holds them while it waits for a connection to fetch more.
pub struct Room {
    places: Arc<Semaphore>,
    /// The part of them that is open to [`big`] reads.
    big: Arc<Semaphore>,
    /// How often free memory is still to be given back. Twice after the last read, because its answer
    /// may be on the way when the first turn comes.
    untidy: Arc<AtomicU8>,
}

impl Room {
    #[must_use]
    pub fn new(places: usize) -> Self {
        Self {
            places: Arc::new(Semaphore::new(places.max(1))),
            big: Arc::new(Semaphore::new((places / 2).max(1))),
            untidy: Arc::default(),
        }
    }

    /// Run a read on a thread of its own, so that a long calculation holds up no other request.
    pub async fn run<T, F>(&self, read: F) -> Result<T, Stop>
    where
        T: Send + 'static,
        F: Future<Output = Result<T, Stop>> + Send + 'static,
    {
        let held = Held {
            place: Cell::new(Some(take(&self.places).await?)),
            big_place: Cell::default(),
            places: self.places.clone(),
            big: self.big.clone(),
        };
        let (runtime, untidy) = (Handle::current(), self.untidy.clone());
        let work = move || {
            let done = runtime.block_on(HELD.scope(held, read));
            untidy.store(2, Ordering::Relaxed);
            done
        };
        spawn_blocking(work).await.unwrap_or(Err(Stop::Forward("the handler panicked")))
    }

    /// Say that work outside of the reads has left free memory behind.
    pub fn untidy(&self) {
        self.untidy.store(2, Ordering::Relaxed);
    }

    /// Give memory back for as long as the server runs, after such work only.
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

/// Keep long texts out of the heap, so that their memory goes back as soon as they are dropped. Left
/// alone, glibc raises this limit to the longest text it has seen. Call it before any thread starts.
#[cfg(all(target_os = "linux", target_env = "gnu"))]
#[allow(unsafe_code)]
pub fn fix_limits() {
    const LIMIT: libc::c_int = 256 * 1024;
    // SAFETY: the function takes two numbers, and no other thread runs yet.
    unsafe {
        libc::mallopt(libc::M_MMAP_THRESHOLD, LIMIT);
        libc::mallopt(libc::M_TRIM_THRESHOLD, LIMIT);
    }
}

#[cfg(not(all(target_os = "linux", target_env = "gnu")))]
pub const fn fix_limits() {}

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
    async fn big_reads_leave_places_for_the_others() {
        let room = Arc::new(Room::new(4));
        let (now, most) = (Arc::new(AtomicUsize::new(0)), Arc::new(AtomicUsize::new(0)));
        let reads: Vec<_> = (0..12)
            .map(|_| {
                let (room, now, most) = (room.clone(), now.clone(), most.clone());
                tokio::spawn(async move {
                    let read = async move {
                        big().await?;
                        most.fetch_max(now.fetch_add(1, Ordering::SeqCst) + 1, Ordering::SeqCst);
                        time::sleep(Duration::from_millis(100)).await;
                        now.fetch_sub(1, Ordering::SeqCst);
                        Ok(())
                    };
                    room.run(read).await.is_ok()
                })
            })
            .collect();
        time::sleep(Duration::from_millis(50)).await;
        let started = Instant::now();
        assert!(room.run(async { Ok(()) }).await.is_ok());
        let waited = started.elapsed();
        for read in reads {
            assert!(read.await.unwrap());
        }
        assert_eq!(most.load(Ordering::SeqCst), 2);
        assert!(waited < Duration::from_millis(100), "{waited:?}");
        assert!(big().await.is_ok(), "outside a room there is nothing to wait for");
    }

    #[tokio::test]
    async fn a_panic_goes_to_python_and_frees_the_place() {
        let room = Room::new(1);
        let broken = room.run(async { if true { panic!("on purpose") } else { Ok(()) } }).await;
        assert!(matches!(broken, Err(Stop::Forward(_))));
        assert!(room.run(async { Ok(()) }).await.is_ok());
    }
}
