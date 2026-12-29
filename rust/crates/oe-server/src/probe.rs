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
    "vary",
    "www-authenticate",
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
            app.set_open(module, look(&app, module).await);
            // Python is not up yet: the other modules would say the same.
            if !app.any_open() {
                break;
            }
        }
        next = (next + batch) % count.max(1);
        tokio::time::sleep(TICK).await;
    }
}

async fn look(app: &App, module: usize) -> Option<Learned> {
    let path = app.table.entries.iter().find(|entry| entry.module == module)?.route.path;
    Some(Learned { http: ask(app, path, "http").await?, https: ask(app, path, "https").await? })
}

async fn ask(app: &App, path: &str, scheme: &str) -> Option<HeaderMap> {
    let any_id = "00000000-0000-0000-0000-000000000000";
    let path: Vec<&str> = path.split('/').map(|part| if part.starts_with('{') { any_id } else { part }).collect();
    let request = Request::get(format!("http://{}{}", app.settings.upstream, path.join("/")))
        .header("x-forwarded-proto", scheme)
        .body(Body::empty())
        .ok()?;
    let answer = tokio::time::timeout(Duration::from_secs(10), app.upstream.request(request)).await.ok()?.ok()?;
    let (head, body) = answer.into_parts();
    // Read to the end, so that the connection can be used again.
    let _ = body.collect().await;
    (head.status == StatusCode::UNAUTHORIZED).then(|| fixed(head.headers))
}

fn fixed(mut headers: HeaderMap) -> HeaderMap {
    for name in PER_ANSWER {
        headers.remove(HeaderName::from_static(name));
    }
    headers
}
