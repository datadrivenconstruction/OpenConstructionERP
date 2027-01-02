//! The proxy against a small stand-in for the Python server.

use std::{
    collections::HashSet,
    convert::Infallible,
    net::SocketAddr,
    sync::Arc,
    time::{Duration, Instant},
};

use axum::{Router, body::Body, extract::Request, response::Response, routing::any};
use futures_util::stream;
use http::StatusCode;
use http_body_util::BodyExt;
use hyper_util::rt::TokioIo;
use oe_core::{
    Settings,
    config::{Env, Switches},
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpSocket, TcpStream},
};

use crate::{serve, table::Table};

async fn listen(router: Router) -> SocketAddr {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let service = router.into_make_service_with_connect_info::<SocketAddr>();
    tokio::spawn(async move { axum::serve(listener, service).await });
    address
}

/// An address that refuses connections. The port stays bound while the socket lives, so no
/// listener of this or another test can be given it in the meantime.
fn dead() -> (TcpSocket, SocketAddr) {
    let socket = TcpSocket::new_v4().unwrap();
    socket.bind("127.0.0.1:0".parse().unwrap()).unwrap();
    let address = socket.local_addr().unwrap();
    (socket, address)
}

async fn echo(request: Request) -> Response {
    let head = format!("{} {}\n{:?}\n", request.method(), request.uri(), request.headers());
    let size = request.into_body().collect().await.unwrap().to_bytes().len();
    Response::builder()
        .status(StatusCode::IM_A_TEAPOT)
        .header("x-kept", "1")
        .body(format!("{head}{size}").into())
        .unwrap()
}

async fn drip() -> Response {
    let parts = stream::unfold(0, |n| async move {
        if n == 3 {
            return None;
        }
        tokio::time::sleep(Duration::from_millis(300)).await;
        Some((Ok::<_, Infallible>("part;"), n + 1))
    });
    Response::new(Body::from_stream(parts))
}

async fn upgrade(mut request: Request) -> Response {
    let socket = hyper::upgrade::on(&mut request);
    tokio::spawn(async move {
        let mut socket = TokioIo::new(socket.await.unwrap());
        let mut word = [0; 4];
        socket.read_exact(&mut word).await.unwrap();
        word.reverse();
        socket.write_all(&word).await.unwrap();
    });
    let response = Response::builder().status(101).header("connection", "upgrade").header("upgrade", "websocket");
    response.body(Body::empty()).unwrap()
}

/// A front server without a database before `upstream`: it forwards everything.
async fn front(upstream: &str) -> SocketAddr {
    let env = Env::from_pairs(&[("OE_RUST_UPSTREAM", &format!("http://{upstream}"))]);
    let table = Table::new(oe_modules::all(), &Switches::default()).unwrap();
    listen(serve::router(serve::App::new(Arc::new(Settings::load(&env).unwrap()), table))).await
}

async fn pair() -> SocketAddr {
    let router = Router::new().route("/drip", any(drip)).route("/ws", any(upgrade)).fallback(echo);
    front(&listen(router).await.to_string()).await
}

/// Send raw text and read until the server closes.
async fn raw(address: SocketAddr, text: &str) -> String {
    let mut stream = TcpStream::connect(address).await.unwrap();
    stream.write_all(text.as_bytes()).await.unwrap();
    let mut answer = Vec::new();
    stream.read_to_end(&mut answer).await.unwrap();
    String::from_utf8(answer).unwrap()
}

#[tokio::test]
async fn forwards_requests_unchanged() {
    let front = pair().await;
    let answer = raw(
        front,
        "POST /a%2Fb//c?x=%20&y HTTP/1.1\r\nHost: shop.example\r\nX-Own: v\r\nConnection: close, X-Hop\r\n\
         X-Hop: 1\r\nX-Forwarded-For: 203.0.113.9\r\nContent-Length: 5\r\n\r\nhello",
    )
    .await;
    assert!(answer.starts_with("HTTP/1.1 418"), "{answer}");
    for part in [
        "x-kept: 1",
        "POST /a%2Fb//c?x=%20&y",
        "\"host\": \"shop.example\"",
        "\"x-own\": \"v\"",
        "\"x-forwarded-for\": \"203.0.113.9, 127.0.0.1\"",
    ] {
        assert!(answer.contains(part), "{part} in {answer}");
    }
    assert!(!answer.contains("x-hop"), "{answer}");
    assert!(answer.trim_end().ends_with("\n5"), "{answer}");
}

#[tokio::test]
async fn keeps_the_body_of_a_get_without_a_length() {
    let head = "GET /a HTTP/1.1\r\nHost: h\r\nConnection: close\r\nTransfer-Encoding: chunked\r\n\r\n";
    let answer = raw(pair().await, &format!("{head}5\r\nhello\r\n0\r\n\r\n")).await;
    assert!(answer.trim_end().ends_with("\n5"), "{answer}");
    assert!(!answer.contains("x-forwarded-for"), "{answer}");
}

#[tokio::test]
async fn an_owned_route_is_forwarded_without_a_database() {
    let answer =
        raw(pair().await, "GET /api/v1/notifications/unread-count/ HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n")
            .await;
    assert!(answer.starts_with("HTTP/1.1 418"), "{answer}");
}

