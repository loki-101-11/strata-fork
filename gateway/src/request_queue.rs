//! Bound remote inference admission and retry only a confirmed pre-generation rejection.
use axum::http::{Response as HttpResponse, StatusCode};
use bytes::BytesMut;
use futures_util::StreamExt;
use serde_json::Value;
use std::{sync::Arc, time::Duration};
use tokio::{
    sync::{OwnedSemaphorePermit, Semaphore},
    time::{timeout_at, Instant},
};

pub(crate) const MAX_WAITERS: usize = 8;
pub(crate) const WAIT_TIMEOUT: Duration = Duration::from_secs(600);

pub(crate) struct RequestQueue {
    capacity: Arc<Semaphore>,
    turn: Arc<Semaphore>,
    timeout: Duration,
}

#[derive(Debug)]
pub(crate) struct QueuePermit {
    // Keep both permits until the response body ends or the client disconnects.
    _capacity: OwnedSemaphorePermit,
    _turn: OwnedSemaphorePermit,
    pub(crate) deadline: Instant,
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum QueueError {
    Full,
    Timeout,
    Upstream,
    InvalidResponse,
}

impl QueueError {
    pub(crate) fn response(&self) -> (StatusCode, &'static str) {
        match self {
            Self::Full => (StatusCode::TOO_MANY_REQUESTS, "generation_queue_full"),
            Self::Timeout => (StatusCode::SERVICE_UNAVAILABLE, "generation_queue_timeout"),
            Self::Upstream => (StatusCode::SERVICE_UNAVAILABLE, "upstream_unavailable"),
            Self::InvalidResponse => (StatusCode::BAD_GATEWAY, "invalid_upstream_busy_response"),
        }
    }
}

impl Default for RequestQueue {
    fn default() -> Self {
        Self::new(MAX_WAITERS, WAIT_TIMEOUT)
    }
}

impl RequestQueue {
    fn new(waiters: usize, timeout: Duration) -> Self {
        Self {
            capacity: Arc::new(Semaphore::new(waiters + 1)),
            turn: Arc::new(Semaphore::new(1)),
            timeout,
        }
    }

