//! Bitmap OCR. PGS operates on individual images, DVD on numbered batches.
use super::Frame;
use crate::{is_mcp, log, sample, translation};
use anyhow::{anyhow, bail, ensure, Result};
use base64::{engine::general_purpose::STANDARD, Engine};
use regex::Regex;
use reqwest::blocking::Client;
use serde_json::{json, Value};
use std::{
    env, fs,
    path::{Path, PathBuf},
    sync::LazyLock,
    thread,
    time::Duration,
};

pub(super) struct Settings {
    endpoint: String,
    model: String,
    client: Client,
    auth: translation::OcrAuth,
    attempts: usize,
    workers: usize,
}

fn env_value(key: &str) -> Option<String> {
    env::var(key)
        .ok()
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
}
fn setting(suffix: &str) -> Option<String> {
    env_value(&format!("SUBTITLEEXTRACTSLATOR_BITMAP_OCR_{suffix}"))
        .or_else(|| env_value(&format!("SUBTITLEEXTRACTSLATOR_PGS_OCR_{suffix}")))
}
fn positive(raw: Option<String>, default: usize, max: usize) -> usize {
    raw.and_then(|s| s.parse::<i32>().ok())
        .filter(|v| *v > 0)
        .map_or(default, |n| (n as usize).min(max))
}

fn pgs_ocr_limit(raw: Option<String>) -> usize {
    const MAX_CUES: usize = 60_000;
    positive(raw, MAX_CUES, MAX_CUES)
}

impl Settings {
    pub fn new(retry: Option<i32>) -> Result<Self> {
        let primary = env_value("LLM_ENDPOINT");
        let auth = if is_mcp() {
            translation::OcrAuth::Anonymous
        } else {
            translation::OcrAuth::for_endpoint(primary.as_deref())?
        };
        let endpoint = primary
            .or_else(|| setting("ENDPOINT"))
            .unwrap_or_else(|| "http://localhost:1234/v1/chat/completions".into());
        let model = env_value("LLM_MODEL")
            .or_else(|| setting("MODEL"))
            .unwrap_or_else(|| "qwen3.5-9b-uncensored-hauhaucs-aggressive".into());
        let timeout = positive(setting("TIMEOUT_SECONDS"), 120, 600).max(5);
        let workers = env_value("SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM")
            .and_then(|s| s.parse::<i32>().ok())
            .unwrap_or(4)
            .clamp(1, 32) as usize;
        if !is_mcp() {
            translation::endpoint_health(&endpoint, &model, &auth)?;
        }
        Ok(Self {
            endpoint,
            model,
            workers,
            client: auth
                .configure(Client::builder())
                .timeout(Duration::from_secs(timeout as u64))
                .build()?,
            auth,
            attempts: retry
                .filter(|n| *n > 0)
                .map(|n| n.min(20) as usize)
                .unwrap_or_else(|| positive(env_value("LLM_RETRY_COUNT"), 3, 20)),
        })
    }

    pub fn pgs(&self, frames: &[Frame]) -> Result<Vec<String>> {
        let cap = pgs_ocr_limit(env_value("SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES"));
        if frames.len() > cap {
            log(
                "extract",
                &format!(
                    "PGS cue count capped for OCR. total={} cap={cap}",
                    frames.len()
                ),
            );
        }
        let selected = &frames[..cap.min(frames.len())];
        if is_mcp() {
            ordered(selected, self.workers, |frame| {
                self.sampling(&frame.path, false)
            })
        } else {
            ordered(selected, self.workers, |frame| self.single(&frame.path))
        }
    }

    pub fn dvd(&self, paths: &[PathBuf]) -> Result<Vec<String>> {
        if is_mcp() {
            return paths.iter().map(|p| self.sampling(p, true)).collect();
        }
        let size = positive(setting("BATCH_SIZE"), 8, 20);
        let batches = paths.chunks(size).collect::<Vec<_>>();
        Ok(ordered(&batches, self.workers, |batch| self.batch(batch))?
            .into_iter()
            .flatten()
            .collect())
    }

