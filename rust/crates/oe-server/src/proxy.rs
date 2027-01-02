//! Forwards a request to the Python server as it came, and its answer back.

use std::{convert::Infallible, net::IpAddr, sync::Arc};

use axum::{body::Body, response::Response};
use futures_util::stream;
use http::{
    HeaderMap, HeaderValue, Method, Request, StatusCode, Uri,
    header::{CONNECTION, CONTENT_LENGTH, CONTENT_TYPE, EXPECT, TRANSFER_ENCODING, UPGRADE},
};
use hyper_util::rt::TokioIo;

use crate::serve::{self, App};

const HOP_BY_HOP: &[&str] =
    &["connection", "keep-alive", "proxy-connection", "te", "trailer", "transfer-encoding", "upgrade"];

/// Remove the headers that only concern one connection.
fn strip_hop_by_hop(headers: &mut HeaderMap) {
    let named: Vec<String> = headers
        .get_all(CONNECTION)
        .iter()
        .filter_map(|value| value.to_str().ok())
        .flat_map(|value| value.split(','))
        .map(|name| name.trim().to_ascii_lowercase())
        .collect();
    for name in named.iter().map(String::as_str).chain(HOP_BY_HOP.iter().copied()) {
        headers.remove(name);
    }
}

fn wants_upgrade(headers: &HeaderMap) -> Option<HeaderValue> {
    let connection = headers.get(CONNECTION)?.to_str().ok()?;
    let asked = connection.split(',').any(|part| part.trim().eq_ignore_ascii_case("upgrade"));
    headers.get(UPGRADE).filter(|_| asked).cloned()
}

fn switch(headers: &mut HeaderMap, protocol: HeaderValue) {
    headers.insert(CONNECTION, HeaderValue::from_static("upgrade"));
    headers.insert(UPGRADE, protocol);
}

/// Point a request at the Python server.
fn address(app: &App, uri: &Uri) -> Option<Uri> {
    let path = uri.path_and_query().map_or("/", |path| path.as_str());
    format!("http://{}{path}", app.settings.upstream).parse().ok()
}

pub async fn forward(app: &Arc<App>, peer: IpAddr, mut request: Request<Body>) -> Response {
    let Some(uri) = address(app, request.uri()) else {
        return failure(StatusCode::BAD_REQUEST, "This address cannot be forwarded");
    };
    let head = *request.method() == Method::HEAD;
    let write = !matches!(*request.method(), Method::GET | Method::HEAD | Method::OPTIONS);
    let write = write.then(|| request.uri().path().to_owned());
    // The answer to a preflight speaks of the methods, not of the answers to come.
    let origin = serve::asks_from(request.headers()).filter(|_| request.method() != Method::OPTIONS);
    *request.uri_mut() = uri;
    *request.version_mut() = http::Version::HTTP_11;
    let upgrade = wants_upgrade(request.headers());
    let caller = upgrade.as_ref().map(|_| hyper::upgrade::on(&mut request));
    let headers = request.headers_mut();
    let chunked = headers.contains_key(TRANSFER_ENCODING);
    strip_hop_by_hop(headers);
    // This server already told the caller to go ahead.
    headers.remove(EXPECT);
    app.settings.trusted.stamp(headers, peer, app.beside_python);
    if chunked {
        // Without it the client would drop the body of a GET whose length is not known.
        headers.insert(TRANSFER_ENCODING, HeaderValue::from_static("chunked"));
    }
    if let Some(protocol) = upgrade {
        switch(headers, protocol);
    }

    let sent = app.upstream.request(request);
    let answer = match write {
        // In a task of its own: a caller that hangs up does not stop Python from writing, and what
        // the write makes stale is noted when Python has answered.
        Some(path) => {
            let app = Arc::clone(app);
            let noted = tokio::spawn(async move {
                let answer = sent.await;
                // Also after an error: the write may have happened.
                app.note_write(&path);
                answer
            });
            noted.await
        }
        None => Ok(sent.await),
    };
    let Ok(answer) = answer else {
        return failure(StatusCode::BAD_GATEWAY, "The application server did not answer");
    };
    let mut answer = match answer {
        Ok(answer) => answer,
        Err(error) => {
            tracing::warn!(%error, "the Python server did not answer");
            if error.is_connect() {
                app.close_all();
            }
            return failure(StatusCode::BAD_GATEWAY, "The application server is not reachable");
        }
    };
    app.note_origin(origin, &answer);
    let protocol = answer.headers().get(UPGRADE).cloned();
    strip_hop_by_hop(answer.headers_mut());
    if answer.status() == StatusCode::SWITCHING_PROTOCOLS
        && let (Some(caller), Some(protocol)) = (caller, protocol)
    {
        switch(answer.headers_mut(), protocol);
        let python = hyper::upgrade::on(&mut answer);
        tokio::spawn(async move {
            if let (Ok(caller), Ok(python)) = tokio::join!(caller, python) {
                let (mut caller, mut python) = (TokioIo::new(caller), TokioIo::new(python));
                let _ = tokio::io::copy_bidirectional(&mut caller, &mut python).await;
            }
        });
    }
    if app.settings.mark {
        answer.headers_mut().insert(serve::MARK, HeaderValue::from_static("python"));
    }
    if head && !answer.headers().contains_key(CONTENT_LENGTH) {
        // An empty body has a length, which would be told as the length of the file.
        return answer.map(|_| Body::from_stream(stream::empty::<Result<&'static str, Infallible>>()));
    }
    answer.map(Body::new)
}

/// Repeat a read in Python and drop the answer.
pub async fn repeat(app: &App, peer: IpAddr, uri: &Uri, mut headers: HeaderMap) {
    strip_hop_by_hop(&mut headers);
    app.settings.trusted.stamp(&mut headers, peer, app.beside_python);
    let Some(uri) = address(app, uri) else { return };
    let mut request = Request::new(Body::empty());
    *request.uri_mut() = uri;
    *request.headers_mut() = headers;
    if let Ok(answer) = app.upstream.request(request).await {
        let _ = http_body_util::BodyExt::collect(answer.into_body()).await;
    }
}

pub fn failure(status: StatusCode, detail: &str) -> Response {
    let mut response = Response::new(Body::from(serde_json::json!({ "detail": detail }).to_string()));
    *response.status_mut() = status;
    response.headers_mut().insert(CONTENT_TYPE, HeaderValue::from_static("application/json"));
    response
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn drops_the_headers_of_one_connection() {
        let mut headers = HeaderMap::new();
        for (name, value) in [("connection", "close, X-Private"), ("x-private", "1"), ("te", "trailers"), ("host", "h")]
        {
            headers.insert(name, value.parse().unwrap());
        }
        assert_eq!(wants_upgrade(&headers), None);
        strip_hop_by_hop(&mut headers);
        assert_eq!(headers.len(), 1);
        switch(&mut headers, HeaderValue::from_static("websocket"));
        assert_eq!(wants_upgrade(&headers).unwrap(), "websocket");
    }
}