    pub(crate) async fn enter(&self) -> Result<QueuePermit, QueueError> {
        let capacity = self
            .capacity
            .clone()
            .try_acquire_owned()
            .map_err(|_| QueueError::Full)?;
        let deadline = Instant::now() + self.timeout;
        // Tokio's semaphore is FIFO. Dropping an awaiting request removes its
        // waiter and returns capacity, including cancellation and timeout paths.
        let turn = timeout_at(deadline, self.turn.clone().acquire_owned())
            .await
            .map_err(|_| QueueError::Timeout)?
            .map_err(|_| QueueError::Upstream)?;
        Ok(QueuePermit {
            _capacity: capacity,
            _turn: turn,
            deadline,
        })
    }
}

#[cfg(test)]
pub(crate) async fn send(
    builder: reqwest::RequestBuilder,
    deadline: Instant,
    retry_busy: bool,
    response_timeout: Option<Duration>,
) -> Result<(reqwest::Response, u32), QueueError> {
    send_tracked(builder, deadline, retry_busy, response_timeout, &mut 0).await
}

pub(crate) async fn send_tracked(
    builder: reqwest::RequestBuilder,
    deadline: Instant,
    retry_busy: bool,
    response_timeout: Option<Duration>,
    observed: &mut u32,
) -> Result<(reqwest::Response, u32), QueueError> {
    let mut retries = 0;
    let response_deadline = response_timeout.map(|duration| Instant::now() + duration);
    loop {
        // Admission, busy inspection and retry backoff retain the original
        // queue deadline. Any attempt admitted before it may wait for a cold
        // prefill, within the single response budget that never resets.
        if Instant::now() >= deadline {
            return Err(QueueError::Timeout);
        }
        let mut request = builder.try_clone().ok_or(QueueError::Upstream)?;
        let send_deadline = response_deadline.unwrap_or(deadline);
        if let Some(end) = response_deadline {
            let remaining = end
                .checked_duration_since(Instant::now())
                .ok_or(QueueError::Timeout)?;
            // reqwest's request timeout also bounds a delayed nonstream body
            // after headers. No timeout is added to existing default routes.
            request = request.timeout(remaining);
        }
        let response = timeout_at(send_deadline, request.send())
            .await
            .map_err(|_| QueueError::Timeout)?
            .map_err(|error| {
                if response_deadline.is_some() && error.is_timeout() {
                    QueueError::Timeout
                } else {
                    QueueError::Upstream
                }
            })?;
        if !retry_busy || response.status() != StatusCode::CONFLICT {
            return Ok((response, retries));
        }
        if Instant::now() >= deadline {
            return Err(QueueError::Timeout);
        }
        let headers = response.headers().clone();
        // Catalog admission errors are tiny JSON objects. Bound inspection;
        // never retry a transport failure, arbitrary 409, or streamed output.
        let read_deadline = deadline.min(Instant::now() + Duration::from_secs(2));
        let mut chunks = response.bytes_stream();
        let mut raw = BytesMut::new();
        while let Some(chunk) = timeout_at(read_deadline, chunks.next())
            .await
            .map_err(|_| QueueError::InvalidResponse)?
        {
            let chunk = chunk.map_err(|_| QueueError::Upstream)?;
            if raw.len() + chunk.len() > 4096 {
                return Err(QueueError::InvalidResponse);
            }
            raw.extend_from_slice(&chunk);
        }
        let busy = serde_json::from_slice::<Value>(&raw).ok().is_some_and(|v| {
            v.as_object().is_some_and(|obj| obj.len() == 1)
                && matches!(
                    v["error"].as_str(),
                    Some("generation_busy" | "native_generation_busy")
                )
        });
        if !busy {
            let mut response = HttpResponse::new(raw.freeze());
            *response.status_mut() = StatusCode::CONFLICT;
            *response.headers_mut() = headers;
            return Ok((response.into(), retries));
        }
        retries += 1;
        *observed = retries;
        let delay = Duration::from_millis((100_u64 << retries.min(3)).min(1000));
        timeout_at(deadline, tokio::time::sleep(delay))
            .await
            .map_err(|_| QueueError::Timeout)?;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn bounded_fifo_cancel_and_release() {
        let queue = Arc::new(RequestQueue::new(2, Duration::from_secs(3)));
        let active = queue.enter().await.unwrap();
        let q = queue.clone();
        let first = tokio::spawn(async move { q.enter().await });
        tokio::task::yield_now().await;
        let q = queue.clone();
        let second = tokio::spawn(async move { q.enter().await });
        tokio::task::yield_now().await;
        assert!(matches!(queue.enter().await, Err(QueueError::Full)));
        first.abort();
        assert!(first.await.unwrap_err().is_cancelled());
        assert!(!second.is_finished());
        drop(active);
        let second = second.await.unwrap().unwrap();
        assert_eq!(queue.capacity.available_permits(), 2);
        drop(second);
        assert_eq!(queue.capacity.available_permits(), 3);
        let _next = queue.enter().await.unwrap();
    }

    #[tokio::test]
    async fn timed_out_waiter_does_not_leak_capacity_or_turn() {
        let queue = RequestQueue::new(1, Duration::from_millis(20));
        let active = queue.enter().await.unwrap();
        assert!(matches!(queue.enter().await, Err(QueueError::Timeout)));
        assert_eq!(queue.capacity.available_permits(), 1);
        drop(active);
        assert!(queue.enter().await.is_ok());
    }

    #[tokio::test]
    async fn busy_rejection_deadline_is_bounded_without_generation() {
        use axum::{routing::post, Json, Router};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let app = Router::new().route(
            "/chat",
            post(|| async {
                (
                    StatusCode::CONFLICT,
                    Json(serde_json::json!({"error":"generation_busy"})),
                )
            }),
        );
        let task = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let client = reqwest::Client::builder().no_proxy().build().unwrap();
        let result = send(
            client
                .post(format!("http://{address}/chat"))
                .json(&serde_json::json!({})),
            Instant::now() + Duration::from_millis(80),
            true,
            None,
        )
        .await;
        assert_eq!(result.unwrap_err(), QueueError::Timeout);
        task.abort();
        let _ = task.await;
    }

    async fn delayed_server(
        headers_ms: u64,
        body_ms: u64,
    ) -> (String, tokio::task::JoinHandle<()>) {
        use axum::{body::Body, response::IntoResponse, routing::post, Router};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let app = Router::new().route(
            "/chat",
            post(move || async move {
                tokio::time::sleep(Duration::from_millis(headers_ms)).await;
                let body = futures_util::stream::once(async move {
                    tokio::time::sleep(Duration::from_millis(body_ms)).await;
                    Ok::<_, std::io::Error>(bytes::Bytes::from_static(b"{\"answer\":42}"))
                });
                Body::from_stream(body).into_response()
            }),
        );
        let task = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        (format!("http://{address}/chat"), task)
    }

    #[tokio::test]
    async fn route_budget_allows_delayed_headers_beyond_queue_deadline_but_default_does_not() {
        let (url, task) = delayed_server(100, 0).await;
        let client = reqwest::Client::builder().no_proxy().build().unwrap();
        let start = Instant::now();
        let (response, retries) = send(
            client.post(&url),
            start + Duration::from_millis(30),
            false,
            Some(Duration::from_millis(400)),
        )
        .await
        .unwrap();
        assert_eq!(response.text().await.unwrap(), "{\"answer\":42}");
        assert_eq!(retries, 0);
        assert!(start.elapsed() >= Duration::from_millis(90));
        let result = send(
            client.post(&url),
            Instant::now() + Duration::from_millis(30),
            false,
            None,
        )
        .await;
        assert_eq!(result.unwrap_err(), QueueError::Timeout);
        assert_eq!(WAIT_TIMEOUT, Duration::from_secs(600));
        task.abort();
        let _ = task.await;
    }

    #[tokio::test]
    async fn route_budget_covers_delayed_nonstream_body_and_bounds_its_completion() {
        let (url, task) = delayed_server(0, 100).await;
        let client = reqwest::Client::builder().no_proxy().build().unwrap();
        let (response, _) = send(
            client.post(&url),
            Instant::now() + Duration::from_millis(30),
            false,
            Some(Duration::from_millis(400)),
        )
        .await
        .unwrap();
        assert_eq!(response.text().await.unwrap(), "{\"answer\":42}");
        let (response, _) = send(
            client.post(&url),
            Instant::now() + Duration::from_millis(30),
            false,
            Some(Duration::from_millis(50)),
        )
        .await
        .unwrap();
        assert!(response.text().await.is_err());
        task.abort();
        let _ = task.await;
    }

    #[tokio::test]
    async fn extended_response_budget_does_not_extend_busy_retry_deadline() {
        use axum::{routing::post, Json, Router};
        use std::sync::atomic::{AtomicUsize, Ordering};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let calls = Arc::new(AtomicUsize::new(0));
        let observed = calls.clone();
        let app = Router::new().route(
            "/chat",
            post(move || {
                observed.fetch_add(1, Ordering::SeqCst);
                async {
                    (
                        StatusCode::CONFLICT,
                        Json(serde_json::json!({"error":"generation_busy"})),
                    )
                }
            }),
        );
        let task = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let client = reqwest::Client::builder().no_proxy().build().unwrap();
        let start = Instant::now();
        let result = send(
            client.post(format!("http://{address}/chat")),
            start + Duration::from_millis(350),
            true,
            Some(Duration::from_secs(2)),
        )
        .await;
        assert_eq!(result.unwrap_err(), QueueError::Timeout);
        assert!(start.elapsed() < Duration::from_millis(700));
        assert_eq!(calls.load(Ordering::SeqCst), 2);
        task.abort();
        let _ = task.await;
    }

    #[tokio::test]
    async fn extended_response_budget_cannot_dispatch_after_admission_expires() {
        let client = reqwest::Client::builder().no_proxy().build().unwrap();
        // No listener: an expired permit must fail before any network attempt.
        let result = send(
            client.post("http://127.0.0.1:1/chat"),
            Instant::now() - Duration::from_millis(1),
            false,
            Some(Duration::from_secs(2)),
        )
        .await;
        assert_eq!(result.unwrap_err(), QueueError::Timeout);
    }

    #[tokio::test]
    async fn busy_once_then_accepted_prefill_can_finish_after_original_queue_deadline() {
        use axum::{response::IntoResponse, routing::post, Json, Router};
        use std::sync::atomic::{AtomicUsize, Ordering};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let calls = Arc::new(AtomicUsize::new(0));
        let observed = calls.clone();
        let app = Router::new().route(
            "/chat",
            post(move || {
                let attempt = observed.fetch_add(1, Ordering::SeqCst);
                async move {
                    if attempt == 0 {
                        (
                            StatusCode::CONFLICT,
                            Json(serde_json::json!({"error":"generation_busy"})),
                        )
                            .into_response()
                    } else {
                        tokio::time::sleep(Duration::from_millis(200)).await;
                        Json(serde_json::json!({"answer":42})).into_response()
                    }
                }
            }),
        );
        let task = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let client = reqwest::Client::builder().no_proxy().build().unwrap();
        let start = Instant::now();
        let (response, retries) = send(
            client.post(format!("http://{address}/chat")),
            start + Duration::from_millis(300),
            true,
            Some(Duration::from_millis(900)),
        )
        .await
        .unwrap();
        assert_eq!(response.json::<Value>().await.unwrap()["answer"], 42);
        assert_eq!(retries, 1);
        assert_eq!(calls.load(Ordering::SeqCst), 2);
        assert!(start.elapsed() > Duration::from_millis(350));
        // A new response budget is not granted to the retry: 200ms backoff
        // plus 200ms prefill cannot fit in this fixed 300ms total budget.
        calls.store(0, Ordering::SeqCst);
        let result = send(
            client.post(format!("http://{address}/chat")),
            Instant::now() + Duration::from_secs(1),
            true,
            Some(Duration::from_millis(300)),
        )
        .await;
        assert_eq!(result.unwrap_err(), QueueError::Timeout);
        assert_eq!(calls.load(Ordering::SeqCst), 2);
        task.abort();
        let _ = task.await;
    }
}
