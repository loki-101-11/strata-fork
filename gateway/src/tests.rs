use super::*;
use axum::{
    body::{to_bytes, Body},
    http::{header, HeaderMap, Request, StatusCode},
    routing::{get, post},
    Json,
};
use serde_json::{json, Value};
use std::{fs, os::unix::fs::PermissionsExt};
use tower::ServiceExt;

fn setup() -> (tempfile::TempDir, PathBuf) {
    let temp = tempfile::tempdir().unwrap();
    let base = temp.path().join("edge");
    fs::create_dir(&base).unwrap();
    for file in [base.join("client.key"), temp.path().join("api.key")] {
        fs::write(&file, uuid::Uuid::new_v4().simple().to_string()).unwrap();
        fs::set_permissions(file, fs::Permissions::from_mode(0o600)).unwrap();
    }
    let path = base.join("config.json");
    fs::write(&path, include_str!("../config.example.json")).unwrap();
    (temp, path)
}

#[test]
fn validate_network_key_and_fixed_upstream() {
    let (_dir, path) = setup();
    let cfg = EdgeConfig::load(&path).unwrap();
    assert!(cfg.allowed("127.0.0.1".parse().unwrap()));
    assert!(!cfg.allowed("127.0.0.2".parse().unwrap()));
    let input: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    let mut lan = input.clone();
    lan["host"] = json!("10.0.0.1");
    lan["allowed_networks"] = json!(["10.0.0.0/30"]);
    fs::write(&path, lan.to_string()).unwrap();
    let cfg = EdgeConfig::load(&path).unwrap();
    assert!(cfg.allowed("10.0.0.2".parse().unwrap()));
    assert!(!cfg.allowed("10.0.0.4".parse().unwrap()));
    for (field, v) in [
        ("host", json!("0.0.0.0")),
        ("allowed_networks", json!(["0.0.0.0/0"])),
        ("upstream", json!("http://example.invalid")),
        ("api_key_file", json!("../api.key")),
        ("port", json!(18150)),
    ] {
        let mut changed = input.clone();
        changed[field] = v;
        fs::write(&path, changed.to_string()).unwrap();
        assert!(EdgeConfig::load(&path).is_err());
    }
    fs::write(&path, input.to_string()).unwrap();
    fs::set_permissions(
        path.with_file_name("client.key"),
        fs::Permissions::from_mode(0o644),
    )
    .unwrap();
    assert!(EdgeConfig::load(&path).is_err());
}

#[tokio::test]
async fn authenticate_both_hops_and_forward_sse() {
    let (_dir, path) = setup();
    let cfg = EdgeConfig::load(&path).unwrap();
    let client = format!("Bearer {}", cfg.api_key);
    let upstream = format!("Bearer {}", cfg.upstream_key);
    let backend = upstream.clone();
    let mock = Router::new()
        .route(
            "/v1/models",
            get(move |headers: HeaderMap| async move {
                assert!(headers[header::AUTHORIZATION] == backend);
                assert!(!headers.contains_key(header::COOKIE));
                Json(json!({"data":[{"id":"model"}]}))
            }),
        )
        .route(
            "/v1/chat/completions",
            post(
                move |headers: HeaderMap, Json(msg): Json<Value>| async move {
                    assert!(headers[header::AUTHORIZATION] == upstream);
                    assert_eq!(msg, json!({"model":"model","messages":[],"stream":true}));
                    (
                        [(header::CONTENT_TYPE, "text/event-stream")],
                        "data: [DONE]\n\n",
                    )
                },
            ),
        );
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}", listener.local_addr().unwrap());
    let server = tokio::spawn(async move { axum::serve(listener, mock).await.unwrap() });
    let app = gateway::router(cfg, url);
    let peer = ConnectInfo("127.0.0.1:50000".parse::<SocketAddr>().unwrap());
    let build = || {
        Request::builder()
            .uri("/v1/models")
            .extension(peer)
            .header(header::COOKIE, "ignore")
    };
    for req in [
        build(),
        build().header(header::AUTHORIZATION, "invalid"),
        build()
            .header(header::AUTHORIZATION, &client)
            .header(header::AUTHORIZATION, &client),
    ] {
        let r = app
            .clone()
            .oneshot(req.body(Body::empty()).unwrap())
            .await
            .unwrap();
        assert_eq!(r.status(), StatusCode::UNAUTHORIZED);
    }
    let r = app
        .clone()
        .oneshot(
            build()
                .header(header::AUTHORIZATION, &client)
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(r.status(), StatusCode::OK);
    assert_eq!(r.headers()[header::CACHE_CONTROL], "no-store");
    let r = app
        .oneshot(
            Request::post("/v1/chat/completions")
                .extension(peer)
                .header(header::AUTHORIZATION, &client)
                .body(Body::from(
                    json!({"model":"model","messages":[],"stream":true,"omp_prefix_cache":true})
                        .to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(r.status(), StatusCode::OK);
    assert_eq!(r.headers()[header::CONTENT_TYPE], "text/event-stream");
    assert_eq!(
        &to_bytes(r.into_body(), 1024).await.unwrap()[..],
        b"data: [DONE]\n\n"
    );
    server.abort();
}
