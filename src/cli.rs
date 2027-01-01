mod batch_paths;

use crate::{media, opensub, workflow};
use anyhow::{anyhow, bail, ensure, Result};
use serde_json::{json, Value};
use std::{collections::HashMap, fs, path::Path};

const HELP: &str = include_str!("help.txt");
type Args = HashMap<String, String>;

pub fn parse(tokens: impl Iterator<Item = String>) -> Args {
    let mut tokens = tokens.peekable();
    let mut out = Args::new();
    let mut positional = vec![];
    while let Some(token) = tokens.next() {
        let Some(key) = token.strip_prefix("--") else {
            positional.push(token);
            continue;
        };
        let key = key.to_ascii_lowercase();
        let multi = matches!(
            key.as_str(),
            "input"
                | "input-list"
                | "output"
                | "out"
                | "subtitle"
                | "mux-output"
                | "output-dir"
                | "opensubtitles-user-agent"
        );
        let mut parts = vec![];
        while let Some(s) = tokens.next_if(|s| !s.starts_with("--")) {
            parts.push(s);
            if !multi {
                break;
            }
        }
        out.insert(
            key,
            if parts.is_empty() {
                "true".into()
            } else {
                parts.join(" ")
            },
        );
    }
    if out.contains_key("guide") {
        out.insert("command".into(), "guide".into());
    }
    for (key, s) in ["command", "command-2", "command-3"]
        .into_iter()
        .zip(positional)
    {
        out.insert(key.into(), s);
    }
    out
}

fn opt<'a>(a: &'a Args, k: &str) -> Option<&'a str> {
    a.get(k)
        .map(String::as_str)
        .filter(|x| !x.trim().is_empty())
}
fn req<'a>(a: &'a Args, k: &str) -> Result<&'a str> {
    opt(a, k).ok_or_else(|| anyhow!("Missing required argument --{k}"))
}
fn num(a: &Args, k: &str) -> Result<Option<i32>> {
    opt(a, k)
        .map(|s| {
            s.trim()
                .parse()
                .map_err(|_| anyhow!("Invalid integer for --{k}: {s}"))
        })
        .transpose()
}
fn positive(a: &Args, k: &str) -> Result<Option<i32>> {
    let n = num(a, k)?;
    ensure!(n.is_none_or(|n| n > 0), "--{k} must be greater than 0.");
    Ok(n)
}