    fn sampling(&self, path: &Path, dvd: bool) -> Result<String> {
        let data = STANDARD.encode(fs::read(path)?);
        let content = if dvd {
            json!([{"type":"text","text":"Read and output only the subtitle text that is actually visible in the attached image. Never invent, complete, translate, or guess text that is not visible. If no subtitle text is visible, output exactly (empty)."},
            {"type":"image","data":data,"mimeType":"image/png"}])
        } else {
            json!({"type":"text","text":format!("Extract subtitle text from this image data URI. Return text only.\ndata:image/png;base64,{data}")})
        };
        let params = json!({"maxTokens":512,"temperature":0,"messages":[{"role":"user","content":content}],"modelPreferences":{"hints":[{"name":self.model}]}});
        if !dvd {
            return sample(params);
        }
        for attempt in 1..=self.attempts {
            match sample(params.clone()) {
                Ok(s) if has_text(&s) && !s.trim().eq_ignore_ascii_case("(empty)") => return Ok(s),
                _ => log(
                    "extract",
                    &format!("Bitmap OCR sampling attempt failed. attempt={attempt}"),
                ),
            }
        }
        bail!(
            "Bitmap OCR sampling failed after {} attempt(s) for {}. No SRT was written.",
            self.attempts,
            path.display()
        )
    }

    fn send(&self, content: Vec<Value>, reasoning: Option<&str>) -> Result<String> {
        let mut payload = json!({"model":self.model,"temperature":0.0,"messages":[{"role":"user","content":content}]});
        if let Some(mode) = reasoning {
            payload["reasoning"] = json!(mode)
        }
        let request = self.client.post(&self.endpoint).json(&payload);
        let response = self
            .auth
            .apply(request)?
            .send()
            .map_err(|e| e.without_url())?;
        let status = response.status();
        let bytes = response.bytes().map_err(|e| e.without_url())?;
        if !status.is_success() {
            let body = String::from_utf8_lossy(&bytes);
            let lower = body.to_ascii_lowercase();
            if [
                "image_url",
                "multimodal",
                "vision",
                "unsupported",
                "unrecognized key",
            ]
            .iter()
            .any(|s| lower.contains(s))
            {
                bail!("Bitmap OCR requires a multimodal-capable model/endpoint. Set LLM_ENDPOINT to an OpenAI-compatible chat-completions endpoint with image support, and set LLM_MODEL to a vision-capable model.");
            }
            bail!(
                "Bitmap OCR HTTP error. status={} body={}",
                status.as_u16(),
                body.chars().take(600).collect::<String>()
            )
        }
        let doc: Value = serde_json::from_slice(&bytes)?;
        Ok(response_text(&doc["choices"][0]["message"]["content"]))
    }

    fn single(&self, path: &Path) -> Result<String> {
        let content = vec![
            json!({"type":"text","text":"Extract subtitle text from this image. Return text only."}),
            image_block(path)?,
        ];
        for mode in [Some("off"), Some("low"), None] {
            match self.send(content.clone(), mode) {
                Ok(text) => return Ok(text),
                Err(e) => log(
                    "extract",
                    &format!("Bitmap OCR reasoning fallback. mode={mode:?} failed: {e}"),
                ),
            }
        }
        bail!("Bitmap OCR failed after reasoning fallback attempts.")
    }

    fn batch(&self, paths: &[PathBuf]) -> Result<Vec<String>> {
        let n = paths.len();
        let prompt = format!(
            "These are {n} bitmap subtitle frames extracted from a DVD subtitle track, \
             numbered 1 to {n} in the order provided.\n\
             For EACH image, read and output only the subtitle text that is actually visible in that image. \
             Never invent, complete, translate, or guess text that is not visible.\n\
             Output format, exactly one numbered block per image, in order:\n[1]\n<text visible in image 1>\n[2]\n<text visible in image 2>\n"
        );
        let mut hint = String::new();
        let mut last = String::from("count validation failure");
        let images = paths
            .iter()
            .map(|p| image_block(p))
            .collect::<Result<Vec<_>>>()?;
        for attempt in 1..=self.attempts {
            let mut content = vec![json!({"type":"text","text":format!("{prompt}{hint}")})];
            content.extend_from_slice(&images);
            match self.send(content, None) {
                Ok(text) => match numbered(&text, n) {
                    Ok(blocks) => return Ok(blocks),
                    Err(reason) => {
                        last = reason.to_string();
                        hint = format!(
                            "\nYour previous response was invalid: {last}. You must return exactly \
                             {n} numbered blocks, one per image, in order [1]..[{n}]."
                        );
                    }
                },
                Err(error) => last = error.to_string(),
            }
            log(
                "extract",
                &format!("Bitmap OCR batch attempt failed. attempt={attempt}"),
            );
        }
        bail!("Bitmap OCR batch failed after {} attempt(s) and never produced a validated {n}-block response. No SRT was written. Last error: {last}",self.attempts)
    }
}

