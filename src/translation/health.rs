use super::provider::{OcrAuth, Settings};
use anyhow::{anyhow, ensure, Result};
use reqwest::blocking::Client;
use serde_json::Value;
use std::{collections::VecDeque, time::Duration};

pub const HARD_CAP: usize = 64 * 1024;

#[derive(Default)]
pub struct Window(VecDeque<usize>);

pub struct Snapshot {
    pub count: usize,
    pub average: f64,
    pub guard: usize,
}

impl Window {
    pub fn snapshot(&self) -> Snapshot {
        let count = self.0.len();
        let average = self.0.iter().sum::<usize>() as f64 / count.max(1) as f64;
        let guard = if count > 3 {
            HARD_CAP.min((average * 2.0).ceil() as usize)
        } else {
            HARD_CAP
        };
        Snapshot {
            count,
            average,
            guard,
        }
    }
    pub fn record(&mut self, bytes: usize) {
        if self.0.len() == 5 {
            self.0.pop_front();
        }
        self.0.push_back(bytes);
    }
}

pub(super) fn models_url(endpoint: &str) -> Result<reqwest::Url> {
    // Only match the route. Keep the origin, explicit port and deployment query.
    let mut url = reqwest::Url::parse(endpoint.trim())?;
    url.set_fragment(None);
    let path = url.path().trim_end_matches('/');
    let lower = path.to_ascii_lowercase();
    let models = if lower.ends_with("/models") {
        path.to_owned()
    } else {
        let suffix = [
            "/chat/completions",
            "/completions",
            "/responses",
            "/messages",
            "/api/v1/chat",
            "/v1/chat",
            "/api/chat",
            "/chat",
            "/generate",
        ]
        .into_iter()
        .find(|suffix| lower.ends_with(suffix))
        .unwrap_or_default();
        format!("{}/models", &path[..path.len() - suffix.len()])
    };
    url.set_path(&models);
    Ok(url)
}

pub(crate) fn check_ocr(endpoint: &str, model: &str, auth: &OcrAuth) -> Result<()> {
    check(endpoint, model, Probe::Ocr(auth))
}

pub(super) fn check_translation(settings: &Settings) -> Result<()> {
    check(
        &settings.endpoint,
        &settings.model,
        Probe::Translation(settings),
    )
}

enum Probe<'a> {
    Ocr(&'a OcrAuth),
    Translation(&'a Settings),
}

fn check(endpoint: &str, model: &str, probe: Probe<'_>) -> Result<()> {
    let ocr = matches!(probe, Probe::Ocr(_));
    let purpose = if ocr { "bitmap OCR" } else { "translation" };
    ensure!(
        !endpoint.trim().is_empty(),
        "{purpose} requires a configured LLM_ENDPOINT, but no endpoint is set."
    );
    let request_url = models_url(endpoint)?;
    let url = super::provider::display_url(request_url.as_str());
    let prefix = format!("{purpose} endpoint health check failed:");
    crate::log(
        "llm-health",
        &format!("Endpoint health check for {purpose}. modelsUrl={url} model={model}"),
    );
    let client = Client::builder().timeout(Duration::from_secs(15));
    let get = match probe {
        Probe::Ocr(auth) => auth.apply(auth.configure(client).build()?.get(request_url))?,
        Probe::Translation(cfg) => cfg.apply_key(cfg.configure(client).build()?.get(request_url)),
    };
    let response=get.send().map_err(|e|anyhow!("{prefix} {url} is not reachable ({}). The endpoint process may not be listening or the port may be wrong. No subtitle output was written. Start the model server or fix LLM_ENDPOINT, then retry.",e.without_url()))?;
    let status = response.status().as_u16();
    if !response.status().is_success() {
        ensure!(!ocr,"{prefix} {url} returned HTTP {status}. No subtitle output was written. Check that the server exposes an OpenAI-compatible /models endpoint, then retry.");
        return Ok(());
    }
    let bytes = response.bytes().map_err(|e| {
        anyhow!(
            "{prefix} {url} returned HTTP 200 but the body could not be read ({}).",
            e.without_url()
        )
    })?;
    if !ocr {
        return Ok(());
    }
    let data:Value=serde_json::from_slice(&bytes).map_err(|e|anyhow!("{prefix} {url} returned HTTP 200 but the body is not valid JSON ({e}). No subtitle output was written."))?;
    verify_model(&data, &url, model)
}

fn verify_model(data: &Value, url: &str, model: &str) -> Result<()> {
    let prefix = "bitmap OCR endpoint health check failed:";
    let entries=data["data"].as_array().ok_or_else(||anyhow!("{prefix} {url} did not return a model list (no \"data\" array). No subtitle output was written."))?;
    let mut available = Vec::new();
    let selected = entries.iter().find(|entry| {
        let Some(id) = entry["id"].as_str().filter(|s| !s.trim().is_empty()) else {
            return false;
        };
        if available.len() < 20 {
            available.push(id);
        }
        let (want, have) = (model.to_lowercase(), id.to_lowercase());
        want.trim().is_empty()
            || want == have
            || have.ends_with(&format!("/{want}"))
            || want.ends_with(&format!("/{have}"))
    });
    let entry=selected.ok_or_else(||{
        let shown=if available.is_empty(){"(none)".to_owned()}else{available.join(", ")};
        anyhow!("{prefix} model '{model}' is not served by {url}. Available models: {shown}. Set LLM_MODEL to one of the available models, then retry.")
    })?;
    for key in ["state", "status"] {
        if let Some(value) = entry[key].as_str().or_else(|| entry[key]["value"].as_str()) {
            let state = value.trim().to_lowercase();
            if state.is_empty() {
                continue;
            }
            ensure!(matches!(state.as_str(),"loaded"|"ready"|"active"|"running"|"online"),"{prefix} model '{model}' on {url} reports {key}={state} (not loaded). Load the model in the server, then retry.");
            break;
        }
    }
    if let Some(modalities) = entry["input_modalities"]
        .as_array()
        .or_else(|| entry["architecture"]["input_modalities"].as_array())
    {
        ensure!(modalities.iter().filter_map(Value::as_str).any(|m|m.to_lowercase().contains("image")),"{prefix} model '{model}' reports input_modalities without image support. Bitmap OCR requires a vision-capable model. Set LLM_MODEL to a vision model, then retry.");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn ocr_validates_model_state_and_vision_when_reported() {
        for entry in [
            json!({"id":"other"}),
            json!({"id":"model","status":{"value":"offline"}}),
            json!({"id":"model","architecture":{"input_modalities":["text"]}}),
        ] {
            assert!(verify_model(&json!({"data":[entry]}), "url", "model").is_err());
        }
        for entry in [
            json!({"id":"org/MODEL"}),
            json!({"id":"model","state":"READY","input_modalities":["image"]}),
        ] {
            verify_model(&json!({"data":[entry]}), "url", "model").unwrap();
        }
    }
}