// Called only in the single-threaded CLI before starting any providers.
// The environment disappears with this one command. MCP never applies it.
fn overrides(s: &str) -> Result<()> {
    let mut values = HashMap::new();
    for part in s.split(';').map(str::trim).filter(|s| !s.is_empty()) {
        let (k, v) = part
            .split_once('=')
            .filter(|(k, v)| !k.is_empty() && !v.is_empty())
            .ok_or_else(|| {
                anyhow!("Invalid env override segment: {part}. Use KEY=VALUE;KEY2=VALUE2 format.")
            })?;
        let k = k.trim();
        let entry = values.entry(k.to_ascii_lowercase()).or_insert((k, v));
        entry.1 = v.trim();
    }
    for (k, v) in values.into_values() {
        std::env::set_var(k, v);
    }
    Ok(())
}
pub fn run(a: &Args) -> Result<String> {
    let Some(cmd) = a.get("command") else {
        if !a.contains_key("help") {
            if a.contains_key("version") {
                return Ok(crate::VERSION.into());
            }
            if a.contains_key("capabilities") {
                return Ok(crate::capabilities().to_string());
            }
        }
        return Ok(HELP.trim_end().into());
    };
    if let Some(s) = opt(a, "env") {
        overrides(s)?;
    }
    let input = || req(a, "input");
    let lang = || req(a, "lang");
    let credentials = || {
        ensure!(opt(a,"opensubtitles-api-key").is_none(),"--opensubtitles-api-key is no longer supported. Run subtitle auth login to store api-key and retry.");
        Ok::<_, anyhow::Error>((
            opt(a, "opensubtitles-endpoint"),
            opt(a, "opensubtitles-user-agent"),
        ))
    };
    let value = match cmd.to_ascii_lowercase().as_str() {
        "guide" => return Ok(include_str!("guide.txt").trim_end().into()),
        "probe" => media::probe(input()?, lang()?)?,
        "subtitle-timing-check" => media::timing(input()?, req(a, "subtitle")?)?,
        "extract" => media::extract(
            input()?,
            req(a, "out")?,
            a.get("prefer").map_or("en", String::as_str),
        )?,
        "subtitle" => {
            ensure!(
                opt(a, "command-2").is_some_and(|s| s.eq_ignore_ascii_case("auth")),
                "Unsupported subtitle command. Use: subtitle auth <login|aquire|status|clear>."
            );
            let action = opt(a, "command-3").unwrap_or_default().to_ascii_lowercase();
            if !matches!(action.as_str(), "login" | "status" | "aquire" | "clear") {
                bail!("Unsupported subtitle auth action. Use: subtitle auth <login|aquire|status|clear>.")
            }
            opensub::auth(&action, a)?
        }
        "opensubtitles-search" => {
            let (i, l, p, n) = (
                input()?,
                lang()?,
                req(a, "search-query-primary")?,
                req(a, "search-query-normalized")?,
            );
            let (ep, ua) = credentials()?;
            opensub::search(i, l, p, n, ep, ua)?
        }
        "opensubtitles-download" => {
            let rank = positive(a, "candidate-rank")?.unwrap_or(1);
            let (i, l, o) = (input()?, lang()?, req(a, "output")?);
            let (ep, ua) = credentials()?;
            opensub::download(i, l, o, Some(rank), opt(a, "file-id"), ep, ua)?
        }
        "translate" => {
            let retry = positive(a, "llm-retry-count")?;
            workflow::translate(
                input()?,
                req(a, "lang")?,
                req(a, "output")?,
                num(a, "cues-per-group")?,
                num(a, "body-size")?,
                retry,
            )?
        }
        "translate-batch" => batch(a)?,
        _ => return Ok(HELP.trim_end().into()),
    };
    Ok(serde_json::to_string_pretty(&value)?)
}
fn batch(a: &Args) -> Result<Value> {
    let list = req(a, "input-list")?;
    let lang = req(a, "lang")?;
    let dir = req(a, "output-dir")?;
    let suffix = opt(a, "output-suffix")
        .map(str::to_owned)
        .unwrap_or_else(|| format!(".{lang}.srt"));
    let retry = positive(a, "llm-retry-count")?;
    ensure!(
        Path::new(list).is_file(),
        "Input list file not found: {list}"
    );
    let source = crate::translation::decode_text(&fs::read(list)?);
    let inputs: Vec<_> = source
        .trim_start_matches('\u{feff}')
        .split(['\r', '\n'])
        .map(str::trim)
        .filter(|s| !s.is_empty() && !s.starts_with('#'))
        .collect();
    ensure!(
        !inputs.is_empty(),
        "Input list file contains no valid paths."
    );
    fs::create_dir_all(dir)?;
    let mut reserved = batch_paths::Reserved::default();
    reserved.protect(Path::new(list));
    for input in &inputs {
        reserved.protect(Path::new(input));
    }
    let mut items = vec![];
    let mut success = 0;
    for input in inputs {
        let stem = Path::new(input)
            .file_name()
            .and_then(|f| f.to_str())
            .map(|s| s.rsplit_once('.').map_or(s, |(s, _)| s))
            .filter(|s| !s.trim().is_empty())
            .unwrap_or("subtitle");
        let (output, claim) = (1..)
            .find_map(|n| {
                let tag = if n == 1 {
                    String::new()
                } else {
                    format!(".{n}")
                };
                let p = Path::new(dir)
                    .join(format!("{stem}{tag}{suffix}"))
                    .to_string_lossy()
                    .into_owned();
                match reserved.claim(Path::new(&p)) {
                    Ok(false) => None,
                    result => Some((p, result)),
                }
            })
            .unwrap();
        let result = (|| {
            claim?;
            workflow::translate(
                input,
                lang,
                &output,
                num(a, "cues-per-group")?,
                num(a, "body-size")?,
                retry,
            )
        })();
        let (status, branch, error) = match result {
            Ok(v) => {
                success += 1;
                (v["Status"].clone(), v["Branch"].clone(), Value::Null)
            }
            Err(e) => (Value::Null, Value::Null, json!(e.to_string())),
        };
        items.push(json!({"Input":input,"OutputPath":output,"Success":error.is_null(),"Status":status,"Branch":branch,"Error":error}));
    }
    Ok(
        json!({"InputListPath":list,"TargetLanguage":lang,"OutputDir":dir,"OutputSuffix":suffix,"Total":items.len(),"Succeeded":success,"Failed":items.len()-success,"Items":items}),
    )
}