fn image_block(path: &Path) -> Result<Value> {
    let uri = format!("data:image/png;base64,{}", STANDARD.encode(fs::read(path)?));
    Ok(json!({"type":"image_url","image_url":{"url":uri}}))
}

fn response_text(content: &Value) -> String {
    if let Some(text) = content.as_str() {
        return text.into();
    }
    content
        .as_array()
        .into_iter()
        .flatten()
        .filter(|block| {
            block["type"]
                .as_str()
                .is_some_and(|kind| kind.eq_ignore_ascii_case("text"))
        })
        .filter_map(|block| block["text"].as_str())
        .collect::<Vec<_>>()
        .join("\n")
}

pub(super) fn numbered(text: &str, n: usize) -> Result<Vec<String>> {
    static MARKERS: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"(?m)^[ \t]*\[(\d+)\][ \t]*").unwrap());
    let markers = MARKERS.captures_iter(text).collect::<Vec<_>>();
    ensure!(
        !markers.is_empty(),
        "no numbered blocks like [1] were found in the response"
    );
    let mut blocks = vec![None; n];
    for (i, m) in markers.iter().enumerate() {
        if let Ok(index) = m[1].parse::<usize>() {
            if (1..=n).contains(&index) {
                let end = markers
                    .get(i + 1)
                    .map_or(text.len(), |next| next.get(0).unwrap().start());
                let segment = &text[m.get(0).unwrap().end()..end];
                blocks[index - 1].get_or_insert_with(|| segment.trim().to_string());
            }
        }
    }
    let missing: Vec<_> = blocks
        .iter()
        .enumerate()
        .filter(|(_, b)| b.is_none())
        .map(|(i, _)| (i + 1).to_string())
        .collect();
    ensure!(
        missing.is_empty(),
        "blocks for image numbers [{}] are missing",
        missing.join(", ")
    );
    let blocks: Vec<_> = blocks.into_iter().flatten().collect();
    if let Some(i) = blocks.iter().position(|s| !has_text(s)) {
        bail!("empty text for image number {}", i + 1);
    }
    Ok(blocks)
}

// Do not strip joiners from visible text (e.g. connected scripts and emoji).
fn has_text(text: &str) -> bool {
    text.chars().any(|c| {
        !c.is_whitespace() && !matches!(c, '\u{200b}' | '\u{200c}' | '\u{200d}' | '\u{feff}')
    })
}

pub(super) fn lines(text: &str) -> Vec<String> {
    static SPACES: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[ \t]{2,}").unwrap());
    text.split(['\r', '\n'])
        .map(str::trim)
        .filter(|s| has_text(s))
        .take(3)
        .map(|s| SPACES.replace_all(s, " ").into_owned())
        .collect()
}

// Limit simultaneous HTTP calls while retaining the original timeline order.
fn ordered<T: Sync, U: Send>(
    items: &[T],
    limit: usize,
    op: impl Fn(&T) -> Result<U> + Sync,
) -> Result<Vec<U>> {
    let mut result = Vec::with_capacity(items.len());
    for chunk in items.chunks(limit) {
        thread::scope(|scope| -> Result<()> {
            let workers = chunk
                .iter()
                .map(|item| scope.spawn(|| op(item)))
                .collect::<Vec<_>>();
            for worker in workers {
                result.push(worker.join().map_err(|_| anyhow!("OCR worker failed"))??);
            }
            Ok(())
        })?;
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::pgs_ocr_limit;

    #[test]
    fn pgs_limit_defaults_to_sixty_thousand_for_missing_or_invalid_values() {
        assert_eq!(pgs_ocr_limit(None), 60_000);
        for value in ["", "0", "-1", "invalid", "2147483648"] {
            assert_eq!(pgs_ocr_limit(Some(value.into())), 60_000);
        }
    }

    #[test]
    fn pgs_limit_honors_positive_overrides_through_the_ceiling() {
        for limit in [1, 160, 2000, 2001, 5000, 59_999, 60_000] {
            assert_eq!(pgs_ocr_limit(Some(limit.to_string())), limit);
        }
    }

    #[test]
    fn pgs_limit_clamps_larger_values() {
        for value in ["60001", "100000", "2147483647"] {
            assert_eq!(pgs_ocr_limit(Some(value.into())), 60_000);
        }
    }
}
