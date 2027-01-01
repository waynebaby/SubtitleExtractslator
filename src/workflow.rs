// The original orchestrator has two distinct entry points. Only translate is
// exposed to CLI/MCP. Keep the compound route available without a new command.
use crate::{is_mcp, media, opensub, temp_root, translation};
use anyhow::Result;
use serde_json::{json, Value};
use std::{fs, path::Path};

fn result(branch: &str, out: &str, groups: Value, muxed: Value) -> Value {
    json!({"Status":"completed","Branch":branch,"OutputPath":out,"Groups":groups,"MuxedOutputPath":muxed})
}

pub fn translate(
    input: &str,
    lang: &str,
    output: &str,
    cues: Option<i32>,
    body: Option<i32>,
    retry: Option<i32>,
) -> Result<Value> {
    let groups = translation::translate(input, output, lang, cues, body, retry)?;
    Ok(result(
        "translate-only",
        output,
        if is_mcp() { json!([]) } else { groups },
        Value::Null,
    ))
}

fn language(s: &str) -> String {
    let s = s.trim().to_lowercase();
    if s.is_empty()
        || !s
            .chars()
            .all(|c| c.is_alphanumeric() || matches!(c, '-' | '_'))
    {
        "und".into()
    } else {
        s
    }
}
fn preferred(tracks: &Value, target: &str) -> String {
    let t = language(target);
    let all: Vec<_> = tracks
        .as_array()
        .into_iter()
        .flatten()
        .map(|v| language(v["Language"].as_str().unwrap_or("")))
        .collect();
    let mut choices: Vec<_> = all.iter().filter(|s| **s != t).collect();
    if choices.is_empty() {
        choices.extend(&all);
    }
    choices
        .iter()
        .copied()
        .find(|s| {
            matches!(s.as_str(), "en" | "eng") || s.starts_with("en-") || s.starts_with("en_")
        })
        .or_else(|| choices.into_iter().find(|s| *s != "und"))
        .cloned()
        .unwrap_or_else(|| "en".into())
}

#[allow(dead_code)]
pub fn run(
    input: &str,
    lang: &str,
    output: &str,
    cues: Option<i32>,
    body: Option<i32>,
    retry: Option<i32>,
    mux: Option<&str>,
) -> Result<Value> {
    let probe = media::probe(input, lang)?;
    if probe["HasTargetLanguage"] == true {
        return Ok(result(
            "target-track-exists",
            output,
            json!([]),
            Value::Null,
        ));
    }
    let dir = temp_root().join("subtitles");
    fs::create_dir_all(&dir)?;
    let stem = Path::new(output)
        .file_stem()
        .and_then(|s| s.to_str())
        .filter(|s| !s.trim().is_empty())
        .unwrap_or("subtitle");
    let temporary = |label: &str| -> Result<String> {
        let (_, p) = tempfile::Builder::new()
            .prefix(&format!("{stem}.{label}."))
            .suffix(".srt")
            .tempfile_in(&dir)?
            .keep()?;
        Ok(p.to_string_lossy().into_owned())
    };
    let mut source = temporary(&language(lang))?;
    let adopted = opensub::adopt(input, lang, &source)?;
    if !adopted {
        fs::remove_file(&source)?;
        let extract = media::extract_with_retry(
            input,
            &temporary("source")?,
            &preferred(&probe["Tracks"], lang),
            retry,
        )?;
        source = temporary(&language(
            extract["SelectedLanguage"].as_str().unwrap_or(""),
        ))?;
        fs::rename(extract["OutputPath"].as_str().unwrap_or(""), &source)?;
    }
    let groups = translation::translate_unchecked(&source, output, lang, cues, body, retry)?;
    let muxed = match mux.filter(|s| !s.trim().is_empty()) {
        Some(path) => media::mux(input, output, path, lang)?,
        None => Value::Null,
    };
    Ok(result(
        if adopted {
            "opensubtitles-adopted"
        } else {
            "local-extraction"
        },
        output,
        groups,
        muxed,
    ))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn preferred_non_target() {
        let tracks = json!([{"Language":"zh"},{"Language":"ja"},{"Language":"EN-US"}]);
        assert_eq!(preferred(&tracks, "zh"), "en-us");
        assert_eq!(preferred(&tracks, "en-us"), "zh");
        assert_eq!(preferred(&json!([{"Language":"../bad"}]), "zh"), "en");
    }
    #[test]
    fn target_track_exits_before_service_access() {
        let value = run(
            "samples/demo.en.srt",
            "en",
            "unused",
            None,
            None,
            None,
            None,
        )
        .unwrap();
        assert_eq!(value["Branch"], "target-track-exists");
    }
}
