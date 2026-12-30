//! What a ported route can say: an answer, a refusal, or "let Python answer".

use http::{HeaderName, HeaderValue, StatusCode, header};
use serde::Serialize;
use serde_json::Value;

/// The result of a ported route.
pub type Outcome = Result<Reply, Stop>;

/// A successful JSON answer.
#[derive(Debug)]
pub struct Reply {
    pub status: StatusCode,
    pub body: Vec<u8>,
    /// Whether the answer names JSON as its type.
    pub typed: bool,
    /// What this answer says beside the headers every answer has.
    pub headers: Vec<(HeaderName, HeaderValue)>,
}

impl Reply {
    /// Answer 200 with `value` as compact JSON, the form Python writes.
    pub fn json<T: Serialize>(value: &T) -> Outcome {
        match serde_json::to_vec(value) {
            Ok(body) => Ok(Self { status: StatusCode::OK, body, typed: true, headers: Vec::new() }),
            Err(_) => Err(Stop::Forward("the answer could not be written as JSON")),
        }
    }

    /// The same answer as 201, for something that is new.
    #[must_use]
    pub fn created(mut self) -> Self {
        self.status = StatusCode::CREATED;
        self
    }

    /// 204 of a route that returns `Response(status_code=204)`.
    #[must_use]
    pub const fn empty() -> Self {
        Self { status: StatusCode::NO_CONTENT, body: Vec::new(), typed: false, headers: Vec::new() }
    }

    /// 204 of a route that returns nothing. FastAPI then still names a type.
    #[must_use]
    pub const fn nothing() -> Self {
        Self { status: StatusCode::NO_CONTENT, body: Vec::new(), typed: true, headers: Vec::new() }
    }
}

/// A refusal in the error format of the API: `{"detail": ...}`, a text or an object with a code.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refusal {
    pub status: StatusCode,
    pub detail: Value,
    pub headers: Vec<(HeaderName, HeaderValue)>,
}

impl Refusal {
    #[must_use]
    pub fn new(status: StatusCode, detail: impl Into<Value>) -> Self {
        Self { status, detail: detail.into(), headers: Vec::new() }
    }

    /// 401 with a reason.
    #[must_use]
    pub fn unauthorized(detail: impl Into<Value>) -> Self {
        Self::new(StatusCode::UNAUTHORIZED, detail)
    }

    /// 401 for a request that carries no credentials.
    #[must_use]
    pub fn not_authenticated() -> Self {
        let mut refusal = Self::unauthorized("Not authenticated");
        refusal.headers.push((header::WWW_AUTHENTICATE, HeaderValue::from_static("Bearer")));
        refusal
    }

    /// The JSON body.
    #[must_use]
    pub fn body(&self) -> Vec<u8> {
        serde_json::json!({ "detail": self.detail }).to_string().into_bytes()
    }
}

/// Why a route did not answer 200.
#[derive(Debug)]
pub enum Stop {
    /// A refusal that is certain to be the one Python gives.
    Refuse(Refusal),
    /// Not certain: Python answers. The text goes to the log, so it must not carry request data.
    Forward(&'static str),
}

impl From<Refusal> for Stop {
    fn from(refusal: Refusal) -> Self {
        Self::Refuse(refusal)
    }
}

/// The reason of a [`Stop::Forward`] when the database cannot be reached at all.
pub const DATABASE_DOWN: &str = "the database cannot be reached";

fn is_down(error: &sqlx::Error) -> bool {
    match error {
        sqlx::Error::PoolTimedOut | sqlx::Error::PoolClosed | sqlx::Error::Io(_) | sqlx::Error::Tls(_) => true,
        // No room for a connection, or the server is starting or stopping.
        sqlx::Error::Database(error) => {
            error.code().is_some_and(|code| code.starts_with("53") || code.starts_with("57P"))
        }
        _ => false,
    }
}

impl From<sqlx::Error> for Stop {
    fn from(error: sqlx::Error) -> Self {
        tracing::warn!(%error, "database query failed, the request goes to Python");
        Self::Forward(if is_down(&error) { DATABASE_DOWN } else { "database error" })
    }
}
