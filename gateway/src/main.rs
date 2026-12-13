//! TLS-only build of strata-edge. Single fixed loopback backend.
mod config;
mod gateway;
mod request_queue;
use anyhow::{Context, Result};
use clap::Parser;
use config::EdgeConfig;
use std::{net::SocketAddr, path::PathBuf};

#[derive(Parser)]
struct Args {
    #[arg(long)]
    config: PathBuf,
    #[arg(long)]
    check: bool,
}

#[tokio::main]
async fn main() -> Result<()> {
    let args = Args::parse();
    let cfg = EdgeConfig::load(&args.config).context("invalid edge configuration")?;
    let tls = cfg.tls.acceptor()?;
    if args.check {
        println!("TLS configuration and key files validated");
        return Ok(());
    }
    unsafe {
        libc::umask(0o077);
    }
    let addr: SocketAddr = format!("{}:{}", cfg.host, cfg.port).parse()?;
    let listener = tokio::net::TcpListener::bind(addr).await?;
    let app = gateway::router(cfg.clone(), "http://127.0.0.1:18150".to_owned());
    serve(listener, cfg, app, tls).await
}

use axum::{extract::ConnectInfo, Extension, Router};
use hyper_util::{
    rt::{TokioIo, TokioTimer},
    service::TowerToHyperService,
};
use std::{sync::Arc, time::Duration};
use tokio::{
    io::{AsyncRead, AsyncWrite},
    net::{TcpListener, TcpStream},
    sync::Semaphore,
    task::JoinSet,
    time::timeout,
};
use tokio_rustls::TlsAcceptor;
use tokio_util::sync::CancellationToken;

async fn http<S: AsyncRead + AsyncWrite + Unpin + Send + 'static>(
    stream: S,
    app: Router,
    peer: SocketAddr,
    stop: CancellationToken,
) {
    let service = TowerToHyperService::new(app.layer(Extension(ConnectInfo(peer))));
    let mut builder = hyper::server::conn::http1::Builder::new();
    builder
        .timer(TokioTimer::new())
        .header_read_timeout(Duration::from_secs(20));
    let connection = builder.serve_connection(TokioIo::new(stream), service);
    tokio::pin!(connection);
    tokio::select! {
        _ = &mut connection=>(),
        _ = stop.cancelled()=>{
            connection.as_mut().graceful_shutdown();
            let _=connection.await;
        }
    }
}

async fn accept(
    socket: TcpStream,
    peer: SocketAddr,
    app: Router,
    tls: TlsAcceptor,
    stop: CancellationToken,
) {
    let _ = socket.set_nodelay(true);
    if let Ok(Ok(stream)) = timeout(Duration::from_secs(8), tls.accept(socket)).await {
        http(stream, app, peer, stop).await;
    }
}

async fn serve(
    listener: TcpListener,
    cfg: EdgeConfig,
    app: Router,
    tls: TlsAcceptor,
) -> Result<()> {
    let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())?;
    let stop = CancellationToken::new();
    let capacity = Arc::new(Semaphore::new(256));
    let mut jobs = JoinSet::new();
    let interrupt = tokio::signal::ctrl_c();
    tokio::pin!(interrupt);
    loop {
        tokio::select! {
            _=term.recv()=>break,
            _=&mut interrupt=>break,
            Some(_)=jobs.join_next(), if !jobs.is_empty()=>{},
            next=listener.accept()=>{
                let Ok((socket,peer))=next else {
                    tokio::time::sleep(Duration::from_millis(100)).await;
                    continue;
                };
                if !cfg.allowed(peer.ip()) {continue;}
                let Ok(slot)=capacity.clone().try_acquire_owned() else {continue;};
                let (app,tls,token)=(app.clone(),tls.clone(),stop.clone());
                jobs.spawn(async move {
                    let _slot=slot;
                    accept(socket,peer,app,tls,token).await;
                });
            }
        }
    }
    drop(listener);
    stop.cancel();
    while jobs.join_next().await.is_some() {}
    Ok(())
}

#[cfg(test)]
mod tests;
