//! Watches the Python server: is it up, does it serve the route, which fixed headers does it
//! add. A route is answered here only while Python is known to refuse an anonymous call to it
//! with 401, so a starting server, a missing module or a changed route all stay with Python.

use std::{sync::Arc, time::Duration};

use axum::body::Body;
use http::{HeaderMap, HeaderName, Method, Request, StatusCode};
use http_body_util::BodyExt;

use crate::serve::App;

const TICK: Duration = Duration::from_secs(2);
/// Every route is looked at again within this many ticks.
const ROUND: usize = 15;

/// Python states the fingerprint of its permission matrix to whoever sends `ASK`.
const ASK: &str = "x-oe-front";
/// The value of `ASK` that also says there may be events to deliver.
const OUTBOX: &str = "outbox";
const FINGERPRINT: &str = "x-oe-permissions";

/// Headers that belong to one answer and not to the server.
const PER_ANSWER: &[&str] = &[
    "connection",
    "content-encoding",
    "content-language",
    "content-length",
    "content-type",
    "date",
    "keep-alive",
    "transfer-encoding",
    "www-authenticate",
    FINGERPRINT,
    "x-request-id",
    "x-response-time",
];

/// What Python adds to every answer of a route, over HTTP and over HTTPS.
#[derive(Clone)]
pub struct Learned {
    pub http: HeaderMap,
    pub https: HeaderMap,
}

pub async fn run(app: Arc<App>) {
    let count = app.table.entries.len();
    let mut next = 0;
    loop {
        let batch = if app.any_open() { count.div_ceil(ROUND) } else { count };
        for step in 0..batch {
            let index = (next + step) % count;
            match look(&app, index).await {
                Ok(learned) => app.set_open(index, learned),
                Err(No::Answer) => app.set_open(index, None),
                // The other routes would say the same.
                Err(No::Server) => {
                    app.close_all();
                    break;
                }
            }
        }
        next = (next + batch) % count.max(1);
        tokio::time::sleep(TICK).await;
    }
}

enum No {
    /// This call was not answered in time.
    Answer,
    /// Python is not there, or it is still starting.
    Server,
}

async fn look(app: &App, index: usize) -> Result<Option<Learned>, No> {
    let route = &app.table.entries[index].route;
    let http = ask(app, &route.method, route.path, "http").await?;
    let https = ask(app, &route.method, route.path, "https").await?;
    Ok(http.zip(https).map(|(http, https)| Learned { http, https }))
}

/// Tells Python about new events as soon as a change is committed. The regular look says it again
/// while a write is switched on, so a lost call only costs time.
pub async fn announce(app: Arc<App>) {
    loop {
        app.events.notified().await;
        let request = Request::get(format!("http://{}/api/version", app.settings.upstream)).header(ASK, OUTBOX);
        let Ok(request) = request.body(Body::empty()) else { return };
        if let Ok(Ok(answer)) = tokio::time::timeout(Duration::from_secs(10), app.upstream.request(request)).await {
            let _ = answer.into_body().collect().await;
        }
    }
}

async fn ask(app: &App, method: &Method, path: &str, scheme: &str) -> Result<Option<HeaderMap>, No> {
    let any_id = "00000000-0000-0000-0000-000000000000";
    let path: Vec<&str> = path.split('/').map(|part| if part.starts_with('{') { any_id } else { part }).collect();
    let request = Request::builder()
        .method(method)
        .uri(format!("http://{}{}", app.settings.upstream, path.join("/")))
        .header("x-forwarded-proto", scheme)
        .header(ASK, if app.table.any_write() { OUTBOX } else { "probe" })
        .body(Body::empty())
        .map_err(|_| No::Answer)?;
    let answer = tokio::time::timeout(Duration::from_secs(10), app.upstream.request(request)).await;
    let answer = answer.map_err(|_| No::Answer)?.map_err(|_| No::Server)?;
    if answer.status() == StatusCode::SERVICE_UNAVAILABLE {
        return Err(No::Server);
    }
    let (head, body) = answer.into_parts();
    let fingerprint = head.headers.get(FINGERPRINT).and_then(|value| value.to_str().ok()).map(str::to_owned);
    app.set_matrix(fingerprint);
    // Read to the end, so that the connection can be used again.
    let _ = body.collect().await;
    Ok((head.status == StatusCode::UNAUTHORIZED).then(|| fixed(head.headers)))
}

fn fixed(mut headers: HeaderMap) -> HeaderMap {
    for name in PER_ANSWER {
        headers.remove(HeaderName::from_static(name));
    }
    headers
}
