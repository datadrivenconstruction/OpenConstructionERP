//! Watches the Python server: is it up, does it serve the route, which fixed headers does it
//! add. A route is answered here only while Python is known to refuse an anonymous call to it
//! with 401, so a starting server, a missing module or a changed route all stay with Python. A
//! route that also answers without sign-in is known by its own words for an id or query it refuses,
//! or, when it has nothing to refuse, by the JSON it answers.

use std::{sync::Arc, time::Duration};

use axum::body::Body;
use http::{HeaderMap, HeaderName, HeaderValue, Request, StatusCode, header::CONTENT_TYPE};
use http_body_util::BodyExt;
use oe_core::Route;
use serde_json::Value;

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
    "etag",
    "keep-alive",
    "last-modified",
    "set-cookie",
    "transfer-encoding",
    "www-authenticate",
    FINGERPRINT,
    "x-request-id",
    "x-response-time",
];

/// What Python adds to every answer of a route, over HTTP and over HTTPS.
#[derive(Clone, PartialEq, Eq)]
pub struct Learned {
    pub http: HeaderMap,
    pub https: HeaderMap,
}

pub async fn run(app: Arc<App>) {
    let count = app.table.entries.len();
    let mut next = 0;
    let mut late = vec![false; count];
    loop {
        let batch = if app.any_open() { count.div_ceil(ROUND) } else { count };
        for step in 0..batch {
            let index = (next + step) % count;
            if !app.table.entries[index].enabled {
                continue;
            }
            match judge(look(&app, index).await, &mut late[index]) {
                Verdict::Known(learned) => app.set_open(index, learned),
                Verdict::Unchanged => {}
                // The other routes would say the same.
                Verdict::Gone => {
                    app.close_all();
                    break;
                }
            }
        }
        next = (next + batch) % count.max(1);
        if batch == count {
            // A look at every route leaves more behind than many reads.
            app.room.untidy();
        }
        tokio::time::sleep(TICK).await;
    }
}

enum Verdict {
    /// What the route is known by from now on, or that it stays with Python.
    Known(Option<Learned>),
    Unchanged,
    Gone,
}

