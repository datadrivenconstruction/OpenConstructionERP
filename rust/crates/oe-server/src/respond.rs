//! Turns an answer into the response the Python middleware would send.

use std::{io::Write, time::Duration};

use axum::{body::Body, response::Response};
use flate2::{Compression, write::GzEncoder};
use http::{HeaderMap, HeaderValue, StatusCode, header};

const COMPRESS_FROM: usize = 1024;

pub struct Answer {
    pub status: StatusCode,
    pub headers: HeaderMap,
    pub body: Vec<u8>,
    /// Whether [`pack`] has compressed the body.
    pub packed: bool,
    /// Whether to name JSON as the type.
    pub typed: bool,
}

pub struct About<'a> {
    pub request_id: &'a str,
    pub language: &'static str,
    pub took: Duration,
}

/// The id of a request: the caller's when it is well formed, a new one otherwise.
pub fn request_id(headers: &HeaderMap) -> String {
    let sent = headers.get("x-request-id").and_then(|value| value.to_str().ok()).map(str::trim);
    let fine = |id: &&str| {
        (1..=64).contains(&id.len()) && id.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
    };
    match sent.filter(fine) {
        Some(id) => id.to_owned(),
        None => uuid::Uuid::new_v4().simple().to_string()[..16].to_owned(),
    }
}

pub fn takes_gzip(request: &HeaderMap) -> bool {
    let accepted = request.get(header::ACCEPT_ENCODING).and_then(|value| value.to_str().ok());
    accepted.is_some_and(|value| value.to_ascii_lowercase().contains("gzip"))
}

/// Compress a long body for a caller that takes gzip. Says whether it did.
pub fn pack(mut body: Vec<u8>, gzip: bool) -> (Vec<u8>, bool) {
    if gzip && body.len() >= COMPRESS_FROM {
        let mut packed = GzEncoder::new(Vec::new(), Compression::new(6));
        if packed.write_all(&body).is_ok()
            && let Ok(packed) = packed.finish()
        {
            return (packed, true);
        }
    }
    body.shrink_to_fit();
    (body, false)
}

/// `answer.headers` holds the fixed headers of the module plus those of the answer itself.
pub fn build(answer: Answer, about: &About) -> Response {
    let Answer { status, mut headers, body, packed, typed } = answer;
    if packed {
        headers.insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
        add_vary(&mut headers);
    }
    if typed {
        headers.insert(header::CONTENT_TYPE, HeaderValue::from_static("application/json"));
    }
    if status != StatusCode::NO_CONTENT && status != StatusCode::NOT_MODIFIED {
        headers.insert(header::CONTENT_LENGTH, body.len().into());
    }
    headers.insert(header::CONTENT_LANGUAGE, HeaderValue::from_static(about.language));
    for (name, value) in [
        ("x-request-id", about.request_id.to_owned()),
        ("x-response-time", format!("{:.3}s", about.took.as_secs_f64())),
    ] {
        if let Ok(value) = HeaderValue::from_str(&value) {
            headers.insert(name, value);
        }
    }
    let mut response = Response::new(Body::from(body));
    *response.status_mut() = status;
    *response.headers_mut() = headers;
    response
}

/// Python's compression runs last, so its word comes after what the server already varies on.
fn add_vary(headers: &mut HeaderMap) {
    let before = headers.get(header::VARY).and_then(|value| value.to_str().ok()).unwrap_or_default();
    if before.to_ascii_lowercase().contains("accept-encoding") {
        return;
    }
    let all = if before.is_empty() { "Accept-Encoding".to_owned() } else { format!("{before}, Accept-Encoding") };
    if let Ok(all) = HeaderValue::from_str(&all) {
        headers.insert(header::VARY, all);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn request_ids() {
        let id = |value: &str| {
            let mut headers = HeaderMap::new();
            headers.insert("x-request-id", value.parse().unwrap());
            request_id(&headers)
        };
        assert_eq!(id(" abc_1-2 "), "abc_1-2");
        assert_eq!(id("bad id").len(), 16);
        assert_eq!(id(&"a".repeat(65)).len(), 16);
        assert_eq!(request_id(&HeaderMap::new()).len(), 16);
    }

    #[test]
    fn keeps_what_the_server_varies_on() {
        for (before, after) in [("", "Accept-Encoding"), ("Origin", "Origin, Accept-Encoding")] {
            let mut headers = HeaderMap::new();
            if !before.is_empty() {
                headers.insert(header::VARY, HeaderValue::from_static(before));
            }
            add_vary(&mut headers);
            add_vary(&mut headers);
            assert_eq!(headers[header::VARY], after);
        }
    }

    #[test]
    fn compresses_long_answers_on_request() {
        let mut request = HeaderMap::new();
        request.insert(header::ACCEPT_ENCODING, HeaderValue::from_static("br, GZIP"));
        let encoding = |size, request: &HeaderMap| {
            let (body, packed) = pack(vec![b' '; size], takes_gzip(request));
            let answer = Answer { status: StatusCode::OK, headers: HeaderMap::new(), body, packed, typed: true };
            let about = About { request_id: "r", language: "en", took: Duration::ZERO };
            build(answer, &about).headers().get(header::CONTENT_ENCODING).cloned()
        };
        assert_eq!(encoding(1024, &request).unwrap(), "gzip");
        assert_eq!(encoding(1023, &request), None);
        assert_eq!(encoding(1024, &HeaderMap::new()), None);
    }
}
