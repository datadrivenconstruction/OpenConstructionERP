//! Decides for each request whether this server answers or Python does.

use std::{
    net::{IpAddr, SocketAddr},
    panic::AssertUnwindSafe,
    sync::{Arc, Mutex, RwLock},
    time::{Duration, Instant},
};

use axum::{
    Router,
    body::Body,
    extract::{ConnectInfo, Request},
    response::Response,
    routing::any,
};
use futures_util::FutureExt;
use http::{HeaderMap, HeaderValue, Method, header, request::Parts};
use hyper_util::{
    client::legacy::{Client, connect::HttpConnector},
    rt::{TokioExecutor, TokioTimer},
};
use oe_core::{Access, Ctx, Settings, Stop, auth, language, projects};
use sqlx::PgPool;

use crate::{
    probe::Learned,
    proxy,
    respond::{self, About, Answer},
    table::Table,
};

/// Says which server answered, when `OE_RUST_MARK=1`.
pub const MARK: &str = "x-oe-served-by";
const SLOW: Duration = Duration::from_millis(500);

pub struct App {
    pub settings: Arc<Settings>,
    pub table: Table,
    pub pool: Option<PgPool>,
    pub upstream: Client<HttpConnector, Body>,
    /// Per module: the fixed headers of Python's answers, while the module may be answered here.
    open: RwLock<Vec<Option<Arc<Learned>>>>,
    /// The fingerprint of the permission matrix Python stated last.
    matrix: RwLock<Option<String>>,
    /// Per route: when the read was last repeated in Python.
    warmed: Mutex<Vec<Option<Instant>>>,
}

impl App {
    pub fn new(settings: Arc<Settings>, table: Table) -> Arc<Self> {
        let mut connector = HttpConnector::new();
        connector.set_nodelay(true);
        connector.set_connect_timeout(Some(Duration::from_secs(10)));
        let upstream = Client::builder(TokioExecutor::new())
            .pool_timer(TokioTimer::new())
            // Shorter than the shortest keep-alive Python is started with, which is 5 s.
            .pool_idle_timeout(Duration::from_secs(4))
            .build(connector);
        Arc::new(Self {
            pool: settings.pool(),
            open: RwLock::new(vec![None; table.modules.len()]),
            matrix: RwLock::default(),
            warmed: Mutex::new(vec![None; table.entries.len()]),
            settings,
            table,
            upstream,
        })
    }

    pub fn any_open(&self) -> bool {
        self.open.read().is_ok_and(|open| open.iter().any(Option::is_some))
    }

    /// Record what the probe saw.
    pub fn set_open(&self, module: usize, learned: Option<Learned>) {
        let now = learned.is_some();
        if let Ok(mut open) = self.open.write() {
            if open[module].is_some() != now {
                tracing::info!(module = self.table.modules[module], answered_here = now, "module state changed");
            }
            open[module] = learned.map(Arc::new);
        }
    }

    pub fn set_matrix(&self, fingerprint: Option<String>) {
        if let Ok(mut matrix) = self.matrix.write() {
            *matrix = fingerprint;
        }
    }

    fn matrix(&self) -> Option<String> {
        self.matrix.read().ok()?.clone()
    }

    /// Python is gone. Everything is forwarded until the probe has seen it again.
    pub fn close_all(&self) {
        if let Ok(mut open) = self.open.write() {
            open.fill(None);
        }
    }

    fn learned(&self, module: usize) -> Option<Arc<Learned>> {
        self.open.read().ok()?[module].clone()
    }

    fn warm_now(&self, index: usize) -> bool {
        let Some(every) = self.table.entries[index].route.warm else { return false };
        let Ok(mut warmed) = self.warmed.lock() else { return false };
        let due = warmed[index].is_none_or(|at| at.elapsed() >= every);
        if due {
            warmed[index] = Some(Instant::now());
        }
        due
    }
}

pub fn router(app: Arc<App>) -> Router {
    let mut router = Router::new();
    for (index, entry) in app.table.entries.iter().enumerate().filter(|(_, entry)| entry.enabled) {
        let app = app.clone();
        router = router.route(
            entry.route.path,
            any(move |ConnectInfo(peer): ConnectInfo<SocketAddr>, request: Request| async move {
                handle(app, index, peer.ip(), request).await
            }),
        );
    }
    router.fallback(move |ConnectInfo(peer): ConnectInfo<SocketAddr>, request: Request| async move {
        proxy::forward(&app, peer.ip(), request).await
    })
}

async fn handle(app: Arc<App>, index: usize, peer: IpAddr, request: Request) -> Response {
    let (head, body) = request.into_parts();
    match answer(&app, index, peer, &head).await {
        Ok(response) => {
            if response.status().is_success() && app.warm_now(index) {
                let (uri, headers) = (head.uri, head.headers);
                tokio::spawn(async move { proxy::repeat(&app, peer, &uri, headers).await });
            }
            response
        }
        Err(reason) => {
            tracing::debug!(route = app.table.entries[index].route.path, reason, "forwarded");
            proxy::forward(&app, peer, Request::from_parts(head, body)).await
        }
    }
}

