// SPDX-License-Identifier: GPL-3.0-or-later
//! Hostile HTTP input for the reports server (ADR 0018): a body over the
//! 64 KiB limit, a Content-Length that does not match the body, a chunked
//! body that never ends, an admin key that is not the configured one, the
//! same report sent again, an identifier with `../`, thousands of reports
//! from one address, and Unicode in request headers.
//!
//! Most cases go through the router the same way `tests/http.rs` does. Cases
//! that depend on HTTP/1.1 framing (a lying Content-Length, a chunked body
//! without an end, a raw header that is not ASCII) start the router on a
//! loopback port and write the request to that socket; nothing here reaches
//! a network outside this machine.
//!
//! All personal data here is made up (documentation IP addresses from
//! TEST-NET-1/2/3, `example.org`, invented UUIDs). The server is never run
//! as root.

#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::atomic::{AtomicI64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use axum::body::Body;
use axum::http::{HeaderValue, Request, StatusCode, header};
use http_body_util::BodyExt;
use serde_json::{Value, json};
use tower::ServiceExt;
use vilna_reports_protocol::MAX_BODY_BYTES;
use vilna_reports_server::app::{AppState, Clock, router};
use vilna_reports_server::config::Config;
use vilna_reports_server::store::Store;
use vilna_reports_server::tracker::Tracker;

const KEY: &str = "0123456789abcdef0123456789abcdef";
/// A different 32-character key: same length as the configured one, not it.
const OTHER_KEY: &str = "fedcba9876543210fedcba9876543210";
const ID1: &str = "11111111-1111-4111-8111-111111111111";
const ID2: &str = "22222222-2222-4222-8222-222222222222";
const ID3: &str = "33333333-3333-4333-8333-333333333333";
const ID4: &str = "44444444-4444-4444-8444-444444444444";
const ADDR_A: &str = "203.0.113.7";
const ADDR_B: &str = "198.51.100.9";
const ADDR_C: &str = "192.0.2.60";
/// The server closes an unfinished body after 15 seconds.
const BODY_TIMEOUT: Duration = Duration::from_secs(15);
/// How long a test waits for a finished response, or for that timeout plus a
/// little slack.
const WAIT_SHORT: Duration = Duration::from_secs(5);
const WAIT_TIMEOUT: Duration = Duration::from_secs(18);

#[derive(Default)]
struct FakeGitHub {
    issues: Mutex<Vec<(String, String)>>,
    comments: Mutex<Vec<(i64, String)>>,
}

struct Fake(Arc<FakeGitHub>);

impl Tracker for Fake {
    fn create(&self, title: &str, body: &str) -> Result<i64, String> {
        let mut issues = self.0.issues.lock().unwrap();
        issues.push((title.into(), body.into()));
        Ok(100 + issues.len() as i64)
    }
    fn comment(&self, issue: i64, body: &str) -> Result<(), String> {
        self.0.comments.lock().unwrap().push((issue, body.into()));
        Ok(())
    }
    fn issue_url(&self, issue: i64) -> String {
        format!("https://github.com/example/vilna/issues/{issue}")
    }
}

struct Server {
    state: Arc<AppState>,
    /// Set when the test starts a loopback listener.
    addr: Option<SocketAddr>,
}

fn server() -> Server {
    let clock = Arc::new(AtomicI64::new(1_800_000_000));
    let c = clock.clone();
    let now: Clock = Arc::new(move || c.load(Ordering::SeqCst));
    let config = Config {
        database: ":memory:".into(),
        admin_key: Some(KEY.into()),
        trust_proxy: true,
        ..Config::default()
    };
    let store = Store::open(&config.database).unwrap();
    let state = Arc::new(AppState::new(
        config,
        store,
        Box::new(Fake(Arc::new(FakeGitHub::default()))),
        now,
    ));
    Server { state, addr: None }
}

