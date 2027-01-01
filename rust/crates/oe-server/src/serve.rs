//! Decides for each request whether this server answers or Python does.

use std::{
    collections::{BTreeMap, HashMap},
    io,
    net::{IpAddr, SocketAddr},
    panic::AssertUnwindSafe,
    pin::Pin,
    sync::{
        Arc, Mutex, RwLock,
        atomic::{AtomicU64, Ordering},
    },
    time::{Duration, Instant},
};

use axum::{
    Router,
    body::Body,
    extract::{ConnectInfo, Request},
    response::Response,
    routing::any,
};
use futures_util::{FutureExt, Stream};
use http::{HeaderMap, HeaderValue, Method, StatusCode, header, request::Parts};
use http_body_util::{BodyExt, Limited};
use hyper_util::{
    client::legacy::{Client, connect::HttpConnector},
    rt::{TokioExecutor, TokioTimer},
};
use oe_core::{
    Access, Body as Sent, Ctx, DATABASE_DOWN, Reply, Rule, Settings, Stop, auth, body,
    config::Pools,
    files::{self, Payload},
    language,
    module::{Handler, segment},
    net::TrustedProxies,
    permissions::{self, Export},
    projects,
    room::Room,
    upload,
    write::{self, Origin, Ready},
};
use tokio::sync::Notify;

use crate::{
    incoming::Incoming,
    probe::{Learned, own},
    proxy,
    respond::{self, About, Answer},
    table::Table,
};

/// Says which server answered, when `OE_RUST_MARK=1`.
pub const MARK: &str = "x-oe-served-by";
/// Says why Python answered a route of this server, with the mark above.
const REASON: &str = "x-oe-forwarded-because";
const SLOW: Duration = Duration::from_millis(500);
/// The longest body of a write that is read here. It is held in memory until the write is done.
const LONGEST_BODY: usize = 256 * 1024;
/// How many callers' origins are remembered.
const ORIGINS: usize = 64;
/// How long requests go straight to Python after the database could not be reached.
const PAUSE: Duration = Duration::from_secs(3);

