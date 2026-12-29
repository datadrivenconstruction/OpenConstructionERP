//! The list envelope: `items`, `total`, `limit`, `offset`.

use serde::Serialize;

use crate::Stop;

/// One page of a list.
#[derive(Debug, Serialize)]
pub struct Page<T> {
    pub items: Vec<T>,
    pub total: i64,
    pub limit: i64,
    pub offset: i64,
}

/// The `limit` and `offset` of a request.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PageQuery {
    pub limit: i64,
    pub offset: i64,
}

impl PageQuery {
    /// Read both from the query. A value outside the limits is Python's to refuse, because the
    /// 422 body is written by its validation library.
    pub fn read(limit: Option<&str>, offset: Option<&str>, default: i64, max: i64) -> Result<Self, Stop> {
        let limit = whole(limit, default)?;
        let offset = whole(offset, 0)?;
        if limit < 1 || limit > max {
            return Err(Stop::Forward("page outside the limits"));
        }
        Ok(Self { limit, offset })
    }
}

fn whole(value: Option<&str>, default: i64) -> Result<i64, Stop> {
    match value {
        None => Ok(default),
        Some(text) if !text.is_empty() && text.len() < 18 && text.bytes().all(|b| b.is_ascii_digit()) => {
            text.parse().map_err(|_| Stop::Forward("page is not a number"))
        }
        Some(_) => Err(Stop::Forward("page is not a number")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defaults_and_limits() {
        assert_eq!(PageQuery::read(None, None, 50, 100).unwrap(), PageQuery { limit: 50, offset: 0 });
        assert_eq!(PageQuery::read(Some("10"), Some("20"), 50, 100).unwrap(), PageQuery { limit: 10, offset: 20 });
        for bad in ["0", "101", "-1", "1.0", "", " 5", "x"] {
            assert!(matches!(PageQuery::read(Some(bad), None, 50, 100), Err(Stop::Forward(_))), "{bad}");
        }
    }
}
