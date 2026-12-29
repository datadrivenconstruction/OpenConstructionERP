//! Watches the Python server: is it up, does it serve the module, which fixed headers does it
//! add. A module is answered here only while Python is known to refuse an anonymous call to it
//! with 401, so a starting server, a missing module or a changed route all stay with Python.

use std::{sync::Arc, time::Duration};

use axum::body::Body;
use http::{HeaderMap, HeaderName, Request, StatusCode};
use http_body_util::BodyExt;

use crate::serve::App;

const TICK: Duration = Duration::from_secs(2);
/// Every module is looked at again within this many ticks.
const ROUND: usize = 15;

/// Python states the fingerprint of its permission matrix to whoever sends `ASK`.
const ASK: &str = "x-oe-front";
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

/// What Python adds to every answer of a module, over HTTP and over HTTPS.
#[derive(Clone)]
pub struct Learned {
    pub http: HeaderMap,
    pub https: HeaderMap,
}

pub async fn run(app: Arc<App>) {
    let count = app.table.modules.len();
    let mut next = 0;
    loop {
        let batch = if app.any_open() { count.div_ceil(ROUND) } else { count };
        for step in 0..batch {
            let module = (next + step) % count;
            let seen = look(&app, module).await;
            let silent = seen.is_err();
            app.set_open(module, seen.unwrap_or_default());
            // Python is not up yet: the other modules would say the same.
            if silent && !app.any_open() {
                break;
            }
        }
        next = (next + batch) % count.max(1);
        tokio::time::sleep(TICK).await;
    }
}

/// Python did not answer at all.
struct Silent;

async fn look(app: &App, module: usize) -> Result<Option<Learned>, Silent> {
    let Some(entry) = app.table.entries.iter().find(|entry| entry.module == module) else { return Ok(None) };
    let http = ask(app, entry.route.path, "http").await?;
    let https = ask(app, entry.route.path, "https").await?;
    Ok(http.zip(https).map(|(http, https)| Learned { http, https }))
}

async fn ask(app: &App, path: &str, scheme: &str) -> Result<Option<HeaderMap>, Silent> {
    let any_id = "00000000-0000-0000-0000-000000000000";
    let path: Vec<&str> = path.split('/').map(|part| if part.starts_with('{') { any_id } else { part }).collect();
    let request = Request::get(format!("http://{}{}", app.settings.upstream, path.join("/")))
        .header("x-forwarded-proto", scheme)
        .header(ASK, "probe")
        .body(Body::empty())
        .map_err(|_| Silent)?;
    let answer = tokio::time::timeout(Duration::from_secs(10), app.upstream.request(request)).await;
    let Ok(Ok(answer)) = answer else { return Err(Silent) };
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
