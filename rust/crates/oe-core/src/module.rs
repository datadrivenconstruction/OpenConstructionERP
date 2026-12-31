//! How a module states which routes it owns.

use std::{borrow::Cow, future::Future, pin::Pin, sync::Arc, time::Duration};

use http::{Method, StatusCode};
use serde::de::DeserializeOwned;

use crate::{
    Amounts, Body, Change, Db, Download, Input, Outcome, Principal, Reply, Rule, Settings, Stop, Texts, Upload,
    Written,
    permissions::Export,
    text::is_id,
    write::{Ready, WriteHandler},
};

/// What a route has at hand while it answers.
#[derive(Clone)]
pub struct Ctx {
    pub pool: Db,
    pub settings: Arc<Settings>,
    /// What the Python server states about itself.
    pub state: Arc<Export>,
    /// The language of the answer, as in the `Content-Language` header.
    pub language: &'static str,
    /// How many writes to the module Python has answered through this server, for [`crate::Cache`].
    pub writes: u64,
    /// The header as sent, for an answer that knows other languages than the interface.
    pub accept_language: Option<String>,
    /// The tag of the answer the caller has, for a route that tags its answers.
    pub if_none_match: Option<String>,
    path: Vec<(&'static str, String)>,
    query: Vec<(String, String)>,
}

impl Ctx {
    #[must_use]
    pub fn new(
        pool: Db,
        settings: Arc<Settings>,
        state: Arc<Export>,
        language: &'static str,
        path: Vec<(&'static str, String)>,
        query: &str,
    ) -> Self {
        let query = form_urlencoded::parse(query.as_bytes()).into_owned().collect();
        Self { pool, settings, state, language, accept_language: None, if_none_match: None, writes: 0, path, query }
    }

    /// Whether the user holds a permission, for an answer that says so. The permission a route
    /// needs belongs into its [`Access`].
    pub fn holds(&self, user: &Principal, permission: &str) -> Result<bool, Stop> {
        match self.settings.matrix.check(&self.state, &user.role, permission) {
            Ok(()) => Ok(true),
            Err(Stop::Refuse(_)) => Ok(false),
            Err(unsure) => Err(unsure),
        }
    }

    /// A query value. When a name is repeated the last one counts, as in Python.
    #[must_use]
    pub fn query(&self, name: &str) -> Option<&str> {
        self.query.iter().rev().find(|(key, _)| key == name).map(|(_, value)| value.as_str())
    }

    /// Every value of a parameter that may be given more than once, in the order sent.
    #[must_use]
    pub fn queries(&self, name: &str) -> Vec<&str> {
        self.query.iter().filter(|(key, _)| key == name).map(|(_, value)| value.as_str()).collect()
    }

    /// A JSON file Python ships in its code, such as `core/country_data/late_payment.json`, see
    /// [`crate::registry`]. It is read once and shared.
    pub fn registry<T: DeserializeOwned + Send + Sync + 'static>(
        &self,
        name: impl Into<Cow<'static, str>>,
    ) -> Result<Arc<T>, Stop> {
        self.settings.registries.read(&self.state, name)
    }

    /// The texts of a bundle in the language of the answer, see [`Texts::open`].
    pub fn texts(&self, bundle: &str) -> Result<Texts, Stop> {
        self.texts_in(bundle, self.language)
    }

    /// The texts of a bundle in another language, for a route that is asked for one.
    pub fn texts_in(&self, bundle: &str, language: &str) -> Result<Texts, Stop> {
        Texts::open(&self.settings.registries, &self.state, bundle, language)
    }

    /// How a text in the language of the answer writes an amount.
    pub fn amounts(&self) -> Result<Amounts, Stop> {
        Amounts::open(&self.settings.registries, &self.state, self.language)
    }

    /// An id from the path. Any other text there may belong to a sibling route of the Python
    /// server, so it is forwarded.
    pub fn id(&self, name: &str) -> Result<&str, Stop> {
        let value = self.path.iter().find(|(key, _)| *key == name).map(|(_, value)| value.as_str());
        value.filter(|value| is_id(value)).ok_or(Stop::Forward("the path does not carry an id"))
    }