impl Server {
    async fn listen(&mut self) -> SocketAddr {
        if let Some(addr) = self.addr {
            return addr;
        }
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let state = self.state.clone();
        tokio::spawn(async move {
            axum::serve(
                listener,
                router(state).into_make_service_with_connect_info::<SocketAddr>(),
            )
            .await
            .unwrap();
        });
        for _ in 0..100 {
            if tokio::net::TcpStream::connect(addr).await.is_ok() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
        self.addr = Some(addr);
        addr
    }

    async fn send(
        &self,
        req: Request<Body>,
    ) -> (StatusCode, axum::http::HeaderMap, Value, Vec<u8>) {
        let res = router(self.state.clone()).oneshot(req).await.unwrap();
        let status = res.status();
        let headers = res.headers().clone();
        let bytes = res.into_body().collect().await.unwrap().to_bytes();
        let body = serde_json::from_slice(&bytes)
            .unwrap_or(Value::String(String::from_utf8_lossy(&bytes).into()));
        (status, headers, body, bytes.to_vec())
    }

    async fn post_at(&self, path: &str, addr: &str, body: Value) -> (StatusCode, Value) {
        let req = Request::post(path)
            .header(header::CONTENT_TYPE, "application/json")
            .header("x-forwarded-for", addr)
            .body(Body::from(body.to_string()))
            .unwrap();
        let (s, _, b, _) = self.send(req).await;
        (s, b)
    }

    async fn post(&self, path: &str, body: Value) -> (StatusCode, Value) {
        self.post_at(path, ADDR_A, body).await
    }

    async fn post_bytes(&self, path: &str, addr: &str, bytes: Vec<u8>) -> StatusCode {
        let req = Request::post(path)
            .header(header::CONTENT_TYPE, "application/json")
            .header("x-forwarded-for", addr)
            .body(Body::from(bytes))
            .unwrap();
        self.send(req).await.0
    }

    async fn get(&self, path: &str) -> (StatusCode, Value) {
        let (s, _, b, _) = self
            .send(Request::get(path).body(Body::empty()).unwrap())
            .await;
        (s, b)
    }

    async fn admin(&self, method: &str, path: &str, key: &str) -> (StatusCode, Value, Vec<u8>) {
        let req = Request::builder()
            .method(method)
            .uri(path)
            .header(header::AUTHORIZATION, format!("Bearer {key}"))
            .body(Body::empty())
            .unwrap();
        let (s, _, b, raw) = self.send(req).await;
        (s, b, raw)
    }

    async fn raw(&self, request: &[u8], wait: Duration) -> Raw {
        let addr = self.addr.expect("listen() first");
        let request = request.to_vec();
        tokio::task::spawn_blocking(move || raw_http(addr, &request, wait))
            .await
            .unwrap()
    }

    fn not_stored(&self, id: &str) {
        let group = self.state.store.group_of_report(id).unwrap();
        assert!(group.is_none(), "report {id} should not have been stored");
    }
}

struct Raw {
    status: u16,
    head: String,
    body: Vec<u8>,
    elapsed: Duration,
}

impl Raw {
    fn text(&self) -> String {
        String::from_utf8_lossy(&self.body).into_owned()
    }
}

/// Talks HTTP/1.1 over a loopback socket. The tokio dependency in this
/// crate has no `io-util` feature, so this uses the standard library.
fn raw_http(addr: SocketAddr, request: &[u8], wait: Duration) -> Raw {
    let start = Instant::now();
    let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_secs(2)) {
        Ok(s) => s,
        Err(_) => {
            return Raw {
                status: 0,
                head: String::new(),
                body: Vec::new(),
                elapsed: start.elapsed(),
            };
        }
    };
    let _ = stream.set_nodelay(true);
    let _ = stream.set_write_timeout(Some(Duration::from_secs(5)));
    let _ = stream.set_read_timeout(Some(wait));
    if stream.write_all(request).is_err() {
        return parse_raw(Vec::new(), start.elapsed());
    }
    let _ = stream.flush();
    let mut buf = Vec::new();
    let _ = stream.read_to_end(&mut buf);
    parse_raw(buf, start.elapsed())
}

fn parse_raw(buf: Vec<u8>, elapsed: Duration) -> Raw {
    let split = buf
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .map(|i| i + 4)
        .unwrap_or(buf.len());
    let head = String::from_utf8_lossy(&buf[..split.min(buf.len())]).into_owned();
    let body = buf.get(split..).unwrap_or(&[]).to_vec();
    let status = head
        .split([' ', '\r', '\n'])
        .nth(1)
        .and_then(|s| s.parse().ok())
        .unwrap_or(0);
    Raw {
        status,
        head,
        body,
        elapsed,
    }
}

