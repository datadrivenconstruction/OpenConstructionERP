//! Holds the shared part of a slow read for a moment. What only one user may see stays out of it.

use std::{
    sync::Arc,
    time::{Duration, Instant},
};

use tokio::sync::Mutex;

use crate::Stop;

/// How long a caller waits for another one to finish the read before Python has to answer.
const PATIENCE: Duration = Duration::from_secs(2);

struct Held<T> {
    since: Instant,
    writes: u64,
    value: Arc<T>,
}

pub struct Cache<T> {
    keep: Duration,
    held: Mutex<Option<Held<T>>>,
}

impl<T> Cache<T> {
    #[must_use]
    pub const fn new(keep: Duration) -> Self {
        Self { keep, held: Mutex::const_new(None) }
    }

    /// The held value, or the result of `load`, which runs once however many callers wait.
    /// `writes` is [`crate::Ctx::writes`]: a value read before the last known write is not used.
    pub async fn get(&self, writes: u64, load: impl Future<Output = Result<T, Stop>>) -> Result<Arc<T>, Stop> {
        let held = tokio::time::timeout(PATIENCE, self.held.lock()).await;
        let mut held = held.map_err(|_| Stop::Forward("waited too long for a shared read"))?;
        if let Some(held) = held.as_ref()
            && held.writes >= writes
            && held.since.elapsed() < self.keep
        {
            return Ok(held.value.clone());
        }
        let since = Instant::now();
        let value = Arc::new(load.await?);
        *held = Some(Held { since, writes, value: value.clone() });
        Ok(value)
    }
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::{AtomicU32, Ordering};

    use super::*;

    #[tokio::test]
    async fn reads_once_until_a_write_or_the_time_is_up() {
        let reads = AtomicU32::new(0);
        let read = || async {
            tokio::time::sleep(Duration::from_millis(5)).await;
            Ok(reads.fetch_add(1, Ordering::Relaxed))
        };
        let cache = Cache::new(Duration::from_millis(300));
        let (a, b, c) = tokio::join!(cache.get(1, read()), cache.get(1, read()), cache.get(0, read()));
        assert_eq!((*a.unwrap(), *b.unwrap(), *c.unwrap()), (0, 0, 0));
        assert_eq!(*cache.get(2, read()).await.unwrap(), 1);
        tokio::time::sleep(Duration::from_millis(350)).await;
        assert_eq!(*cache.get(2, read()).await.unwrap(), 2);
    }

    #[tokio::test]
    async fn a_failed_read_is_not_held() {
        let cache = Cache::new(Duration::from_secs(60));
        assert!(cache.get(0, async { Err(Stop::Forward("no")) }).await.is_err());
        assert_eq!(*cache.get(0, async { Ok(5) }).await.unwrap(), 5);
    }
}