pub struct App {
    pub settings: Arc<Settings>,
    pub table: Table,
    pub pools: Option<Pools>,
    pub room: Room,
    /// Whether Python runs on this machine and only this machine can reach this server.
    pub beside_python: bool,
    pub upstream: Client<HttpConnector, Body>,
    /// Per route: the fixed headers of Python's answers, while the route may be answered here. Most
    /// routes have the same ones and share them.
    open: RwLock<Vec<Option<Arc<Learned>>>>,
    /// The fingerprint of the permission matrix Python stated last.
    matrix: RwLock<Option<String>>,
    /// When the database could not be reached last.
    unreachable: Mutex<Option<Instant>>,
    /// Why nothing at all is answered here, as last logged.
    withheld: Mutex<Option<&'static str>>,
    /// Per segment that has a route here: the writes Python has answered.
    writes: HashMap<String, AtomicU64>,
    /// Told after a change that stored events.
    pub events: Notify,
    /// What Python adds to its answers for a page of this origin, with and without a cookie.
    origins: Mutex<HashMap<(Vec<u8>, bool), HeaderMap>>,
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
        let pools = settings.pools();
        let places = pools.as_ref().map_or(1, |pools| pools.work.options().get_max_connections());
        Arc::new(Self {
            pools,
            room: Room::new(places as usize),
            beside_python: settings.stays_on_this_machine(),
            open: RwLock::new(vec![None; table.entries.len()]),
            unreachable: Mutex::default(),
            withheld: Mutex::default(),
            matrix: RwLock::default(),
            writes: table
                .entries
                .iter()
                .filter_map(|entry| Some((entry.segment.clone()?, AtomicU64::new(0))))
                .collect(),
            events: Notify::new(),
            origins: Mutex::default(),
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
    pub fn set_open(&self, index: usize, learned: Option<Learned>) {
        let now = learned.is_some();
        if let Ok(mut open) = self.open.write() {
            if open[index].is_some() != now {
                tracing::info!(
                    route = self.table.entries[index].route.path,
                    answered_here = now,
                    "route state changed"
                );
            }
            open[index] = learned.map(|learned| {
                // The route itself first: nearly every look finds what the last one found.
                let known = open[index].iter().chain(open.iter().flatten()).find(|known| ***known == learned);
                known.cloned().unwrap_or_else(|| Arc::new(learned))
            });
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
        // It may come back with other settings.
        if let Ok(mut origins) = self.origins.lock() {
            origins.clear();
        }
    }

    /// Remember what Python has answered to a page of another origin.
    pub fn note_origin(&self, asked: Option<(Vec<u8>, bool)>, answer: &Response<impl Sized>) {
        let Some(asked) = asked else { return };
        // Only an answer that went through all of Python's middleware tells.
        let ordinary = !answer.status().is_server_error() && !answer.status().is_informational();
        if !ordinary || !answer.headers().contains_key("x-api-version") {
            return;
        }
        if let Ok(mut origins) = self.origins.lock() {
            if origins.len() >= ORIGINS && !origins.contains_key(&asked) {
                origins.clear();
            }
            origins.insert(asked, own(&of_origin(answer.headers())));
        }
    }

    /// The headers for a page of another origin, if Python has said them before.
    fn origin(&self, request: &HeaderMap) -> Result<HeaderMap, &'static str> {
        if !request.contains_key(header::ORIGIN) {
            return Ok(HeaderMap::new());
        }
        let known = asks_from(request).and_then(|asked| self.origins.lock().ok()?.get(&asked).cloned());
        known.ok_or("an origin Python has not answered yet")
    }

    pub fn learned(&self, index: usize) -> Option<Arc<Learned>> {
        self.open.read().ok()?[index].clone()
    }

    /// What Python states about itself, unless the two servers do not fit together.
    fn state(&self) -> Result<Arc<Export>, &'static str> {
        let state = match self.settings.matrix.current(self.matrix().as_deref()) {
            Ok(state) => state,
            Err(Stop::Forward(reason)) => return Err(reason),
            Err(Stop::Refuse(_)) => return Err("the state of the Python server is not known"),
        };
        let stated = &state.settings;
        let withheld = if stated.row_level_security {
            Some("row-level security is enforced")
        } else if stated.jwt_algorithm != self.settings.keys.algorithm() {
            Some("JWT_ALGORITHM is not that of the Python server")
        } else if TrustedProxies::parse(Some(&stated.trusted_proxies)) != self.settings.trusted {
            Some("TRUSTED_PROXIES is not that of the Python server")
        } else {
            None
        };
        if let Ok(mut logged) = self.withheld.lock()
            && *logged != withheld
        {
            if let Some(reason) = withheld {
                tracing::warn!(reason, "every request goes to Python");
            }
            *logged = withheld;
        }
        withheld.map_or(Ok(state), Err)
    }

    fn database_is_down(&self) -> bool {
        self.unreachable.lock().is_ok_and(|at| at.is_some_and(|at| at.elapsed() < PAUSE))
    }

    fn note_database_down(&self) {
        if let Ok(mut at) = self.unreachable.lock() {
            *at = Some(Instant::now());
        }
    }

    /// A write to `path` has been answered.
    pub fn note_write(&self, path: &str) {
        let Some(segment) = segment(path) else { return };
        // Python decodes the name of the module, so an escaped one may be any of them.
        let any = segment.contains('%');
        for (_, writes) in self.writes.iter().filter(|(name, _)| any || **name == segment) {
            writes.fetch_add(1, Ordering::AcqRel);
        }
    }

    fn writes(&self, segment: Option<&str>) -> u64 {
        segment.and_then(|segment| self.writes.get(segment)).map_or(0, |writes| writes.load(Ordering::Acquire))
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
    let mut paths: BTreeMap<&'static str, Vec<usize>> = BTreeMap::new();
    for (index, entry) in app.table.entries.iter().enumerate().filter(|(_, entry)| entry.enabled) {
        paths.entry(entry.route.path).or_default().push(index);
    }
    for (path, indexes) in paths {
        let app = app.clone();
        router = router.route(
            path,
            any(move |ConnectInfo(peer): ConnectInfo<SocketAddr>, request: Request| async move {
                let mine = |index: &&usize| app.table.entries[**index].route.method == request.method();
                match indexes.iter().find(mine).copied() {
                    Some(index) => handle(app, index, peer.ip(), request).await,
                    None => proxy::forward(&app, peer.ip(), request).await,
                }
            }),
        );
    }
    router.fallback(move |ConnectInfo(peer): ConnectInfo<SocketAddr>, request: Request| async move {
        proxy::forward(&app, peer.ip(), request).await
    })
}

/// The origin of a request and whether it carries a cookie, which is what the headers go by.
/// Pages without an origin of their own (`null`) are up to Python.
pub fn asks_from(request: &HeaderMap) -> Option<(Vec<u8>, bool)> {
    let mut origins = request.get_all(header::ORIGIN).iter();
    let origin = origins.next().filter(|origin| *origin != "null" && origin.len() <= 200)?;
    origins.next().is_none().then(|| (origin.as_bytes().to_vec(), request.contains_key(header::COOKIE)))
}

fn of_origin(answer: &HeaderMap) -> HeaderMap {
    let mut kept = HeaderMap::new();
    for (name, value) in answer {
        if name.as_str().starts_with("access-control-") {
            kept.insert(name.clone(), value.clone());
        }
    }
    // The compression adds its own word later.
    let vary = answer.get(header::VARY).and_then(|value| value.to_str().ok()).unwrap_or_default();
    let vary: Vec<&str> =
        vary.split(',').map(str::trim).filter(|word| !word.eq_ignore_ascii_case("accept-encoding")).collect();
    if let Ok(vary) = HeaderValue::from_str(&vary.join(", "))
        && !vary.is_empty()
    {
        kept.insert(header::VARY, vary);
    }
    kept
}

enum Taken {
    Read(Vec<u8>),
    /// Not touched, to be forwarded.
    Left(Body),
    CutShort,
}

/// Read the body of a write that may be answered here.
async fn take(app: &App, index: usize, head: &Parts, body: Body) -> Taken {
    let length = head.headers.get(header::CONTENT_LENGTH).and_then(|length| length.to_str().ok()?.parse().ok());
    let length: usize = length.unwrap_or(0);
    if length == 0 || length > LONGEST_BODY || ready(app, index, head).is_err() {
        return Taken::Left(body);
    }
    match Limited::new(body, LONGEST_BODY).collect().await {
        Ok(body) => Taken::Read(body.to_bytes().to_vec()),
        Err(_) => Taken::CutShort,
    }
}

/// An upload: the body stays with the caller until the caller may upload, and Python gets it whole
/// whenever this server does not answer.
async fn handle_upload(app: Arc<App>, index: usize, peer: IpAddr, head: Parts, body: Body) -> Response {
    let mut incoming = Incoming::new(body);
    match answer(&app, index, peer, &head, None, Some(&mut incoming)).await {
        // A refusal before the body is read is left to Python, which reads the body first.
        Ok(response) if !incoming.unread() || response.status().is_success() => response,
        Ok(_) => proxy::forward(&app, peer, Request::from_parts(head, incoming.rest())).await,
        Err(_) if incoming.cut => proxy::failure(StatusCode::BAD_REQUEST, "The request was cut short"),
        Err(reason) => {
            tracing::debug!(route = app.table.entries[index].route.path, reason, "forwarded");
            match incoming.again() {
                Ok(body) => proxy::forward(&app, peer, Request::from_parts(head, body)).await,
                Err(error) => {
                    tracing::error!(%error, "an upload cannot be read again");
                    proxy::failure(StatusCode::INTERNAL_SERVER_ERROR, "Internal server error")
                }
            }
        }
    }
}

async fn handle(app: Arc<App>, index: usize, peer: IpAddr, request: Request) -> Response {
    let (head, body) = request.into_parts();
    if matches!(app.table.entries[index].route.handler, Handler::Upload(..)) {
        return handle_upload(app, index, peer, head, body).await;
    }
    let (sent, body) = if app.table.entries[index].route.writes() {
        match take(&app, index, &head, body).await {
            Taken::Read(sent) => (Some(sent), Body::empty()),
            Taken::Left(body) => (None, body),
            // The caller has gone while sending, so nobody hears this.
            Taken::CutShort => return proxy::failure(StatusCode::BAD_REQUEST, "The request was cut short"),
        }
    } else {
        (None, body)
    };
    match answer(&app, index, peer, &head, sent.as_deref(), None).await {
        Ok(response) => {
            if response.status().is_success() && app.warm_now(index) {
                let (uri, headers) = (head.uri, head.headers);
                tokio::spawn(async move { proxy::repeat(&app, peer, &uri, headers).await });
            }
            response
        }
        Err(reason) => {
            tracing::debug!(route = app.table.entries[index].route.path, reason, "forwarded");
            let body = sent.map_or(body, Body::from);
            let mut response = proxy::forward(&app, peer, Request::from_parts(head, body)).await;
            if app.settings.mark
                && let Ok(reason) = HeaderValue::from_str(reason)
            {
                response.headers_mut().insert(REASON, reason);
            }
            response
        }
    }
}

/// Requests whose answer depends on something this server does not do.
/// `form` is for a route that takes an upload.
fn unusual(request: &Parts, form: bool) -> Option<&'static str> {
    let headers = &request.headers;
    if request.method != Method::GET
        && ["idempotency-key", "if-match"].iter().any(|condition| headers.contains_key(*condition))
    {
        return Some("a write under a condition");
    }
    if request.method == Method::GET && headers.contains_key(header::ORIGIN) {
        return Some("a cross-origin request");
    }
    if headers.contains_key("x-api-key") {
        return Some("an API key");
    }
    let body = headers.get(header::CONTENT_LENGTH).is_some_and(|length| length != "0");
    if headers.contains_key(header::TRANSFER_ENCODING)
        || headers.contains_key(header::UPGRADE)
        || body
            && (request.method == Method::GET || !(if form { boundary(headers).is_some() } else { is_json(headers) }))
    {
        return Some("another body than JSON, or an upgrade");
    }
    if !request.uri.path().is_ascii() {
        return Some("a path with bytes that need an escape");
    }
    let odd_language = headers.get(header::ACCEPT_LANGUAGE).is_some_and(|value| value.to_str().is_err());
    odd_language.then_some("an unusual Accept-Language header")
}

fn boundary(headers: &HeaderMap) -> Option<&str> {
    let kind = headers.get(header::CONTENT_TYPE).and_then(|kind| kind.to_str().ok())?;
    upload::boundary(kind).filter(|_| !headers.contains_key(header::CONTENT_ENCODING))
}

fn is_json(headers: &HeaderMap) -> bool {
    let kind = headers.get(header::CONTENT_TYPE).and_then(|kind| kind.to_str().ok()).unwrap_or_default();
    let kind = kind.to_ascii_lowercase().replace(' ', "");
    matches!(kind.as_str(), "application/json" | "application/json;charset=utf-8")
        && !headers.contains_key(header::CONTENT_ENCODING)
}

/// What has to be so before anything is done for a request.
fn ready(app: &App, index: usize, request: &Parts) -> Result<Arc<Learned>, &'static str> {
    let learned = app.learned(index).ok_or("Python is not known to serve this route")?;
    if app.database_is_down() {
        return Err(DATABASE_DOWN);
    }
    let form = matches!(app.table.entries[index].route.handler, Handler::Upload(..));
    unusual(request, form).map_or(Ok(learned), Err)
}