fn crash(id: &str) -> Value {
    json!({
        "schema": 1,
        "id": id,
        "program": {"name": "org.example.Notes", "version": "0.2.0", "packaging": "flatpak"},
        "image": "Vilna Blavet 0.1",
        "kind": "signal",
        "signal": "SIGSEGV",
        "frames": [
            {"module": "libexample.so.1", "build_id": "0a1b2c3d4e5f60718293", "offset": "0x4f2a1"},
            {"module": "notes", "build_id": "ffeeddccbbaa99887766", "offset": "0x1200", "function": "notes_open"}
        ],
        "locale": "uk",
        "arch": "x86_64"
    })
}

fn feedback(id: &str) -> Value {
    json!({
        "schema": 1,
        "id": id,
        "kind": "bug",
        "channel": "window",
        "locale": "en",
        "text": "The window did not open."
    })
}

/// A version-4 UUID derived from a counter, unique in one test.
fn uuid(n: u32) -> String {
    format!("{n:08x}-0000-4000-8000-000000000000")
}

/// A crash report whose JSON body is exactly `n` bytes.
fn crash_of_size(id: &str, n: usize) -> Vec<u8> {
    let prefix = format!(
        "{{\"schema\":1,\"id\":\"{id}\",\"program\":{{\"name\":\"org.example.app\"}},\"kind\":\"panic\",\"pad\":\""
    );
    let suffix = "\"}";
    let fill = n.saturating_sub(prefix.len() + suffix.len());
    let mut out = Vec::with_capacity(n);
    out.extend_from_slice(prefix.as_bytes());
    out.extend(std::iter::repeat_n(b'y', fill));
    out.extend_from_slice(suffix.as_bytes());
    assert_eq!(out.len(), n);
    out
}

fn post_raw(
    host: SocketAddr,
    path: &str,
    addr: &str,
    body: &str,
    content_length: Option<usize>,
) -> Vec<u8> {
    let cl = content_length.unwrap_or(body.len());
    format!(
        "POST {path} HTTP/1.1\r\n\
         Host: {host}\r\n\
         Content-Type: application/json\r\n\
         Content-Length: {cl}\r\n\
         X-Forwarded-For: {addr}\r\n\
         Connection: close\r\n\
         \r\n\
         {body}"
    )
    .into_bytes()
}

fn get_raw(host: SocketAddr, path: &str, extra_headers: &str) -> Vec<u8> {
    format!("GET {path} HTTP/1.1\r\nHost: {host}\r\n{extra_headers}Connection: close\r\n\r\n")
        .into_bytes()
}

fn is_client_error(status: u16) -> bool {
    (400..500).contains(&status)
}

fn looks_like_a_file_body(body: &[u8]) -> bool {
    let text = String::from_utf8_lossy(body);
    text.contains("root:x:") || text.contains("/bin/bash") || text.contains("[boot loader]")
}

// ------------------------------------------------------------- body size --

#[tokio::test]
async fn a_body_of_exactly_64_kib_is_accepted() {
    let s = server();
    let status = s
        .post_bytes("/v1/crash", ADDR_A, crash_of_size(ID1, MAX_BODY_BYTES))
        .await;
    assert_eq!(status, StatusCode::CREATED);
    assert!(s.state.store.group_of_report(ID1).unwrap().is_some());
}

#[tokio::test]
async fn a_body_one_byte_over_64_kib_is_refused() {
    let s = server();
    let status = s
        .post_bytes("/v1/crash", ADDR_A, crash_of_size(ID1, MAX_BODY_BYTES + 1))
        .await;
    assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE);
    s.not_stored(ID1);

    let status = s
        .post_bytes(
            "/v1/feedback",
            ADDR_A,
            crash_of_size(ID2, MAX_BODY_BYTES + 1),
        )
        .await;
    assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE);
}