#[tokio::test]
async fn streams_answers_as_they_come() {
    let mut stream = TcpStream::connect(pair().await).await.unwrap();
    let start = Instant::now();
    stream.write_all(b"GET /drip HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n").await.unwrap();
    let mut seen = String::new();
    let mut buffer = [0; 1024];
    while !seen.contains("part;") {
        let size = stream.read(&mut buffer).await.unwrap();
        seen.push_str(std::str::from_utf8(&buffer[..size]).unwrap());
    }
    let first = start.elapsed();
    stream.read_to_string(&mut seen).await.unwrap();
    assert_eq!(seen.matches("part;").count(), 3);
    assert!(start.elapsed() - first > Duration::from_millis(400), "the first part was held back");
}

#[tokio::test]
async fn tells_the_length_of_a_head_only_when_python_does() {
    let front = pair().await;
    let answer = raw(front, "HEAD /drip HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n").await;
    assert!(answer.starts_with("HTTP/1.1 200"), "{answer}");
    assert!(!answer.contains("content-length") && !answer.contains("transfer-encoding"), "{answer}");
    let answer = raw(front, "HEAD /a HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n").await;
    assert!(answer.contains("content-length: ") && !answer.contains("content-length: 0\r\n"), "{answer}");
}

#[tokio::test]
async fn passes_a_large_upload() {
    let size = 20 * 1024 * 1024;
    let mut stream = TcpStream::connect(pair().await).await.unwrap();
    let head = format!("PUT /up HTTP/1.1\r\nHost: h\r\nConnection: close\r\nContent-Length: {size}\r\n\r\n");
    stream.write_all(head.as_bytes()).await.unwrap();
    stream.write_all(&vec![b'x'; size]).await.unwrap();
    let mut answer = String::new();
    stream.read_to_string(&mut answer).await.unwrap();
    assert!(answer.ends_with(&format!("\n{size}")), "{answer}");
}

#[tokio::test]
async fn joins_the_two_ends_of_a_socket() {
    let mut stream = TcpStream::connect(pair().await).await.unwrap();
    let head = "GET /ws HTTP/1.1\r\nHost: h\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n";
    stream.write_all(head.as_bytes()).await.unwrap();
    let mut seen = Vec::new();
    while !seen.ends_with(b"\r\n\r\n") {
        seen.push(stream.read_u8().await.unwrap());
    }
    assert!(seen.starts_with(b"HTTP/1.1 101"));
    stream.write_all(b"ping").await.unwrap();
    let mut word = [0; 4];
    stream.read_exact(&mut word).await.unwrap();
    assert_eq!(&word, b"gnip");
}

#[tokio::test]
async fn says_when_python_is_gone() {
    let (_held, closed) = dead();
    let answer = raw(front(&closed.to_string()).await, "GET / HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n").await;
    assert!(answer.starts_with("HTTP/1.1 502"), "{answer}");
}

#[tokio::test]
async fn opens_a_route_only_while_python_refuses_strangers() {
    let refusal = || async { (StatusCode::UNAUTHORIZED, [("x-api-version", "7")], "no") };
    let starting = || async { StatusCode::SERVICE_UNAVAILABLE };
    // Every route, whether it is off by default or not.
    let modules = oe_modules::all().iter().map(|module| module.name.to_owned()).collect();
    let of_module = |module: oe_core::Module| {
        let writes = module.routes.into_iter().filter(oe_core::module::Route::writes);
        writes.map(move |route| format!("{}.{}", module.name, route.name))
    };
    let writes = oe_modules::all().into_iter().flat_map(of_module).collect();
    let switches = Switches { on: modules, off: Vec::new(), writes };
    let table = || Table::new(oe_modules::all(), &switches).unwrap();
    let paths: Vec<&str> = table().entries.iter().map(|entry| entry.route.path).collect();
    let last = *paths.last().unwrap();
    let (_held, closed) = dead();
    let upstreams = [
        (listen(Router::new().fallback(refusal)).await, paths.clone()),
        (listen(Router::new().route(last, any(refusal))).await, vec![last]),
        (listen(Router::new()).await, vec![]),
        (listen(Router::new().fallback(starting)).await, vec![]),
        (closed, vec![]),
    ];
    for (upstream, expected) in upstreams {
        let env = Env::from_pairs(&[("OE_RUST_UPSTREAM", &format!("http://{upstream}"))]);
        let app = serve::App::new(Arc::new(Settings::load(&env).unwrap()), table());
        let probe = tokio::spawn(crate::probe::run(app.clone()));
        let open = || -> Vec<&str> {
            let known = paths.iter().enumerate().filter(|(index, _)| app.learned(*index).is_some());
            known.map(|(_, path)| *path).collect()
        };
        tokio::time::sleep(Duration::from_millis(1500)).await;
        // The more routes there are, the longer the first look at all of them takes.
        for _ in 0..60 {
            if open().len() >= expected.len() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(500)).await;
        }
        let open = open();
        // Routes that are known by the same headers share them.
        let shared: HashSet<_> =
            (0..paths.len()).filter_map(|index| app.learned(index)).map(|l| Arc::as_ptr(&l)).collect();
        assert_eq!(shared.len(), usize::from(!expected.is_empty()), "{upstream}");
        assert_eq!(open, expected, "{upstream}");
        app.close_all();
        assert!(!app.any_open());
        probe.abort();
    }
}
