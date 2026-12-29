//! Rows taken one by one.

use futures_util::{Stream, TryStreamExt};

use crate::Stop;

/// Hand every row of `query.fetch(pool)` to `take` as it arrives, so that only what `take` keeps
/// stays in memory.
pub async fn each<R>(
    rows: impl Stream<Item = Result<R, sqlx::Error>>,
    mut take: impl FnMut(R) -> Result<(), Stop>,
) -> Result<(), Stop> {
    let mut rows = std::pin::pin!(rows);
    while let Some(row) = rows.try_next().await? {
        take(row)?;
    }
    Ok(())
}