/// Requests whose answer depends on something this server does not do.
fn unusual(request: &Parts) -> Option<&'static str> {
    let headers = &request.headers;
    if request.method != Method::GET {
        return Some("not a GET");
    }
    if headers.contains_key(header::ORIGIN) {
        return Some("a cross-origin request");
    }
    if headers.contains_key("x-api-key") {
        return Some("an API key");
    }
    if headers.contains_key(header::TRANSFER_ENCODING)
        || headers.get(header::CONTENT_LENGTH).is_some_and(|length| length != "0")
        || headers.contains_key(header::UPGRADE)
    {
        return Some("a GET with a body or an upgrade");
    }
    if request.uri.path().contains('%') {
        return Some("an encoded path");
    }
    let odd_language = headers.get(header::ACCEPT_LANGUAGE).is_some_and(|value| value.to_str().is_err());
    odd_language.then_some("an unusual Accept-Language header")
}

fn path_values(pattern: &'static str, path: &str) -> Vec<(&'static str, String)> {
    let name = |part: &'static str| part.strip_prefix('{')?.strip_suffix('}');
    pattern.split('/').zip(path.split('/')).filter_map(|(part, value)| Some((name(part)?, value.to_owned()))).collect()
}

/// `Err` is the reason why Python has to answer.
async fn answer(app: &Arc<App>, index: usize, peer: IpAddr, request: &Parts) -> Result<Response, &'static str> {
    let started = Instant::now();
    let entry = &app.table.entries[index];
    let pool = app.pool.as_ref().ok_or("no database")?;
    let learned = app.learned(entry.module).ok_or("Python is not known to serve this module")?;
    if app.settings.row_level_security {
        return Err("row-level security is enforced");
    }
    if let Some(reason) = unusual(request) {
        return Err(reason);
    }
    let headers = &request.headers;
    // A scheme claimed by a caller that is no proxy is ignored, as when it is forwarded.
    let scheme = headers.get("x-forwarded-proto").filter(|_| app.settings.trusted.contains(peer));
    let fixed = match scheme.map(HeaderValue::as_bytes) {
        None | Some(b"http") => &learned.http,
        Some(b"https") => &learned.https,
        Some(_) => return Err("an unusual X-Forwarded-Proto header"),
    };

    let request_id = respond::request_id(headers);
    let uri = &request.uri;
    let query = uri.query().unwrap_or_default();
    let mut ctx = Ctx::new(pool.clone(), app.settings.clone(), "en", path_values(entry.route.path, uri.path()), query);
    let accept = headers.get(header::ACCEPT_LANGUAGE).and_then(|value| value.to_str().ok());
    ctx.language = language::resolve(ctx.query("locale"), accept);
    let language = ctx.language;
    if matches!(entry.route.access, Access::SignedIn | Access::Permission(_)) && ctx.asks_for_a_project() {
        return Err("a project in the query of a route that does not check one");
    }
    let matrix = app.matrix();

    let work = async {
        let user = auth::sign_in(&app.settings.keys, pool, headers, entry.segment.as_deref(), &request_id).await?;
        if let Some(key) = entry.route.access.permission() {
            app.settings.matrix.check(&user.role, key, matrix.as_deref(), app.settings.demo_read_only)?;
        }
        if let Access::Project { rule, .. } = entry.route.access {
            projects::check(pool, ctx.project()?, &user, rule).await?;
        }
        (entry.route.handler)(ctx, user).await
    };
    let outcome = AssertUnwindSafe(work).catch_unwind().await.map_err(|_| "the handler panicked")?;

    let mut all: HeaderMap = fixed.clone();
    let (status, body) = match outcome {
        Ok(reply) => (reply.status, reply.body),
        Err(Stop::Forward(reason)) => return Err(reason),
        Err(Stop::Refuse(refusal)) => {
            let body = refusal.body();
            all.extend(refusal.headers);
            (refusal.status, body)
        }
    };
    if app.settings.mark {
        all.insert(MARK, HeaderValue::from_static("rust"));
    }
    let took = started.elapsed();
    if took > SLOW {
        tracing::warn!(route = entry.route.path, ?took, status = status.as_u16(), "slow request");
    }
    Ok(respond::build(
        Answer { status, headers: all, body },
        &About { request: headers, request_id: &request_id, language, took },
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn leaves_unusual_requests_to_python() {
        let request = |method: &str, uri: &str, headers: &[(&str, &str)]| {
            let mut builder = http::Request::builder().method(method).uri(uri);
            for (name, value) in headers {
                builder = builder.header(*name, *value);
            }
            unusual(&builder.body(()).unwrap().into_parts().0)
        };
        assert_eq!(request("GET", "/a/?x=%20", &[("content-length", "0"), ("accept-language", "de")]), None);
        assert!(request("HEAD", "/a/", &[]).is_some());
        assert!(request("OPTIONS", "/a/", &[]).is_some());
        assert!(request("GET", "/%61/", &[]).is_some());
        for header in [("origin", "null"), ("x-api-key", "k"), ("content-length", "3"), ("upgrade", "websocket")] {
            assert!(request("GET", "/a/", &[header]).is_some(), "{header:?}");
        }
    }

    #[test]
    fn reads_path_values() {
        assert_eq!(path_values("/a/{id}/b/{part}/", "/a/1/b/2/"), [("id", "1".to_owned()), ("part", "2".to_owned())]);
    }
}
