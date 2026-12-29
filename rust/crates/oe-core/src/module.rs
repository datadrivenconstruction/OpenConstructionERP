//! How a module states which routes it owns.

use std::{future::Future, pin::Pin, sync::Arc, time::Duration};

use sqlx::PgPool;

use crate::{Outcome, Principal, Role, Settings, Stop};

/// What a route has at hand while it answers.
#[derive(Clone)]
pub struct Ctx {
    pub pool: PgPool,
    pub settings: Arc<Settings>,
    /// The language of the answer, as in the `Content-Language` header.
    pub language: &'static str,
    path: Vec<(&'static str, String)>,
    query: Vec<(String, String)>,
}

impl Ctx {
    #[must_use]
    pub fn new(
        pool: PgPool,
        settings: Arc<Settings>,
        language: &'static str,
        path: Vec<(&'static str, String)>,
        query: &str,
    ) -> Self {
        let query = form_urlencoded::parse(query.as_bytes()).into_owned().collect();
        Self { pool, settings, language, path, query }
    }

    /// A query value. When a name is repeated the last one counts, as in Python.
    #[must_use]
    pub fn query(&self, name: &str) -> Option<&str> {
        self.query.iter().rev().find(|(key, _)| key == name).map(|(_, value)| value.as_str())
    }

    /// An id from the path. Any other text there may belong to a sibling route of the Python
    /// server, so it is forwarded.
    pub fn id(&self, name: &str) -> Result<&str, Stop> {
        let value = self.path.iter().find(|(key, _)| *key == name).map(|(_, value)| value.as_str());
        let canonical =
            |id: &&str| uuid::Uuid::parse_str(id).is_ok_and(|parsed| parsed.hyphenated().to_string() == **id);
        value.filter(canonical).ok_or(Stop::Forward("the path does not carry an id"))
    }
}

/// Who may call a route.
#[derive(Debug, Clone, Copy)]
pub enum Access {
    /// Any signed-in user.
    SignedIn,
    /// Users whose role holds the permission. `role` is the default from the Python module.
    Permission { key: &'static str, role: Role },
}

/// Whether a route answers here unless the configuration says otherwise.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    On,
    /// Built and compared, but Python keeps answering until `OE_RUST_ON` names it.
    Off,
}

pub type Handler = Arc<dyn Fn(Ctx, Principal) -> Pin<Box<dyn Future<Output = Outcome> + Send>> + Send + Sync + 'static>;

/// One ported route. All are `GET`.
#[derive(Clone)]
pub struct Route {
    pub name: &'static str,
    /// The full path; a parameter is written `{name}`.
    pub path: &'static str,
    pub access: Access,
    pub state: State,
    pub handler: Handler,
    /// See [`Module::warming`].
    pub warm: Option<Duration>,
}

/// A ported module, named like the Python module.
#[derive(Clone)]
pub struct Module {
    pub name: &'static str,
    pub routes: Vec<Route>,
}

impl Module {
    #[must_use]
    pub fn new(name: &'static str) -> Self {
        Self { name, routes: Vec::new() }
    }

    /// Add a `GET` route. The handler gets the signed-in user, so sign-in cannot be forgotten.
    #[must_use]
    pub fn get<F, R>(mut self, name: &'static str, path: &'static str, access: Access, state: State, handler: F) -> Self
    where
        F: Fn(Ctx, Principal) -> R + Send + Sync + 'static,
        R: Future<Output = Outcome> + Send + 'static,
    {
        let handler: Handler = Arc::new(move |ctx, user| Box::pin(handler(ctx, user)));
        self.routes.push(Route { name, path, access, state, handler, warm: None });
        self
    }

    /// For the route added last: reading it also fills a cache in the Python process that other
    /// Python routes rely on. The request is repeated there in the background, at most this often.
    #[must_use]
    pub fn warming(mut self, every: Duration) -> Self {
        if let Some(route) = self.routes.last_mut() {
            route.warm = Some(every);
        }
        self
    }
}