/// The values of the parameters, decoded once as Python does.
fn path_values(pattern: &'static str, path: &str) -> Result<Vec<(&'static str, String)>, &'static str> {
    let name = |part: &'static str| part.strip_prefix('{')?.strip_suffix('}');
    pattern
        .split('/')
        .zip(path.split('/'))
        .filter_map(|(part, value)| Some((name(part)?, value)))
        .map(|(name, value)| Ok((name, decoded(value).ok_or("an unusual encoded path")?)))
        .collect()
}

/// One segment without its escapes. `None` leaves the request to Python: a broken escape or text, a
/// slash, which would be another path, a control character, and an escape no client needs. The last
/// one also keeps a segment from turning into the fixed name of another route.
fn decoded(segment: &str) -> Option<String> {
    let mut bytes = segment.bytes();
    let mut text = Vec::with_capacity(segment.len());
    while let Some(byte) = bytes.next() {
        if byte != b'%' {
            text.push(byte);
            continue;
        }
        let mut digit = || char::from(bytes.next()?).to_digit(16);
        let byte = u8::try_from(digit()? * 16 + digit()?).ok()?;
        let plain = byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'.' | b'_' | b'~');
        if plain || byte.is_ascii_control() || matches!(byte, b'/' | b'\\') {
            return None;
        }
        text.push(byte);
    }
    String::from_utf8(text).ok()
}