/// One late answer only says that Python is busy, and more requests would not help it. A route is
/// given up when the next look at it is late too. Any other answer counts at once.
fn judge(seen: Result<Option<Learned>, No>, late: &mut bool) -> Verdict {
    let before = std::mem::replace(late, matches!(seen, Err(No::Answer)));
    match seen {
        Ok(learned) => Verdict::Known(learned),
        Err(No::Answer) if before => Verdict::Known(None),
        Err(No::Answer) => Verdict::Unchanged,
        Err(No::Server) => Verdict::Gone,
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
    let http = ask(app, route, "http").await?;
    let https = ask(app, route, "https").await?;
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

async fn ask(app: &App, route: &Route, scheme: &str) -> Result<Option<HeaderMap>, No> {
    let any_id = "00000000-0000-0000-0000-000000000000";
    let path: Vec<&str> = route.path.split('/').map(|part| if part.starts_with('{') { any_id } else { part }).collect();
    let request = Request::builder()
        .method(&route.method)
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
    let json = head
        .headers
        .get(CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .is_some_and(|value| value.starts_with("application/json"));
    // Read to the end, so that the connection can be used again.
    let body = body.collect().await.map(|body| body.to_bytes()).unwrap_or_default();
    Ok(serves(route.anonymous, head.status, json, &body).then(|| fixed(head.headers)))
}

/// Whether this answer to an anonymous call shows that Python has the route.
fn serves(anonymous: bool, status: StatusCode, json: bool, body: &[u8]) -> bool {
    match status {
        StatusCode::UNAUTHORIZED => true,
        // The page of the app answers any path that no route has, but not with JSON.
        StatusCode::OK => anonymous && json && serde_json::from_slice::<Value>(body).is_ok(),
        StatusCode::UNPROCESSABLE_ENTITY => anonymous,
        // For a path that no route has, Python says just "Not Found".
        StatusCode::NOT_FOUND => {
            let body: Value = serde_json::from_slice(body).unwrap_or_default();
            anonymous && body["detail"].as_str().is_some_and(|detail| detail != "Not Found")
        }
        _ => false,
    }
}

fn fixed(mut headers: HeaderMap) -> HeaderMap {
    for name in PER_ANSWER {
        headers.remove(HeaderName::from_static(name));
    }
    own(&headers)
}

/// A copy that holds on to nothing else. A header as received keeps the whole buffer it was read into.
pub fn own(headers: &HeaderMap) -> HeaderMap {
    let mut copy = HeaderMap::with_capacity(headers.keys_len());
    for (name, value) in headers {
        let name = HeaderName::from_bytes(name.as_str().as_bytes());
        if let (Ok(name), Ok(mut kept)) = (name, HeaderValue::from_bytes(value.as_bytes())) {
            kept.set_sensitive(value.is_sensitive());
            copy.append(name, kept);
        }
    }
    copy
}

#[cfg(test)]
mod tests {
    use super::*;

    fn learned() -> Learned {
        Learned { http: HeaderMap::new(), https: HeaderMap::new() }
    }

    #[test]
    fn copies_headers_as_they_are() {
        let mut headers = HeaderMap::new();
        for (name, value) in
            [("x-api-version", "7"), ("vary", "Origin"), ("vary", "Accept"), ("x-frame-options", "DENY")]
        {
            headers.append(HeaderName::from_static(name), HeaderValue::from_static(value));
        }
        assert_eq!(own(&headers), headers);
    }

    #[test]
    fn gives_a_route_up_at_the_second_late_look_in_a_row() {
        let mut late = false;
        assert!(matches!(judge(Err(No::Answer), &mut late), Verdict::Unchanged));
        assert!(matches!(judge(Ok(Some(learned())), &mut late), Verdict::Known(Some(_))));
        assert!(matches!(judge(Err(No::Answer), &mut late), Verdict::Unchanged));
        assert!(matches!(judge(Err(No::Answer), &mut late), Verdict::Known(None)));
    }

    #[test]
    fn gives_a_route_up_at_once_for_another_answer() {
        for mut late in [false, true] {
            assert!(matches!(judge(Ok(None), &mut late), Verdict::Known(None)));
            assert!(!late);
        }
    }

    #[test]
    fn closes_every_route_at_once_without_a_server() {
        for mut late in [false, true] {
            assert!(matches!(judge(Err(No::Server), &mut late), Verdict::Gone));
        }
    }

    #[test]
    fn knows_a_route_by_its_refusal() {
        let missing = br#"{"detail":"Not Found"}"#;
        let own = br#"{"detail":"Cost item not found"}"#;
        for anonymous in [false, true] {
            assert!(serves(anonymous, StatusCode::UNAUTHORIZED, true, b""));
            assert!(!serves(anonymous, StatusCode::NOT_FOUND, true, missing));
            assert!(!serves(anonymous, StatusCode::NOT_FOUND, false, b"<html>"));
            assert_eq!(serves(anonymous, StatusCode::NOT_FOUND, true, own), anonymous);
            assert_eq!(serves(anonymous, StatusCode::UNPROCESSABLE_ENTITY, true, b""), anonymous);
        }
    }

    #[test]
    fn knows_an_anonymous_route_by_its_json() {
        assert!(serves(true, StatusCode::OK, true, b"[]"));
        assert!(serves(true, StatusCode::OK, true, br#"{"items":[],"total":0}"#));
        // A route that has to be signed in to and answers without is not the route that was ported.
        assert!(!serves(false, StatusCode::OK, true, b"[]"));
        assert!(!serves(true, StatusCode::OK, false, b"<!doctype html>"));
        assert!(!serves(true, StatusCode::OK, false, b"[]"));
        assert!(!serves(true, StatusCode::OK, true, b"<!doctype html>"));
    }
}
