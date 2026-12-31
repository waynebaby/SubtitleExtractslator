//! Media tool resolution, track selection, extraction and muxing.
use crate::{is_mcp, log, translation};
use anyhow::{anyhow, bail, ensure, Result};
use serde::Serialize;
use serde_json::{json, Value};
use std::{
    env, fs,
    path::{Path, PathBuf},
    process::Command,
    sync::RwLock,
};

mod bitmap;
mod ocr;
mod pgs;
mod vobsub;
#[cfg(test)]
use bitmap::{format_time, packet_rows};
use bitmap::{pixel_count, Bitmap, Frame, TICKS};
#[cfg(test)]
mod tests;

static CONFIGURED: RwLock<Option<PathBuf>> = RwLock::new(None);
fn has_tools(dir: &Path) -> bool {
    ["ffmpeg", "ffprobe"].iter().all(|name| {
        dir.join(format!("{name}{}", env::consts::EXE_SUFFIX))
            .is_file()
    })
}

pub fn configure(dir: &str) -> Result<()> {
    ensure!(
        !dir.trim().is_empty(),
        "FFmpeg bin directory cannot be empty."
    );
    let path = std::path::absolute(dir.trim())?;
    ensure!(
        has_tools(&path),
        "FFmpeg bin directory is invalid: {}. The folder must contain both ffmpeg and ffprobe executables.",
        path.display()
    );
    eprintln!(
        "[ffmpeg-bootstrap] FFmpeg runtime path updated to: {}",
        path.display()
    );
    *CONFIGURED.write().unwrap() = Some(path);
    Ok(())
}

fn tool_dir() -> Option<PathBuf> {
    static ANNOUNCED: std::sync::Once = std::sync::Once::new();
    if let Some(dir) = CONFIGURED.read().unwrap().as_ref().filter(|d| has_tools(d)) {
        return Some(dir.clone());
    }
    if let Some(dir) = env::var_os("FFMPEG_BIN_DIR")
        .map(PathBuf::from)
        .filter(|d| !d.as_os_str().is_empty() && has_tools(d))
    {
        ANNOUNCED.call_once(|| {
            eprintln!(
                "[ffmpeg-bootstrap] Using FFmpeg from FFMPEG_BIN_DIR: {}",
                dir.display()
            )
        });
        return Some(dir);
    }
    #[cfg(windows)]
    let candidates = [
        env::var_os("LOCALAPPDATA").map(PathBuf::from),
        env::var_os("USERPROFILE").map(|v| PathBuf::from(v).join("AppData/Local")),
    ]
    .into_iter()
    .flatten()
    .map(|d| d.join("Microsoft/WinGet/Links"));
    #[cfg(target_os = "macos")]
    let candidates = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/opt/local/bin",
        "/usr/bin",
    ]
    .into_iter()
    .map(PathBuf::from);
    #[cfg(all(not(windows), not(target_os = "macos")))]
    let candidates = [
        "/usr/local/bin",
        "/usr/bin",
        "/snap/bin",
        "/home/linuxbrew/.linuxbrew/bin",
    ]
    .into_iter()
    .map(PathBuf::from);
    let dir = candidates.into_iter().find(|dir| has_tools(dir))?;
    ANNOUNCED.call_once(|| {
        eprintln!(
            "[ffmpeg-bootstrap] Using FFmpeg from known system location: {}",
            dir.display()
        )
    });
    Some(dir)
}