/// `Err` is the reason why Python has to answer. Nothing has been changed then.
async fn answer(
    app: &Arc<App>,
    index: usize,
    peer: IpAddr,
    request: &Parts,
    body: Option<&[u8]>,
    incoming: Option<&mut Incoming>,
) -> Result<Response, &'static str> {
    let started = Instant::now();
    let entry = &app.table.entries[index];
    let pools = app.pools.as_ref().ok_or("no database")?;
    let learned = ready(app, index, request)?;
    let headers = &request.headers;
    let length = headers.get(header::CONTENT_LENGTH).and_then(|length| length.to_str().ok()?.parse::<u64>().ok());
    if body.is_none() && incoming.is_none() && headers.get(header::CONTENT_LENGTH).is_some_and(|length| length != "0") {
        return Err("a body that was not read");
    }
    // Python reads the text of a body before it looks at the caller.
    let sent = match Sent::parse(body.unwrap_or_default()) {
        Ok(sent) => sent,
        Err(Stop::Forward(reason)) => return Err(reason),
        Err(Stop::Refuse(_)) => return Err("a body that is refused"),
    };
    let from = app.origin(headers)?;
    // A scheme claimed by a caller that is no proxy is ignored, as when it is forwarded.
    let scheme = headers.get("x-forwarded-proto").filter(|_| app.settings.trusted.contains(peer));
    let fixed = match scheme.map(HeaderValue::as_bytes) {
        None | Some(b"http") => &learned.http,
        Some(b"https") => &learned.https,
        Some(_) => return Err("an unusual X-Forwarded-Proto header"),
    };

    let state = app.state()?;
    if entry.route.writes() && state.settings.demo_read_only {
        return Err("a write to a read-only demo");
    }
    let request_id = respond::request_id(headers);
    let uri = &request.uri;
    let query = uri.query().unwrap_or_default();
    let mut ctx = Ctx::new(
        pools.work.clone(),
        app.settings.clone(),
        state.clone(),
        "en",
        path_values(entry.route.path, uri.path())?,
        query,
    );
    let accept = headers.get(header::ACCEPT_LANGUAGE).and_then(|value| value.to_str().ok());
    ctx.language = language::resolve(ctx.query("locale"), accept);
    ctx.writes = app.writes(entry.segment.as_deref());
    ctx.accept_language = accept.map(str::to_owned);
    ctx.if_none_match = headers.get(header::IF_NONE_MATCH).and_then(|tag| tag.to_str().ok()).map(str::to_owned);
    let language = ctx.language;
    if matches!(entry.route.access, Access::SignedIn | Access::Permission(_)) && ctx.asks_for_a_project() {
        return Err("a project in the query of a route that does not check one");
    }
    if matches!(entry.route.access, Access::SignedIn | Access::Permission(_)) && sent.asks_for_a_project() {
        return Err("a project in the body of a route that does not check one");
    }

    let gzip = respond::takes_gzip(headers);
    let work = async {
        let segment = entry.segment.as_deref();
        let user = auth::sign_in(&app.settings.keys, &pools.door, headers, segment, &request_id, &state.key_ids).await;
        if matches!(user, Err(Stop::Forward(DATABASE_DOWN))) {
            app.note_database_down();
        }
        if entry.route.anonymous && matches!(user, Err(Stop::Refuse(_))) {
            return Err(Stop::Forward("a route that also answers without sign-in"));
        }
        let user = user?;
        if let Access::Filed { param, project, .. } = entry.route.access {
            let filed: Option<String> =
                sqlx::query_scalar(project).bind(ctx.id(param)?).fetch_optional(&pools.door).await?;
            if let Some(filed) = filed {
                projects::check(&pools.door, &filed, &user, Rule::Shared).await?;
            }
        }
        if let Some(key) = entry.route.access.permission() {
            app.settings.matrix.check(&state, &user.role, key)?;
        }
        if matches!(entry.route.access, Access::Admin) {
            permissions::admin(&user.role, language)?;
        }
        if let Some(read) = entry.route.query {
            read(&ctx)?;
        }
        let write = match &entry.route.handler {
            Handler::Write(prepare) => Some(prepare(&ctx, &sent)?),
            Handler::Read(_) | Handler::Download(_) | Handler::Upload(..) => None,
        };
        match entry.route.access {
            Access::Project { rule, .. } => projects::check(&pools.door, ctx.project()?, &user, rule).await?,
            Access::ProjectInBody { rule, .. } => {
                let project = sent.fields()?.get("project_id", body::id)?.required()?;
                projects::check(&pools.door, &project, &user, rule).await?;
            }
            _ => {}
        }
        match &entry.route.handler {
            Handler::Read(handler) => {
                let read = handler(ctx, user);
                let answered = async move { read.await.map(|reply| in_memory(reply, gzip)) };
                app.room.run(answered).await
            }
            Handler::Download(handler) => {
                let read = handler(ctx, user);
                let asked = headers.clone();
                let sent = async move { Ok(download(read.await?.send(&asked, gzip)?, gzip)) };
                app.room.run(sent).await
            }
            Handler::Write(_) | Handler::Upload(..) => {
                let write = match &entry.route.handler {
                    Handler::Upload(field, most, handler) => {
                        let storage = files::storage(&ctx)?;
                        let incoming = incoming.ok_or(Stop::Forward("an upload without a body"))?;
                        // Room for the lines around the file.
                        let too_long = |length: u64| {
                            length > most.saturating_add(64 * 1024) || storage.ceiling > 0 && length > storage.ceiling
                        };
                        if storage.block_uploads || length.is_none_or(too_long) {
                            return Err(Stop::Forward("an upload that Python refuses, or one too long for here"));
                        }
                        let boundary = boundary(headers).ok_or(Stop::Forward("an upload that is no form"))?;
                        let form = incoming.form(&upload::spool(storage), boundary, field).await?;
                        let handler = handler.clone();
                        let ready: Ready = Box::new(move |ctx, user, change| handler(ctx, user, form, change));
                        ready
                    }
                    _ => write.ok_or(Stop::Forward("a write without a handler"))?,
                };
                let agent = headers.get(header::USER_AGENT).map(HeaderValue::to_str).transpose();
                let agent = agent.map_err(|_| Stop::Forward("an unusual User-Agent header"))?;
                let origin = Origin {
                    ip_address: Some(app.settings.trusted.client(headers, peer, app.beside_python)),
                    user_agent: agent.filter(|agent| !agent.is_empty()).map(|agent| agent.chars().take(500).collect()),
                    request_id: request_id.clone(),
                    locale: language,
                };
                let (app, path) = (app.clone(), uri.path().to_owned());
                let after = move |events| {
                    app.note_write(&path);
                    if events {
                        app.events.notify_one();
                    }
                };
                let reply = write::run(&pools.change, write, ctx, user, origin, after).await?;
                Ok(in_memory(reply, gzip))
            }
        }
    };
    let outcome = AssertUnwindSafe(work).catch_unwind().await.map_err(|_| "the handler panicked")?;

    let mut all: HeaderMap = fixed.clone();
    all.extend(from);
    let (status, typed, out) = match outcome {
        Ok(answered) => answered,
        Err(Stop::Forward(reason)) => return Err(reason),
        Err(Stop::Refuse(refusal)) => {
            // Python words an unexpected error with the id of the request beside it.
            let body = match refusal.status {
                StatusCode::INTERNAL_SERVER_ERROR => {
                    serde_json::json!({"detail": refusal.detail, "request_id": request_id}).to_string().into_bytes()
                }
                _ => refusal.body(),
            };
            all.extend(refusal.headers);
            let (body, packed) = respond::pack(body, gzip);
            (refusal.status, true, Out { own: HeaderMap::new(), body, packed, stream: None })
        }
    };
    if app.settings.mark {
        all.insert(MARK, HeaderValue::from_static("rust"));
    }
    let took = started.elapsed();
    if took > SLOW {
        tracing::warn!(route = entry.route.path, ?took, status = status.as_u16(), "slow request");
    }
    let Out { own, body, packed, stream } = out;
    let declared = own.get(header::CONTENT_LENGTH).cloned();
    all.extend(own);
    let mut response = respond::build(
        Answer { status, headers: all, body, packed, typed },
        &About { request_id: &request_id, language, took },
    );
    if let Some(stream) = stream {
        *response.body_mut() = Body::from_stream(stream);
        response.headers_mut().remove(header::CONTENT_LENGTH);
        if let Some(declared) = declared {
            response.headers_mut().insert(header::CONTENT_LENGTH, declared);
        }
    }
    Ok(response)
}

