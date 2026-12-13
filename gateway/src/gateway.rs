//! Inference-only subset of the deployed single-port gateway.
use crate::config::EdgeConfig;
use axum::{
    body::Body,
    extract::{ConnectInfo, Request, State},
    http::{header, HeaderMap, HeaderValue, Method, StatusCode},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use futures_util::StreamExt;
use serde_json::{json, Value};
use std::{net::SocketAddr, sync::Arc, time::Duration};
use subtle::ConstantTimeEq;
use tokio::sync::Semaphore;

#[derive(Clone)]
struct App {
    cfg: Arc<EdgeConfig>,
    upstream: String,
    client: reqwest::Client,
    request_queue: Arc<crate::request_queue::RequestQueue>,
    uploads: Arc<Semaphore>,
    megabytes: Arc<Semaphore>,
}

pub fn router(cfg: EdgeConfig, upstream: String) -> Router {
    let state = App {
        cfg: Arc::new(cfg),
        upstream,
        client: reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .no_proxy()
            .connect_timeout(std::time::Duration::from_secs(10))
            .build()
            .expect("reqwest client"),
        uploads: Arc::new(Semaphore::new(3)),
        megabytes: Arc::new(Semaphore::new(128)),
        request_queue: Arc::new(crate::request_queue::RequestQueue::default()),
    };
    Router::new()
        .route("/v1/models", get(proxy))
        .route("/v1/chat/completions", post(proxy))
        .fallback(not_found)
        .layer(middleware::from_fn_with_state(state.clone(), admit))
        .with_state(state)
}

async fn admit(
    State(state): State<App>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    mut req: Request,
    next: Next,
) -> Response {
    if !state.cfg.allowed(peer.ip()) {
        return err(StatusCode::FORBIDDEN, "lan_access_only");
    }
    let auth = req
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|x| x.to_str().ok())
        .unwrap_or("");
    let expected = format!("Bearer {}", state.cfg.api_key);
    if auth.as_bytes().ct_eq(expected.as_bytes()).unwrap_u8() != 1
        || req.headers().get_all(header::AUTHORIZATION).iter().count() != 1
    {
        let mut r = err(StatusCode::UNAUTHORIZED, "api_key_required");
        r.headers_mut()
            .insert(header::WWW_AUTHENTICATE, HeaderValue::from_static("Bearer"));
        return r;
    };
    let id = uuid::Uuid::new_v4();
    req.extensions_mut().insert(id);
    let mut response = next.run(req).await;
    let trace = HeaderValue::from_str(&id.to_string()).unwrap();
    response
        .headers_mut()
        .insert("x-edge-request-id", trace.clone());
    response
        .headers_mut()
        .entry("x-request-id")
        .or_insert(trace);
    response
        .headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response
}

async fn proxy(State(s): State<App>, req: Request) -> Response {
    let trace = req
        .extensions()
        .get::<uuid::Uuid>()
        .copied()
        .unwrap_or_else(uuid::Uuid::new_v4)
        .to_string();
    let method = req.method().clone();
    let path = req.uri().path().to_owned();
    let mut permit = None;
    let _bytes;
    let mut builder = s
        .client
        .request(method.clone(), format!("{}{}", s.upstream, path))
        .bearer_auth(&s.cfg.upstream_key);
    if method == Method::POST {
        let Ok(upload) = s.uploads.clone().try_acquire_owned() else {
            return err(StatusCode::TOO_MANY_REQUESTS, "uploads_busy");
        };
        let body = match tokio::time::timeout(
            Duration::from_secs(30),
            axum::body::to_bytes(req.into_body(), 64 * 1024 * 1024),
        )
        .await
        {
            Ok(Ok(v)) => v,
            Ok(Err(_)) => return err(StatusCode::PAYLOAD_TOO_LARGE, "request_too_large"),
            Err(_) => return err(StatusCode::REQUEST_TIMEOUT, "request_body_timeout"),
        };
        let Ok(budget) = s
            .megabytes
            .clone()
            .try_acquire_many_owned(body.len().div_ceil(1024 * 1024).max(1) as u32)
        else {
            return err(StatusCode::TOO_MANY_REQUESTS, "request_memory_busy");
        };
        _bytes = budget;
        let Ok(mut value) = serde_json::from_slice::<Value>(&body) else {
            return err(StatusCode::BAD_REQUEST, "invalid_json");
        };
        if !value["model"].is_string() || !value["messages"].is_array() {
            return err(StatusCode::BAD_REQUEST, "model_and_messages_required");
        }
        if let Some(o) = value.as_object_mut() {
            o.remove("omp_session_cache");
            o.remove("omp_prefix_cache");
        }
        drop(body);
        drop(upload);
        match s.request_queue.enter().await {
            Ok(turn) => permit = Some(turn),
            Err(error) => {
                let (status, code) = error.response();
                let mut r = err(status, code);
                r.headers_mut()
                    .insert(header::RETRY_AFTER, HeaderValue::from_static("2"));
                return r;
            }
        }
        builder = builder
            .header("x-edge-request-id", trace.as_str())
            .header("x-request-id", trace.as_str())
            .json(&value);
    }
    let deadline = permit
        .as_ref()
        .map(|p| p.deadline)
        .unwrap_or_else(|| tokio::time::Instant::now() + Duration::from_secs(10));
    let upstream =
        match crate::request_queue::send_tracked(builder, deadline, false, None, &mut 0).await {
            Ok((v, _)) => v,
            Err(error) => {
                let (status, code) = error.response();
                return err(status, code);
            }
        };
    let status = upstream.status();
    if status.is_redirection() {
        return err(StatusCode::BAD_GATEWAY, "upstream_redirect_rejected");
    }
    let mut headers = HeaderMap::new();
    for name in [
        header::CONTENT_TYPE,
        header::CACHE_CONTROL,
        header::RETRY_AFTER,
        header::HeaderName::from_static("x-accel-buffering"),
        header::HeaderName::from_static("x-request-id"),
    ] {
        if let Some(v) = upstream.headers().get(&name) {
            headers.insert(name, v.clone());
        }
    }
    let stream = upstream.bytes_stream();
    // Retain the generation permit until EOF or client disconnection.
    let body_stream =
        futures_util::stream::unfold((stream, permit), |(mut stream, permit)| async move {
            match tokio::time::timeout(Duration::from_secs(600), stream.next()).await {
                Ok(Some(chunk)) => Some((chunk.map_err(std::io::Error::other), (stream, permit))),
                Ok(None) => None,
                Err(_) => Some((
                    Err(std::io::Error::new(
                        std::io::ErrorKind::TimedOut,
                        "upstream_idle",
                    )),
                    (stream, permit),
                )),
            }
        });
    let mut out = Response::new(Body::from_stream(body_stream));
    *out.status_mut() = status;
    *out.headers_mut() = headers;
    out
}

async fn not_found() -> Response {
    err(StatusCode::NOT_FOUND, "route_not_found")
}
fn err(status: StatusCode, code: &str) -> Response {
    (
        status,
        Json(json!({"error":{"message":code,"type":"local_api_error"}})),
    )
        .into_response()
}