#[tokio::test]
async fn a_body_of_one_mebibyte_is_refused_and_the_server_stays_up() {
    let s = server();
    let status = s
        .post_bytes("/v1/crash", ADDR_A, crash_of_size(ID1, 1024 * 1024))
        .await;
    assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE);
    s.not_stored(ID1);
    let (status, body) = s.post("/v1/crash", crash(ID2)).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_content_length_over_the_limit_is_refused_without_waiting() {
    let mut s = server();
    let addr = s.listen().await;
    let body = crash(ID1).to_string();
    let start = Instant::now();
    let got = s
        .raw(
            &post_raw(addr, "/v1/crash", ADDR_A, &body, Some(MAX_BODY_BYTES + 1)),
            WAIT_SHORT,
        )
        .await;
    assert_eq!(got.status, 413, "{}", got.head);
    assert!(
        start.elapsed() < Duration::from_secs(2),
        "a Content-Length over the limit should be refused before the body timeout, took {:?}",
        start.elapsed()
    );
    s.not_stored(ID1);
}

// -------------------------------------------------- Content-Length lies --

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_content_length_larger_than_the_body_times_out_and_stores_nothing() {
    let mut s = server();
    let addr = s.listen().await;
    let body = crash(ID1).to_string();
    // Claims 5000 bytes, sends only the short report, and leaves the socket
    // open so the server waits for the rest.
    let got = s
        .raw(
            &post_raw(addr, "/v1/crash", ADDR_A, &body, Some(5000)),
            WAIT_TIMEOUT,
        )
        .await;
    assert_eq!(got.status, 408, "{}", got.head);
    assert!(
        got.elapsed >= BODY_TIMEOUT,
        "expected the 15s body timeout, took {:?}",
        got.elapsed
    );
    assert!(
        got.elapsed < WAIT_TIMEOUT,
        "the timeout should answer before the client gives up, took {:?}",
        got.elapsed
    );
    s.not_stored(ID1);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_content_length_smaller_than_the_body_does_not_store_the_report() {
    let mut s = server();
    let addr = s.listen().await;
    let body = crash(ID1).to_string();
    let got = s
        .raw(
            &post_raw(addr, "/v1/crash", ADDR_A, &body, Some(20)),
            WAIT_SHORT,
        )
        .await;
    assert!(
        is_client_error(got.status),
        "truncated body should be a client error, got {} {}",
        got.status,
        got.head
    );
    assert_ne!(got.status, 201);
    s.not_stored(ID1);

    let got = s
        .raw(
            &post_raw(addr, "/v1/crash", ADDR_A, &body, Some(0)),
            WAIT_SHORT,
        )
        .await;
    assert!(is_client_error(got.status), "CL=0: {}", got.head);
    s.not_stored(ID1);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn conflicting_content_length_headers_are_refused() {
    let mut s = server();
    let addr = s.listen().await;
    let body = crash(ID1).to_string();
    let req = format!(
        "POST /v1/crash HTTP/1.1\r\n\
         Host: {addr}\r\n\
         Content-Type: application/json\r\n\
         Content-Length: 10\r\n\
         Content-Length: {}\r\n\
         X-Forwarded-For: {ADDR_A}\r\n\
         Connection: close\r\n\
         \r\n\
         {body}",
        body.len()
    );
    let got = s.raw(req.as_bytes(), WAIT_SHORT).await;
    assert_eq!(got.status, 400, "{}", got.head);
    s.not_stored(ID1);
}

// --------------------------------------------------- chunked without end --

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_chunked_body_without_an_end_times_out_and_stores_nothing() {
    let mut s = server();
    let addr = s.listen().await;
    let body = crash(ID1).to_string();
    let req = format!(
        "POST /v1/crash HTTP/1.1\r\n\
         Host: {addr}\r\n\
         Content-Type: application/json\r\n\
         Transfer-Encoding: chunked\r\n\
         X-Forwarded-For: {ADDR_A}\r\n\
         \r\n\
         {:x}\r\n\
         {body}\r\n",
        body.len()
    );
    let got = s.raw(req.as_bytes(), WAIT_TIMEOUT).await;
    assert_eq!(got.status, 408, "{}", got.head);
    assert!(got.elapsed >= BODY_TIMEOUT, "took {:?}", got.elapsed);
    s.not_stored(ID1);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn the_server_still_answers_while_a_chunked_body_never_ends() {
    let mut s = server();
    let addr = s.listen().await;
    let body = crash(ID1).to_string();
    let hung = format!(
        "POST /v1/crash HTTP/1.1\r\n\
         Host: {addr}\r\n\
         Content-Type: application/json\r\n\
         Transfer-Encoding: chunked\r\n\
         X-Forwarded-For: {ADDR_A}\r\n\
         \r\n\
         {:x}\r\n\
         {body}\r\n",
        body.len()
    );
    let hung_task =
        tokio::task::spawn_blocking(move || raw_http(addr, hung.as_bytes(), WAIT_TIMEOUT));
    tokio::time::sleep(Duration::from_millis(200)).await;
    let health = s.raw(&get_raw(addr, "/healthz", ""), WAIT_SHORT).await;
    assert_eq!(health.status, 200, "{}", health.head);
    assert_eq!(health.text(), "ok");
    let other = crash(ID2).to_string();
    let saved = s
        .raw(
            &post_raw(addr, "/v1/crash", ADDR_B, &other, None),
            WAIT_SHORT,
        )
        .await;
    assert_eq!(saved.status, 201, "{}", saved.head);
    let hung = hung_task.await.unwrap();
    assert_eq!(hung.status, 408, "{}", hung.head);
    s.not_stored(ID1);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_finished_chunked_body_is_accepted() {
    let mut s = server();
    let addr = s.listen().await;
    let body = crash(ID1).to_string();
    let req = format!(
        "POST /v1/crash HTTP/1.1\r\n\
         Host: {addr}\r\n\
         Content-Type: application/json\r\n\
         Transfer-Encoding: chunked\r\n\
         X-Forwarded-For: {ADDR_A}\r\n\
         Connection: close\r\n\
         \r\n\
         {:x}\r\n\
         {body}\r\n\
         0\r\n\
         \r\n",
        body.len()
    );
    let got = s.raw(req.as_bytes(), WAIT_SHORT).await;
    assert_eq!(got.status, 201, "{}", got.head);
    assert!(s.state.store.group_of_report(ID1).unwrap().is_some());
}

// ------------------------------------------ signature from another key --

#[tokio::test]
async fn an_admin_key_that_is_not_the_configured_one_is_refused() {
    let s = server();
    s.post("/v1/crash", crash(ID1)).await;

    for (label, header) in [
        ("foreign 32-character key", format!("Bearer {OTHER_KEY}")),
        (
            "the configured key plus one character",
            format!("Bearer {KEY}x"),
        ),
        (
            "the configured key minus one character",
            format!("Bearer {}", &KEY[..KEY.len() - 1]),
        ),
        ("empty bearer", "Bearer ".to_owned()),
        ("a short word", "Bearer nope".to_owned()),
        ("basic with the foreign key as the password", {
            use base64::Engine;
            format!(
                "Basic {}",
                base64::engine::general_purpose::STANDARD.encode(format!("operator:{OTHER_KEY}"))
            )
        }),
        ("basic with the key as the user and an empty password", {
            use base64::Engine;
            format!(
                "Basic {}",
                base64::engine::general_purpose::STANDARD.encode(format!("{KEY}:"))
            )
        }),
    ] {
        let req = Request::get("/admin/v1/signatures")
            .header(header::AUTHORIZATION, header)
            .body(Body::empty())
            .unwrap();
        let (status, _, body, raw) = s.send(req).await;
        assert_eq!(status, StatusCode::UNAUTHORIZED, "{label}: {body}");
        assert!(
            !String::from_utf8_lossy(&raw).contains("org.example.Notes"),
            "{label}: the list of crashes must not be shown"
        );
    }

    let (status, _, raw) = s.admin("GET", "/admin/v1/signatures", KEY).await;
    assert_eq!(status, StatusCode::OK);
    assert!(!raw.is_empty());
}

#[tokio::test]
async fn a_client_supplied_signature_is_ignored() {
    let s = server();
    let mut first = crash(ID1);
    let (status, body) = s.post("/v1/crash", first.clone()).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    let real = body["signature"].as_str().unwrap().to_owned();
    assert_ne!(real, "deadbeefdeadbeef");

    first["id"] = json!(ID2);
    first["signature"] = json!("deadbeefdeadbeef");
    let (status, body) = s.post("/v1/crash", first).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    assert_eq!(
        body["signature"].as_str().unwrap(),
        real,
        "the server must compute the signature, not take one from the body"
    );
    assert_ne!(body["signature"], "deadbeefdeadbeef");

    let (_, groups, _) = s.admin("GET", "/admin/v1/signatures", KEY).await;
    let groups = groups.as_array().unwrap();
    assert_eq!(groups.len(), 1);
    assert_eq!(groups[0]["signature"], real.as_str());
    assert_eq!(groups[0]["count"], 2);
}

// ------------------------------------------------ repeat of the same report --

#[tokio::test]
async fn the_same_report_id_is_stored_once() {
    let s = server();
    let (status, first) = s.post("/v1/crash", crash(ID1)).await;
    assert_eq!(status, StatusCode::CREATED, "{first}");
    let signature = first["signature"].as_str().unwrap().to_owned();
    assert_eq!(first["status"], "new");

    let (status, again) = s.post("/v1/crash", crash(ID1)).await;
    assert_eq!(status, StatusCode::OK, "{again}");
    assert_eq!(again["id"], ID1);
    assert_eq!(again["signature"], signature.as_str());

    let (_, groups, _) = s.admin("GET", "/admin/v1/signatures", KEY).await;
    assert_eq!(groups.as_array().unwrap().len(), 1);
    assert_eq!(groups[0]["count"], 1);
}

#[tokio::test]
async fn the_same_report_id_with_a_different_body_is_not_counted_again() {
    let s = server();
    let (status, first) = s.post("/v1/crash", crash(ID1)).await;
    assert_eq!(status, StatusCode::CREATED, "{first}");
    let original = first["signature"].as_str().unwrap().to_owned();

    let mut other = crash(ID1);
    other["program"]["name"] = json!("org.example.Other");
    other["signal"] = json!("SIGABRT");
    let (status, second) = s.post("/v1/crash", other).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(
        second["signature"],
        original.as_str(),
        "the receipt describes the stored report"
    );

    let (_, groups, _) = s.admin("GET", "/admin/v1/signatures", KEY).await;
    let groups = groups.as_array().unwrap();
    assert_eq!(groups.len(), 1, "a second group must not be created");
    assert_eq!(groups[0]["count"], 1, "the retry must not be counted");
    assert_eq!(groups[0]["signature"], original.as_str());
    assert_eq!(groups[0]["program"], "org.example.Notes");
    let reports = s.state.store.reports(&original, 20).unwrap();
    assert_eq!(reports.len(), 1);
    assert_eq!(reports[0].program, "org.example.Notes");
}

#[tokio::test]
async fn the_same_feedback_id_is_stored_once() {
    let s = server();
    let (status, body) = s.post("/v1/feedback", feedback(ID3)).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    let (status, body) = s.post("/v1/feedback", feedback(ID3)).await;
    assert_eq!(status, StatusCode::OK, "{body}");
    let (_, list, _) = s.admin("GET", "/admin/v1/feedback", KEY).await;
    assert_eq!(list.as_array().unwrap().len(), 1);
}

// ------------------------------------------------ identifier with ../ --

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn an_identifier_with_dot_dot_in_the_path_is_refused() {
    let mut s = server();
    s.post("/v1/crash", crash(ID1)).await;
    let addr = s.listen().await;
    let auth = format!("Authorization: Bearer {KEY}\r\n");
    let paths = [
        "/v1/status/../../etc/passwd",
        "/v1/status/../../../etc/passwd",
        "/v1/status/%2e%2e/%2e%2e/etc/passwd",
        "/v1/status/..%2f..%2fetc%2fpasswd",
        "/v1/status/....//....//etc/passwd",
        "/v1/status/11111111-1111-4111-8111-111111111111/../../etc/passwd",
        "/admin/v1/signatures/../../etc/passwd",
        "/admin/v1/signatures/..%2f..%2fetc%2fpasswd",
        "/admin/v1/feedback/../../../etc/passwd",
        "/admin/v1/feedback/../../v1/signatures",
        "/v1/status/foo/../../../admin",
    ];
    for path in paths {
        let got = s.raw(&get_raw(addr, path, &auth), WAIT_SHORT).await;
        assert!(
            is_client_error(got.status),
            "{path}: expected a client error, got {} {}",
            got.status,
            got.head
        );
        assert!(
            !looks_like_a_file_body(&got.body),
            "{path}: the response looked like a file"
        );
        let text = got.text();
        assert!(
            !text.contains("<!doctype html>") && !text.contains("<h1>Crashes</h1>"),
            "{path}: must not open /admin by walking the path"
        );
    }
}

#[tokio::test]
async fn an_identifier_with_dot_dot_in_the_body_is_refused() {
    let s = server();
    for id in [
        "../etc/passwd",
        "..\\..\\windows\\win.ini",
        "11111111-1111-4111-8111-111111111111/../etc/passwd",
        "....//....//etc/passwd",
    ] {
        let (status, body) = s.post("/v1/crash", crash(id)).await;
        assert_eq!(status, StatusCode::BAD_REQUEST, "{id}: {body}");
        assert_eq!(body["field"], "id", "{id}: {body}");

        let (status, body) = s.post("/v1/feedback", feedback(id)).await;
        assert_eq!(status, StatusCode::BAD_REQUEST, "feedback {id}: {body}");
        assert_eq!(body["field"], "id");

        let (status, body) = s.post("/v1/forget", json!({"ids": [id]})).await;
        assert_eq!(status, StatusCode::BAD_REQUEST, "forget {id}: {body}");
        assert_eq!(body["field"], "ids");
    }

    let (status, body) = s.get("/v1/status/../etc/passwd").await;
    assert!(
        status.is_client_error(),
        "oneshot status path: {status} {body}"
    );
}

// -------------------------------- thousands from one address (the limit) --

#[tokio::test]
async fn thousands_of_crashes_from_one_address_are_stopped() {
    let s = server();
    let mut created = 0u32;
    let mut limited = 0u32;
    let mut other = 0u32;
    for i in 0..2000u32 {
        let (status, body) = s.post("/v1/crash", crash(&uuid(i))).await;
        if status == StatusCode::CREATED {
            created += 1;
        } else if status == StatusCode::TOO_MANY_REQUESTS {
            limited += 1;
            if limited == 1 {
                assert_eq!(body["error"], "rate_limited");
                assert!(body["retry_after_seconds"].as_i64().unwrap() >= 1);
            }
        } else {
            other += 1;
        }
    }
    assert_eq!(created, 30, "per-client crash limit is 30 in one hour");
    assert_eq!(limited, 1970);
    assert_eq!(other, 0);
    let (_, groups, _) = s.admin("GET", "/admin/v1/signatures", KEY).await;
    assert_eq!(groups.as_array().unwrap().len(), 1);
    assert_eq!(groups[0]["count"], 30);
}

#[tokio::test]
async fn a_second_address_is_not_blocked_by_anothers_flood() {
    let s = server();
    for i in 0..31u32 {
        let (status, _) = s.post_at("/v1/crash", ADDR_A, crash(&uuid(i))).await;
        if i < 30 {
            assert_eq!(status, StatusCode::CREATED, "{i}");
        } else {
            assert_eq!(status, StatusCode::TOO_MANY_REQUESTS, "{i}");
        }
    }
    let (status, body) = s.post_at("/v1/crash", ADDR_B, crash(&uuid(1000))).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
}

#[tokio::test]
async fn feedback_from_one_address_stops_at_the_limit() {
    let s = server();
    let mut created = 0u32;
    let mut limited = 0u32;
    for i in 0..40u32 {
        let (status, _) = s.post("/v1/feedback", feedback(&uuid(i))).await;
        if status == StatusCode::CREATED {
            created += 1;
        } else if status == StatusCode::TOO_MANY_REQUESTS {
            limited += 1;
        }
    }
    assert_eq!(created, 10, "per-client feedback limit is 10 in one hour");
    assert_eq!(limited, 30);
    let (_, list, _) = s.admin("GET", "/admin/v1/feedback", KEY).await;
    assert_eq!(list.as_array().unwrap().len(), 10);
}

// ------------------------------------------------ Unicode in headers --

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn unicode_in_a_header_name_is_refused() {
    let mut s = server();
    let addr = s.listen().await;
    let body = crash(ID1).to_string();
    let mut req = format!(
        "POST /v1/crash HTTP/1.1\r\n\
         Host: {addr}\r\n\
         Content-Type: application/json\r\n\
         Content-Length: {}\r\n\
         X-Forwarded-For: {ADDR_C}\r\n",
        body.len()
    )
    .into_bytes();
    req.extend_from_slice("X-Місто: 1\r\n".as_bytes());
    req.extend_from_slice(format!("Connection: close\r\n\r\n{body}").as_bytes());
    let got = s.raw(&req, WAIT_SHORT).await;
    assert_eq!(got.status, 400, "{}", got.head);
    s.not_stored(ID1);
    let (status, body) = s.post_at("/v1/crash", ADDR_C, crash(ID2)).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn unicode_in_header_values_does_not_break_the_server() {
    let mut s = server();
    let addr = s.listen().await;
    let body = crash(ID1).to_string();

    let mut xff = format!(
        "POST /v1/crash HTTP/1.1\r\n\
         Host: {addr}\r\n\
         Content-Type: application/json\r\n\
         Content-Length: {}\r\n\
         X-Forwarded-For: ",
        body.len()
    )
    .into_bytes();
    xff.extend_from_slice("місто-Київ".as_bytes());
    xff.extend_from_slice(format!("\r\nConnection: close\r\n\r\n{body}").as_bytes());
    let got = s.raw(&xff, WAIT_SHORT).await;
    assert_ne!(got.status, 0, "the server closed the socket with no answer");
    assert_ne!(got.status, 500, "{}", got.head);
    assert!(
        got.status == 201 || is_client_error(got.status),
        "unicode X-Forwarded-For: {} {}",
        got.status,
        got.head
    );

    let mut ctype = format!(
        "POST /v1/crash HTTP/1.1\r\n\
         Host: {addr}\r\n\
         Content-Type: application/json; name="
    )
    .into_bytes();
    ctype.extend_from_slice("назва\r\n".as_bytes());
    let body2 = crash(ID2).to_string();
    ctype.extend_from_slice(
        format!(
            "Content-Length: {}\r\nX-Forwarded-For: {ADDR_C}\r\nConnection: close\r\n\r\n{body2}",
            body2.len()
        )
        .as_bytes(),
    );
    let got = s.raw(&ctype, WAIT_SHORT).await;
    assert_ne!(got.status, 500, "unicode Content-Type: {}", got.head);

    let mut auth =
        format!("GET /admin/v1/signatures HTTP/1.1\r\nHost: {addr}\r\nAuthorization: Bearer ")
            .into_bytes();
    auth.extend_from_slice("ключ-не-той".as_bytes());
    auth.extend_from_slice(b"\r\nConnection: close\r\n\r\n");
    let got = s.raw(&auth, WAIT_SHORT).await;
    assert!(
        got.status == 400 || got.status == 401,
        "unicode Authorization should not open /admin, got {} {}",
        got.status,
        got.head
    );
    assert!(
        !got.text().contains("org.example.Notes") && !got.text().contains("<h1>Crashes</h1>"),
        "unicode Authorization must not show the admin list: {}",
        got.text()
    );

    // A header value the HTTP stack will not accept as HeaderValue in a
    // constructed request still must not panic the router.
    let value = HeaderValue::from_bytes("München".as_bytes());
    if let Ok(value) = value {
        let req = Request::post("/v1/crash")
            .header(header::CONTENT_TYPE, "application/json")
            .header("x-forwarded-for", value)
            .body(Body::from(crash(ID3).to_string()))
            .unwrap();
        let (status, _, _, _) = s.send(req).await;
        assert_ne!(status, StatusCode::INTERNAL_SERVER_ERROR);
    }

    let health = s.raw(&get_raw(addr, "/healthz", ""), WAIT_SHORT).await;
    assert_eq!(health.status, 200, "{}", health.head);
    let (status, body) = s.post_at("/v1/crash", ADDR_B, crash(ID4)).await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
}
