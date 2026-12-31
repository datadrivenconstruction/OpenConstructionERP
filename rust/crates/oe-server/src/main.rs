//! Front server. Answers the ported routes and forwards everything else to the Python server.

#[cfg(test)]
mod database_tests;
#[cfg(test)]
mod forward_tests;
mod incoming;
mod probe;
mod proxy;
mod respond;
mod serve;
mod table;
#[cfg(test)]
mod write_tests;

use std::{net::SocketAddr, process::ExitCode, sync::Arc};

use oe_core::{
    Settings,
    config::{Env, Switches},
};
use tracing_subscriber::EnvFilter;

const USAGE: &str = "\
Usage: oe-server [serve]
       oe-server routes [--json]   every ported route and whether it is switched on";

fn main() -> ExitCode {
    oe_core::room::fix_limits();
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let done = match args[..] {
        [] | ["serve"] => serve(),
        ["routes"] => routes(false),
        ["routes", "--json"] => routes(true),
        _ => Err(USAGE.into()),
    };
    match done {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}

fn routes(json: bool) -> Result<(), String> {
    let table = table::Table::new(oe_modules::all(), &Switches::load(&Env::load()?))?;
    println!("{}", if json { table.to_json() } else { table.to_text() });
    Ok(())
}

/// Ctrl-C, or the signal a service manager or container sends.
async fn asked_to_stop() {
    #[cfg(unix)]
    if let Ok(mut terminate) = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
        tokio::select! {
            _ = tokio::signal::ctrl_c() => {}
            _ = terminate.recv() => {}
        }
        return;
    }
    let _ = tokio::signal::ctrl_c().await;
}

#[tokio::main]
async fn serve() -> Result<(), String> {
    let filter = EnvFilter::try_from_env("OE_RUST_LOG").unwrap_or_else(|_| EnvFilter::new("info"));
    tracing_subscriber::fmt().with_env_filter(filter).with_target(false).init();

    let env = Env::load()?;
    let table = table::Table::new(oe_modules::all(), &Switches::load(&env))?;
    let settings = Arc::new(Settings::load(&env)?);
    let host = settings.upstream.rsplit_once(':').map_or(settings.upstream.as_str(), |(host, _)| host);
    let loopback = if host == "localhost" { "127.0.0.1" } else { host.trim_matches(['[', ']']) };
    if loopback.parse().is_ok_and(|ip: std::net::IpAddr| ip.is_loopback() && !settings.trusted.contains(ip)) {
        return Err("TRUSTED_PROXIES must include the loopback address, or Python sees every caller as local".into());
    }
    if settings.upstream == settings.listen {
        return Err("OE_RUST_UPSTREAM and OE_RUST_LISTEN are the same address".into());
    }

    let listener = tokio::net::TcpListener::bind(&settings.listen)
        .await
        .map_err(|error| format!("cannot listen on {}: {error}", settings.listen))?;
    let app = serve::App::new(settings, table);
    tracing::info!(listen = app.settings.listen, upstream = app.settings.upstream, "oe-server is ready");
    if app.pools.is_none() {
        tracing::warn!("no DATABASE_URL: every request goes to Python");
    } else {
        tokio::spawn(probe::run(app.clone()));
        let tidy = app.clone();
        tokio::spawn(async move { tidy.room.keep_tidy().await });
        if app.table.any_write() {
            tokio::spawn(probe::announce(app.clone()));
        }
    }
    let service = serve::router(app).into_make_service_with_connect_info::<SocketAddr>();
    axum::serve(listener, service)
        .with_graceful_shutdown(async {
            asked_to_stop().await;
            tracing::info!("stopping: running requests may finish");
            // An open event stream would otherwise hold the process for as long as it lasts.
            tokio::spawn(async {
                tokio::time::sleep(std::time::Duration::from_secs(5)).await;
                std::process::exit(0);
            });
        })
        .await
        .map_err(|error| error.to_string())
}