    /// Any other text from the path, decoded.
    pub fn word(&self, name: &str) -> Result<&str, Stop> {
        let value = self.path.iter().find(|(key, _)| *key == name).map(|(_, value)| value.as_str());
        value.ok_or(Stop::Forward("no such word in the path"))
    }

    /// The project of a route with [`Access::Project`], from the path or from `?project_id=`.
    pub fn project(&self) -> Result<&str, Stop> {
        if self.path.iter().any(|(key, _)| *key == PROJECT) {
            return self.id(PROJECT);
        }
        self.query(PROJECT).filter(|value| is_id(value)).ok_or(Stop::Forward("the query does not carry a project id"))
    }

    /// Whether the query speaks of a project.
    #[must_use]
    pub fn asks_for_a_project(&self) -> bool {
        self.query.iter().any(|(key, _)| key.contains("project"))
    }
}

const PROJECT: &str = "project_id";

/// Who may call a route. A permission is named by its key; its minimum role comes from Python.
#[derive(Debug, Clone, Copy)]
pub enum Access {
    /// Any signed-in user.
    SignedIn,
    /// Users whose role holds the permission.
    Permission(&'static str),
    /// Users who may open the project named by `{project_id}` in the path, or by `?project_id=`
    /// when the path has no parameter. The permission, if there is one, is checked first.
    Project { permission: Option<&'static str>, rule: Rule },
    /// Administrators only, whatever the path names: Python's `RequireRole("admin")`.
    Admin,
    /// The same for the project named by `project_id` in the body of a write. The body is read
    /// before that, as in Python.
    ProjectInBody { permission: Option<&'static str>, rule: Rule },
    /// The path has a parameter, or the query names a project, and there is still no project to
    /// check before the handler runs. `reason` says why that is safe.
    NoProject { permission: Option<&'static str>, reason: &'static str },
    /// The path parameter `param` names a record filed under a project. `project` is the SQL that
    /// returns that project for the id `$1`, only while the project exists. The project is checked
    /// first and the permission after it, as a router-wide dependency of Python does. A record that
    /// is unknown or filed under no project is left to the permission and the handler.
    Filed { permission: &'static str, param: &'static str, project: &'static str },
}

impl Access {
    #[must_use]
    pub fn permission(self) -> Option<&'static str> {
        match self {
            Self::SignedIn | Self::Admin => None,
            Self::Permission(key) => Some(key),
            Self::Project { permission, .. }
            | Self::ProjectInBody { permission, .. }
            | Self::NoProject { permission, .. } => permission,
            Self::Filed { permission, .. } => Some(permission),
        }
    }
}

/// What the module switch goes by: the part after `/api/v1/`, which for an alias is not the name
/// of the module that serves it.
#[must_use]
pub fn segment(path: &str) -> Option<String> {
    Some(path.strip_prefix("/api/v1/")?.split('/').next()?.replace('-', "_"))
}

/// Whether a route answers here unless the configuration says otherwise.
///
/// A write never does: `On` says that it is proven, so that a difference fails the comparison and
/// `OE_RUST_WRITES` may switch it on together with its module.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    On,
    /// Built and compared, but Python keeps answering until the configuration names this very route.
    Off,
}

pub type ReadHandler =
    Arc<dyn Fn(Ctx, Principal) -> Pin<Box<dyn Future<Output = Outcome> + Send>> + Send + Sync + 'static>;

pub type DownloadHandler =
    Arc<dyn Fn(Ctx, Principal) -> Pin<Box<dyn Future<Output = Result<Download, Stop>> + Send>> + Send + Sync + 'static>;

pub type UploadHandler = Arc<
    dyn Fn(Ctx, Principal, Upload, Change) -> Pin<Box<dyn Future<Output = Result<Written, Stop>> + Send>>
        + Send
        + Sync
        + 'static,
>;

/// See [`Module::reading`].
pub type Reading = fn(&Ctx) -> Result<(), Stop>;

/// A read cannot change anything, and a write only through its [`Change`].
#[derive(Clone)]
pub enum Handler {
    Read(ReadHandler),
    Write(WriteHandler),
    /// A read whose answer is a file or a download.
    Download(DownloadHandler),
    /// A write whose body is a form with one file: the field it is in, and the bytes of file above
    /// which the body is not even read here.
    Upload(&'static str, u64, UploadHandler),
}

/// One ported route.
#[derive(Clone)]
pub struct Route {
    pub name: &'static str,
    pub method: Method,
    /// The full path; a parameter is written `{name}`.
    pub path: &'static str,
    pub access: Access,
    pub state: State,
    pub handler: Handler,
    /// See [`Module::warming`].
    pub warm: Option<Duration>,
    /// See [`Module::reading`].
    pub query: Option<Reading>,
    /// See [`Module::or_anonymous`].
    pub anonymous: bool,
    /// Whether the handler reads the body.
    pub body: bool,
}

impl Route {
    #[must_use]
    pub const fn writes(&self) -> bool {
        matches!(self.handler, Handler::Write(_) | Handler::Upload(..))
    }

    /// A route that could hand out another project's data without a check is not accepted.
    pub fn check(&self) -> Result<(), &'static str> {
        if self.writes() == matches!(self.method, Method::GET | Method::HEAD | Method::OPTIONS) {
            return Err("this method does not fit the handler");
        }
        let parameters: Vec<&str> = self.path.split('/').filter(|part| part.starts_with('{')).collect();
        match self.access {
            Access::SignedIn | Access::Permission(_) if !parameters.is_empty() => {
                Err("a path with a parameter needs Access::Project, or Access::NoProject with a reason")
            }
            Access::Project { .. } if !parameters.is_empty() && !parameters.contains(&"{project_id}") => {
                Err("Access::Project needs {project_id} in the path, or a path without parameters")
            }
            Access::ProjectInBody { .. } if !self.body || parameters.contains(&"{project_id}") => {
                Err("Access::ProjectInBody needs a body, and a path without {project_id}")
            }
            Access::NoProject { reason, .. } if reason.trim().is_empty() => Err("Access::NoProject needs a reason"),
            Access::NoProject { .. } | Access::Admin if parameters.contains(&"{project_id}") => {
                Err("a path with {project_id} needs Access::Project")
            }
            Access::Filed { param, .. } if !parameters.iter().any(|part| part.trim_matches(['{', '}']) == param) => {
                Err("Access::Filed names a parameter the path does not have")
            }
            _ => Ok(()),
        }
    }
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
        let handler = Handler::Read(Arc::new(move |ctx, user| Box::pin(handler(ctx, user))));
        self.routes.push(Route {
            name,
            method: Method::GET,
            path,
            access,
            state,
            handler,
            warm: None,
            query: None,
            anonymous: false,
            body: false,
        });
        self
    }

    /// Add a `GET` route that answers with a file or a download, see [`crate::files`].
    #[must_use]
    pub fn download<F, R>(
        mut self,
        name: &'static str,
        path: &'static str,
        access: Access,
        state: State,
        handler: F,
    ) -> Self
    where
        F: Fn(Ctx, Principal) -> R + Send + Sync + 'static,
        R: Future<Output = Result<Download, Stop>> + Send + 'static,
    {
        let handler = Handler::Download(Arc::new(move |ctx, user| Box::pin(handler(ctx, user))));
        self.routes.push(Route {
            name,
            method: Method::GET,
            path,
            access,
            state,
            handler,
            warm: None,
            query: None,
            anonymous: false,
            body: false,
        });
        self
    }

    /// Add a `POST` route whose body is a form with one file in `field`, see [`crate::upload`].
    #[must_use]
    #[allow(clippy::too_many_arguments, reason = "a declaration reads like those of the other routes")]
    pub fn upload<F, R>(
        mut self,
        name: &'static str,
        path: &'static str,
        access: Access,
        state: State,
        field: &'static str,
        most: u64,
        handler: F,
    ) -> Self
    where
        F: Fn(Ctx, Principal, Upload, Change) -> R + Send + Sync + 'static,
        R: Future<Output = Result<Written, Stop>> + Send + 'static,
    {
        let handler: UploadHandler =
            Arc::new(move |ctx, user, upload, change| Box::pin(handler(ctx, user, upload, change)));
        self.routes.push(Route {
            name,
            method: Method::POST,
            path,
            access,
            state,
            handler: Handler::Upload(field, most, handler),
            warm: None,
            query: None,
            anonymous: false,
            body: false,
        });
        self
    }

    /// Add a `GET` route whose whole answer is in Python's code, listed in `ANSWERS` of
    /// `app/core/registry_export.py` by the name of its handler. For a second path of one handler
    /// put `_bare` behind the name.
    #[must_use]
    pub fn shipped(self, name: &'static str, path: &'static str, access: Access) -> Self {
        let file = format!("answers/{}/{}.json", self.name, name.trim_end_matches("_bare"));
        self.get(name, path, access, State::On, move |ctx: Ctx, _| {
            let file = file.clone();
            async move {
                let whole = |data: &[u8]| Some((data.to_vec(), data.len()));
                let body = ctx.settings.registries.load(&ctx.state, file, whole)?;
                let body = body.ok_or(Stop::Forward("an answer Python does not export"))?;
                Ok(Reply { status: StatusCode::OK, body: body.to_vec(), typed: true, headers: Vec::new() })
            }
        })
    }

    /// Add a route that changes something and reads no body. The handler gets an open transaction
    /// and returns it with the history and the events, see [`crate::write`].
    #[must_use]
    pub fn write<F, R>(
        mut self,
        name: &'static str,
        method: Method,
        path: &'static str,
        access: Access,
        state: State,
        handler: F,
    ) -> Self
    where
        F: Fn(Ctx, Principal, Change) -> R + Send + Sync + 'static,
        R: Future<Output = Result<Written, Stop>> + Send + 'static,
    {
        let handler = Arc::new(handler);
        let handler = Handler::Write(Arc::new(move |_: &Ctx, _: &Body| {
            let handler = handler.clone();
            let ready: Ready = Box::new(move |ctx, user, change| Box::pin(handler(ctx, user, change)));
            Ok(ready)
        }));
        self.routes.push(Route {
            name,
            method,
            path,
            access,
            state,
            handler,
            warm: None,
            query: None,
            anonymous: false,
            body: false,
        });
        self
    }

    /// The same for a route with a JSON body, which the type of the third argument reads.
    #[must_use]
    pub fn write_body<T, F, R>(
        mut self,
        name: &'static str,
        method: Method,
        path: &'static str,
        access: Access,
        state: State,
        handler: F,
    ) -> Self
    where
        T: Input,
        F: Fn(Ctx, Principal, T, Change) -> R + Send + Sync + 'static,
        R: Future<Output = Result<Written, Stop>> + Send + 'static,
    {
        let handler = Arc::new(handler);
        let handler = Handler::Write(Arc::new(move |ctx: &Ctx, body: &Body| {
            let (input, handler) = (T::read(ctx, &body.fields()?)?, handler.clone());
            let ready: Ready = Box::new(move |ctx, user, change| Box::pin(handler(ctx, user, input, change)));
            Ok(ready)
        }));
        self.routes.push(Route {
            name,
            method,
            path,
            access,
            state,
            handler,
            warm: None,
            query: None,
            anonymous: false,
            body: true,
        });
        self
    }

    /// The same for a route whose body is a list of records. The handler checks how many there are.
    #[must_use]
    pub fn write_rows<T, F, R>(
        mut self,
        name: &'static str,
        method: Method,
        path: &'static str,
        access: Access,
        state: State,
        handler: F,
    ) -> Self
    where
        T: Input,
        F: Fn(Ctx, Principal, Vec<T>, Change) -> R + Send + Sync + 'static,
        R: Future<Output = Result<Written, Stop>> + Send + 'static,
    {
        let handler = Arc::new(handler);
        let handler = Handler::Write(Arc::new(move |ctx: &Ctx, body: &Body| {
            let rows = body.rows()?.iter().map(|row| T::read(ctx, row)).collect::<Result<Vec<T>, Stop>>()?;
            let handler = handler.clone();
            let ready: Ready = Box::new(move |ctx, user, change| Box::pin(handler(ctx, user, rows, change)));
            Ok(ready)
        }));
        self.routes.push(Route {
            name,
            method,
            path,
            access,
            state,
            handler,
            warm: None,
            query: None,
            anonymous: false,
            body: true,
        });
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

    /// For the route added last: reads the query before the project is checked. Python refuses a
    /// bad value there with 422 even when the project is not the user's.
    #[must_use]
    pub fn reading(mut self, query: Reading) -> Self {
        if let Some(route) = self.routes.last_mut() {
            route.query = Some(query);
        }
        self
    }

    /// For the route added last: Python also answers it without sign-in. Only a signed-in request
    /// is answered here, every other one is forwarded.
    #[must_use]
    pub fn or_anonymous(mut self) -> Self {
        if let Some(route) = self.routes.last_mut() {
            route.anonymous = true;
        }
        self
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn accepted(path: &'static str, access: Access) -> bool {
        let handler = |_, _| async { Err(Stop::Forward("test")) };
        Module::new("m").get("a", path, access, State::On, handler).routes[0].check().is_ok()
    }

    #[test]
    fn a_project_cannot_be_forgotten() {
        let project = Access::Project { permission: None, rule: Rule::Shared };
        let without = |reason| Access::NoProject { permission: None, reason };
        assert!(accepted("/a/", Access::SignedIn));
        assert!(!accepted("/a/{id}/", Access::SignedIn));
        assert!(!accepted("/a/{project_id}/", Access::Permission("a.read")));
        assert!(accepted("/a/{project_id}/b/{id}/", project));
        assert!(accepted("/a/", project));
        assert!(!accepted("/a/{id}/", project));
        assert!(accepted("/a/{id}/", without("a list without owners")));
        assert!(accepted("/a/{id}/", Access::Admin));
        assert!(!accepted("/a/{project_id}/", Access::Admin));
        assert!(!accepted("/a/{id}/", without(" ")));
        assert!(!accepted("/a/{project_id}/", without("no need")));
    }

    #[test]
    fn a_write_needs_a_method_that_writes() {
        let accepted = |method| {
            let handler = |_, _, _| async { Err(Stop::Forward("test")) };
            Module::new("m").write("a", method, "/a/", Access::SignedIn, State::On, handler).routes[0].check().is_ok()
        };
        assert!(accepted(Method::DELETE));
        assert!(!accepted(Method::GET));
    }

    #[test]
    fn a_project_in_the_body_needs_a_body() {
        struct Nothing;
        impl Input for Nothing {
            fn read(_: &Ctx, _: &crate::Fields) -> Result<Self, Stop> {
                Ok(Self)
            }
        }
        let access = Access::ProjectInBody { permission: None, rule: Rule::Shared };
        let with = |path| {
            let handler = |_, _, _: Nothing, _| async { Err(Stop::Forward("test")) };
            Module::new("m").write_body("a", Method::POST, path, access, State::On, handler).routes[0].check().is_ok()
        };
        assert!(with("/a/") && with("/a/{id}/b") && !with("/a/{project_id}/"));
        let handler = |_, _, _| async { Err(Stop::Forward("test")) };
        let without = Module::new("m").write("a", Method::POST, "/a/", access, State::On, handler);
        assert!(without.routes[0].check().is_err());
    }

    #[test]
    fn the_switch_goes_by_the_path() {
        assert_eq!(segment("/api/v1/tax-rates/x").as_deref(), Some("tax_rates"));
        assert_eq!(segment("/api/v1/variations/").as_deref(), Some("variations"));
        assert_eq!(segment("/api/health"), None);
    }
}
