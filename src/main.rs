mod cli;
mod mcp;
mod media;
mod opensub;
mod translation;
mod workflow;

use mcp::sample;
use serde_json::{json, Value};
use std::{
    env, fs,
    io::Write,
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        OnceLock,
    },
    time::Instant,
};
use time::{format_description::well_known::Rfc3339, OffsetDateTime};

const NAME: &str = "SubtitleExtractslator.Cli";
const VERSION: &str = match option_env!("SUBTITLE_PACKAGE_VERSION") {
    Some(v) => v,
    None => env!("CARGO_PKG_VERSION"),
};
static MCP: AtomicBool = AtomicBool::new(false);
static LOG: AtomicBool = AtomicBool::new(true);
static START: OnceLock<Instant> = OnceLock::new();
fn is_mcp() -> bool {
    MCP.load(Ordering::Relaxed)
}
fn log(area: &str, message: &str) {
    static N: AtomicU64 = AtomicU64::new(1);
    if LOG.load(Ordering::Relaxed) {
        let n = N.fetch_add(1, Ordering::Relaxed);
        let ms = START.get_or_init(Instant::now).elapsed().as_millis();
        eprintln!(
            "[{:02}:{:02}:{:02}.{:03} #{n:04}] [INFO] [{area}] {message}",
            ms / 3600000 % 24,
            ms / 60000 % 60,
            ms / 1000 % 60,
            ms % 1000
        );
    }
}
fn temp_root() -> PathBuf {
    let p = env::var("SUBTITLEEXTRACTSLATOR_TEMPDIR")
        .ok()
        .filter(|x| !x.trim().is_empty())
        .map(|x| PathBuf::from(x.trim()))
        .unwrap_or_else(|| env::temp_dir().join("SubtitleExtractslator"));
    let _ = fs::create_dir_all(&p);
    p
}
fn timestamp() -> String {
    OffsetDateTime::now_utc().format(&Rfc3339).unwrap()
}
fn snapshot(prefix: &str, command: &str, error: &str) -> Option<PathBuf> {
    let dir = temp_root().join("snapshots");
    fs::create_dir_all(&dir).ok()?;
    let mut file = tempfile::Builder::new()
        .prefix(&format!(
            "{prefix}.{}.",
            OffsetDateTime::now_utc().unix_timestamp_nanos()
        ))
        .suffix(".log")
        .tempfile_in(dir)
        .ok()?;
    // Do not persist argv: login and --env can contain credentials.
    writeln!(file,"timestamp: {}\nprefix: {prefix}\n\n===== command =====\n{command}\n\n===== exception =====\n{error}",timestamp()).ok()?;
    Some(file.keep().ok()?.1)
}
fn bool_arg(s: &str) -> Option<bool> {
    s.trim().to_ascii_lowercase().parse().ok()
}
fn capabilities() -> Value {
    json!({"name":NAME,"version":VERSION,"modes":["cli","mcp"],"commands":["guide","probe","subtitle-timing-check","opensubtitles-search","opensubtitles-download","subtitle","extract","translate","translate-batch"],"mcpTools":["probe","subtitle_timing_check","opensubtitles_search","opensubtitles_download","extract","ffmpeg_set_bin_dir","translate"]})
}
fn main() -> std::process::ExitCode {
    let args = cli::parse(env::args().skip(1));
    let mcp = args
        .get("mode")
        .is_some_and(|s| s.eq_ignore_ascii_case("mcp"));
    MCP.store(mcp, Ordering::Relaxed);
    let quiet = !mcp && args.get("quiet").and_then(|x| bool_arg(x)) == Some(true);
    let key = if mcp {
        "SUBTITLEEXTRACTSLATOR_MCP_LOG"
    } else {
        "SUBTITLEEXTRACTSLATOR_CLI_LOG"
    };
    LOG.store(
        env::var(key)
            .ok()
            .and_then(|x| bool_arg(&x))
            .unwrap_or(!quiet),
        Ordering::Relaxed,
    );
    if mcp {
        return mcp::serve();
    }
    match cli::run(&args) {
        Ok(text) => {
            println!("{text}");
            std::process::ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("{e}");
            let name = args.get("command").map_or("", String::as_str);
            if let Some(p) = snapshot("cli-unhandled-error", name, &e.to_string()) {
                eprintln!("Detailed error log: {}", p.display());
            }
            std::process::ExitCode::FAILURE
        }
    }
}