/// A file, piece by piece.
type Pieces = Pin<Box<dyn Stream<Item = io::Result<Vec<u8>>> + Send>>;

/// What is left to put together after a handler.
struct Out {
    own: HeaderMap,
    body: Vec<u8>,
    packed: bool,
    /// In place of `body`, for a file.
    stream: Option<Pieces>,
}

fn in_memory(reply: Reply, gzip: bool) -> (StatusCode, bool, Out) {
    let mut own = HeaderMap::new();
    for (name, value) in reply.headers {
        own.append(name, value);
    }
    let worth = reply.typed || own.get(header::CONTENT_TYPE).is_some_and(|kind| files::compressible(kind.as_bytes()));
    let (body, packed) = respond::pack(reply.body, gzip && worth);
    (reply.status, reply.typed, Out { own, body, packed, stream: None })
}

fn download(sent: files::Sent, gzip: bool) -> (StatusCode, bool, Out) {
    let (body, packed, stream) = match sent.payload {
        Payload::Whole(body) => {
            let (body, packed) = respond::pack(body, gzip && sent.compresses);
            (body, packed, None)
        }
        Payload::Stream(stream) => (Vec::new(), false, Some(stream)),
    };
    (sent.status, false, Out { own: sent.headers, body, packed, stream })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compresses_the_content_types_python_compresses() {
        let packed = |kind: Option<&'static str>| {
            let headers = kind.map(|kind| (header::CONTENT_TYPE, HeaderValue::from_static(kind)));
            let typed = headers.is_none();
            let reply =
                Reply { status: StatusCode::OK, body: vec![b' '; 2000], typed, headers: Vec::from_iter(headers) };
            in_memory(reply, true).2.packed
        };
        assert!(packed(None));
        assert!(packed(Some("text/csv; charset=utf-8")));
        assert!(!packed(Some("application/sarif+json")));
    }

    #[test]
    fn leaves_unusual_requests_to_python() {
        let request = |method: &str, uri: &str, headers: &[(&str, &str)]| {
            let mut builder = http::Request::builder().method(method).uri(uri);
            for (name, value) in headers {
                builder = builder.header(*name, *value);
            }
            unusual(&builder.body(()).unwrap().into_parts().0, false)
        };
        assert_eq!(request("GET", "/a/?x=%20", &[("content-length", "0"), ("accept-language", "de")]), None);
        assert_eq!(request("DELETE", "/a/", &[("content-length", "0")]), None);
        let json = ("content-type", "application/json; charset=UTF-8");
        assert_eq!(request("POST", "/a/", &[("content-length", "3"), ("origin", "http://a"), json]), None);
        assert!(request("POST", "/a/", &[("content-length", "3"), json, ("content-encoding", "gzip")]).is_some());
        assert!(request("POST", "/a/", &[("content-length", "3"), ("content-type", "text/plain")]).is_some());
        for header in [("idempotency-key", "k"), ("if-match", "3"), ("content-length", "3")] {
            assert!(request("DELETE", "/a/", &[header]).is_some(), "{header:?}");
        }
        for header in [("origin", "null"), ("x-api-key", "k"), ("content-length", "3"), ("upgrade", "websocket")] {
            assert!(request("GET", "/a/", &[header]).is_some(), "{header:?}");
        }
        assert!(request("GET", "/\u{fc}/", &[]).is_some());
        assert_eq!(request("GET", "/%C3%BC/", &[]), None);
    }

    #[test]
    fn origins() {
        let headers = |all: &[(&str, &str)]| {
            let mut headers = HeaderMap::new();
            for (name, value) in all {
                headers.append(http::HeaderName::try_from(*name).unwrap(), value.parse().unwrap());
            }
            headers
        };
        assert!(!asks_from(&headers(&[("origin", "http://a")])).unwrap().1);
        assert!(asks_from(&headers(&[("origin", "http://a"), ("cookie", "x=1")])).unwrap().1);
        for other in [&[("origin", "null")][..], &[("origin", "http://a"), ("origin", "http://b")], &[]] {
            assert_eq!(asks_from(&headers(other)), None);
        }
        let allowed = ("access-control-allow-origin", "http://a");
        let answer = headers(&[allowed, ("vary", "Origin, Accept-Encoding"), ("x-other", "1")]);
        assert_eq!(of_origin(&answer), headers(&[allowed, ("vary", "Origin")]));
        assert_eq!(of_origin(&headers(&[("vary", "Accept-Encoding")])), HeaderMap::new());
    }

    #[test]
    fn reads_path_values() {
        let values = path_values("/a/{id}/b/{part}/", "/a/1/b/x%20y/").unwrap();
        assert_eq!(values, [("id", "1".to_owned()), ("part", "x y".to_owned())]);
        assert!(path_values("/a/{id}", "/a/1%2F2").is_err());
    }

    #[tokio::test]
    async fn notes_a_write_behind_an_escaped_name() {
        let table = Table::new(oe_modules::all(), &oe_core::config::Switches::default()).unwrap();
        let app = App::new(Arc::new(Settings::load(&oe_core::config::Env::from_pairs(&[])).unwrap()), table);
        let seen = || (app.writes(Some("notifications")), app.writes(Some("projects")));
        assert_eq!(seen(), (0, 0));
        app.note_write("/api/v1/notifications/1/read/");
        assert_eq!(seen(), (1, 0));
        app.note_write("/api/v1/n%6Ftifications/1/read/");
        assert_eq!(seen(), (2, 1));
    }

    #[test]
    fn an_encoded_id_is_no_id() {
        let id = "7c2e0000-0000-4000-8006-000000000001";
        for sent in [format!("{id}%20"), format!("%20{id}"), id.replace('-', "%252D")] {
            let ctx = path_values("/a/{project_id}", &format!("/a/{sent}")).unwrap();
            assert_ne!(ctx[0].1, id, "{sent}");
        }
        assert!(path_values("/a/{project_id}", &format!("/a/{}", id.replace('-', "%2D"))).is_err());
    }

    #[test]
    fn decodes_a_segment_once() {
        for (sent, meant) in [
            ("a-b", "a-b"),
            ("urn%3Aa%3a1", "urn:a:1"),
            ("L%C3%A4nge%20%2B1", "L\u{e4}nge +1"),
            ("a+b", "a+b"),
            ("100%25", "100%"),
            ("%2541", "%41"),
        ] {
            assert_eq!(decoded(sent).as_deref(), Some(meant), "{sent}");
        }
        for sent in ["a%2Fb", "a%5Cb", "%2E%2E", "a%2e", "r%66i", "%00", "%0A", "%", "a%2", "%zz", "%+1", "%C3", "%E4x"]
        {
            assert_eq!(decoded(sent), None, "{sent}");
        }
    }
}