// Match the reference CLI's diagnostic quoting. These strings never go to a shell.
fn display_args(args: &[&str]) -> String {
    let quote = |value: &str| format!("\"{}\"", value.replace('"', "\\\""));
    args.iter()
        .enumerate()
        .map(|(i, &value)| {
            if i + 1 == args.len() || (i > 0 && args[i - 1] == "-i") {
                quote(value)
            } else if let Some(title) = value.strip_prefix("title=") {
                format!("title={}", quote(title))
            } else {
                value.to_owned()
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

fn run(tool: &str, args: &[&str]) -> Result<String> {
    let executable = tool_dir()
        .unwrap_or_default()
        .join(format!("{tool}{}", env::consts::EXE_SUFFIX));
    let mut cmd = Command::new(&executable);
    cmd.args(args);
    if let Some(dir) = CONFIGURED.read().unwrap().as_ref() {
        cmd.env("FFMPEG_BIN_DIR", dir);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    log("process", &format!("Execute process: {cmd:?}"));
    let output = cmd.output().map_err(|e| {
        if e.kind() != std::io::ErrorKind::NotFound {
            return anyhow!(e);
        }
        let hint = if cfg!(windows) {
            "Windows: install a current FFmpeg build, e.g. `winget install Gyan.FFmpeg` (or `choco install ffmpeg`)."
        } else if cfg!(target_os = "macos") {
            "macOS: install a current FFmpeg build, e.g. `brew install ffmpeg`."
        } else {
            "Linux: install a current FFmpeg build, e.g. `sudo apt install ffmpeg` (or your distro equivalent)."
        };
        anyhow!(
            "Missing required dependency: {tool}. AGENT ACTION REQUIRED for probe/extract: \
             download FFmpeg and set environment variable FFMPEG_BIN_DIR to a folder containing \
             both ffmpeg and ffprobe executables, then retry. If you prefer system install, \
             ensure `{tool}` is available in PATH. {hint}"
        )
    })?;
    let stderr = String::from_utf8_lossy(&output.stderr);
    ensure!(
        output.status.success(),
        "Process failed ({} {})\n{stderr}",
        executable.display(),
        display_args(args)
    );
    let stdout = String::from_utf8_lossy(&output.stdout);
    Ok(if stdout.trim().is_empty() {
        stderr.into_owned()
    } else {
        stdout.into_owned()
    })
}

pub(crate) fn ensure_file(input: &str) -> Result<()> {
    if Path::new(input).is_file() {
        return Ok(());
    }
    let hint = if cfg!(windows) {
        if input.as_bytes().get(1) == Some(&b':') && !input.to_ascii_lowercase().starts_with("c:") {
            r" If this path is a mapped drive (for example Z:), try using the UNC path (\\server\share\...) or remap the drive in the current user session."
        } else {
            ""
        }
    } else {
        " If this path is on a mounted volume/share, confirm the mount is available in the current session and use the absolute POSIX path."
    };
    bail!("Input file not found: {input}.{hint}")
}

fn is_srt(path: &str) -> bool {
    Path::new(path)
        .extension()
        .is_some_and(|e| e.eq_ignore_ascii_case("srt"))
}

fn infer(path: &str) -> String {
    let stem = Path::new(path)
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy();
    let mut parts = stem.rsplit('.').filter(|s| !s.is_empty());
    let suffix = parts.next().unwrap_or_default();
    if parts.next().is_some() && matches!(suffix.encode_utf16().count(), 2 | 3) {
        suffix.to_lowercase()
    } else {
        "und".into()
    }
}

#[derive(Serialize)]
#[serde(rename_all = "PascalCase")]
struct Track {
    stream_index: i64,
    subtitle_order: usize,
    language: String,
    title: String,
    codec_name: String,
}

fn read_tracks(doc: &Value) -> Vec<Track> {
    doc["streams"]
        .as_array()
        .into_iter()
        .flatten()
        .enumerate()
        .map(|(order, item)| Track {
            stream_index: item["index"].as_i64().unwrap_or(order as i64),
            subtitle_order: order,
            language: item["tags"]["language"].as_str().unwrap_or("und").into(),
            title: item["tags"]["title"].as_str().unwrap_or("").into(),
            codec_name: item["codec_name"].as_str().unwrap_or("unknown").into(),
        })
        .collect()
}

fn tracks(input: &str) -> Result<Vec<Track>> {
    let output = run(
        "ffprobe",
        &[
            "-v",
            "error",
            "-select_streams",
            "s",
            "-show_entries",
            "stream=index,codec_name:stream_tags=language,title",
            "-of",
            "json",
            input,
        ],
    )?;
    Ok(read_tracks(&serde_json::from_str(&output)?))
}

fn select<'a>(tracks: &'a [Track], prefer: &str) -> Result<&'a Track> {
    tracks
        .iter()
        .min_by_key(|t| {
            if t.language.eq_ignore_ascii_case(prefer) {
                0
            } else if matches!(t.language.to_ascii_lowercase().as_str(), "en" | "eng") {
                1
            } else {
                2
            }
        })
        .ok_or_else(|| anyhow!("No subtitle track found in source media."))
}

pub fn probe(input: &str, lang: &str) -> Result<Value> {
    log(
        "probe",
        &format!("Start probe. input={input} target={lang}"),
    );
    ensure_file(input)?;
    let tracks = if is_srt(input) {
        vec![Track {
            stream_index: 0,
            subtitle_order: 0,
            language: infer(input),
            title: "subtitle-file".into(),
            codec_name: "srt".into(),
        }]
    } else {
        tracks(input)?
    };
    let found = tracks.iter().any(|t| t.language.eq_ignore_ascii_case(lang));
    Ok(json!({"Input":input,"TargetLanguage":lang,"HasTargetLanguage":found,"Tracks":tracks}))
}

pub fn timing(input: &str, subtitle: &str) -> Result<Value> {
    ensure_file(input)?;
    ensure_file(subtitle)?;
    ensure!(
        !is_srt(input),
        "subtitle-timing-check requires media input as --input, not subtitle file."
    );
    ensure!(
        is_srt(subtitle),
        "subtitle-timing-check currently supports SRT subtitle input only."
    );
    let duration = run(
        "ffprobe",
        &[
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            input,
        ],
    )?;
    let value = duration
        .trim()
        .parse::<f64>()
        .ok()
        .filter(|s| s.is_finite() && *s >= 0.)
        .ok_or_else(|| {
            anyhow!(
                "ffprobe did not return a valid media duration. output={}",
                duration.trim()
            )
        })?;
    let cues = translation::read(Path::new(subtitle))?;
    let ends: Vec<_> = cues.iter().map(|cue| cue.end).collect();
    Ok(timing_report(input, subtitle, value, &ends))
}

fn timing_report(input: &str, subtitle: &str, seconds: f64, ends: &[i64]) -> Value {
    let last = ends.iter().max().copied().unwrap_or_default() as f64 / 1000.;
    let diff = (seconds - last).abs();
    let ok = !ends.is_empty() && diff < 600.;
    let verdict = if ends.is_empty() {
        "subtitle_has_no_cues"
    } else if ok {
        "duration_close_enough"
    } else {
        "duration_too_far"
    };
    let round = |t: f64| (t * 1000.).round() / 1000.;
    json!({"Input":input,"Subtitle":subtitle,"SubtitleCueCount":ends.len(),"VideoDurationSeconds":round(seconds),
        "SubtitleLastCueSeconds":round(last),"AbsoluteDifferenceSeconds":round(diff),"ThresholdSeconds":600,
        "IsWithinThreshold":ok,"Verdict":verdict})
}

pub fn extract(input: &str, output: &str, prefer: &str) -> Result<Value> {
    extract_with_retry(input, output, prefer, None)
}

pub fn extract_with_retry(
    input: &str,
    output: &str,
    prefer: &str,
    retry: Option<i32>,
) -> Result<Value> {
    log(
        "extract",
        &format!("Start extract. input={input} output={output} preferred={prefer}"),
    );
    ensure_file(input)?;
    let (language, strategy, artifacts) = if is_srt(input) {
        if Path::new(output).exists() {
            ensure!(
                fs::canonicalize(input)? != fs::canonicalize(output)?,
                "The file '{output}' already exists."
            );
            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt;
                let a = fs::metadata(input)?;
                let b = fs::metadata(output)?;
                ensure!(
                    (a.dev(), a.ino()) != (b.dev(), b.ino()),
                    "The file '{output}' already exists."
                );
            }
        }
        fs::copy(input, output)?;
        (infer(input), "copied-input-srt", None)
    } else {
        let list = tracks(input)?;
        let track = select(&list, prefer)?;
        match track.codec_name.to_ascii_lowercase().as_str() {
            "dvd_subtitle" | "hdmv_pgs_subtitle" => {
                let (strategy, path) = bitmap::extract(input, output, prefer, track, retry)?;
                (
                    track.language.clone(),
                    strategy,
                    (!is_mcp()).then_some(path),
                )
            }
            _ => {
                run(
                    "ffmpeg",
                    &[
                        "-nostdin",
                        "-y",
                        "-i",
                        input,
                        "-map",
                        &format!("0:s:{}", track.subtitle_order),
                        "-f",
                        "srt",
                        output,
                    ],
                )?;
                (track.language.clone(), "ffmpeg-extract", None)
            }
        }
    };
    let manifest = artifacts.as_ref().map(|p| p.join("manifest.json"));
    Ok(json!({
        "Input": input, "OutputPath": output, "SelectedLanguage": language,
        "Strategy": strategy, "ArtifactDirectory": artifacts, "ArtifactManifestPath": manifest
    }))
}

pub fn mux(input: &str, subtitle: &str, output: &str, lang: &str) -> Result<Value> {
    ensure!(
        !is_srt(input),
        "Mux requires a media input file. Received subtitle file as input."
    );
    ensure!(
        Path::new(subtitle).is_file(),
        "Subtitle file for mux not found: {subtitle}"
    );
    let mut lang = lang.trim().to_lowercase();
    if lang.is_empty()
        || !lang
            .chars()
            .all(|c| c.is_alphanumeric() || matches!(c, '-' | '_'))
    {
        lang = "und".into()
    }
    let codec = match Path::new(output)
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_ascii_lowercase()
        .as_str()
    {
        "mp4" | "m4v" | "mov" => "mov_text",
        _ => "srt",
    };
    let metadata = format!("-metadata:s:s:{}", tracks(input)?.len());
    run(
        "ffmpeg",
        &[
            "-nostdin",
            "-y",
            "-i",
            input,
            "-i",
            subtitle,
            "-map",
            "0",
            "-map",
            "1:0",
            "-c",
            "copy",
            "-c:s",
            codec,
            &metadata,
            &format!("language={lang}"),
            &metadata,
            &format!("title=AI {lang} subtitle"),
            output,
        ],
    )?;
    Ok(json!(output))
}
