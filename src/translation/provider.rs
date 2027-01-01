use super::{
    azure::Azure,
    health::{Snapshot, Window, HARD_CAP},
    positive, Unit,
};
use crate::log;
use anyhow::{anyhow, bail, ensure, Result};
use reqwest::blocking::{Client, ClientBuilder, RequestBuilder};
use serde_json::{json, Value};
use std::{env, io::Read, sync::Mutex, thread, time::Duration};

const SYSTEM: &str = "You are a subtitle translator. Use the provided context sections to reason first, then output only the line-by-line translation for the target lines. Never add commentary in final output. Keep every index and return exactly one translated line for each input index.";
const RETRY: &str = "IMPORTANT RETRY NOTE: The previous attempt may have failed due to overly long reasoning. Keep your reasoning concise and do not let your thoughts sprawl.\n";

fn setting(k: &str) -> String {
    env::var(k).unwrap_or_default().trim().to_lowercase()
}

fn key() -> Option<String> {
    ["LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"]
        .iter()
        .find_map(|k| env::var(k).ok())
        .filter(|k| !k.trim().is_empty())
}

fn is_azure_openai(endpoint: &str) -> bool {
    reqwest::Url::parse(endpoint.trim()).is_ok_and(|url| {
        url.host_str().is_some_and(|host| {
            let host = host.trim_end_matches('.');
            host == "openai.azure.com" || host.ends_with(".openai.azure.com")
        })
    })
}

pub(super) fn display_url(endpoint: &str) -> String {
    let Ok(mut url) = reqwest::Url::parse(endpoint) else {
        return String::new();
    };
    url.set_query(None);
    url.set_fragment(None);
    let _ = url.set_password(None);
    let _ = url.set_username("");
    url.to_string()
}

// Bitmap OCR uses OpenAI-compatible requests only. A secondary OCR URL must
// never inherit credentials from translation or an unrelated Anthropic setup.
pub(crate) enum OcrAuth {
    Anonymous,
    Bearer(String),
    AzureKey(String),
    AzureIdentity(Box<Azure>),
}

impl OcrAuth {
    pub(crate) fn for_endpoint(primary: Option<&str>) -> Result<Self> {
        let Some(endpoint) = primary else {
            return Ok(Self::Anonymous);
        };
        let auth = setting("LLM_AUTH_TYPE");
        match auth.as_str() {
            "none" => return Ok(Self::Anonymous),
            "azure-rbac" => return Ok(Self::AzureIdentity(Box::new(Azure::new()?))),
            "" | "key" => {}
            _ => bail!("Unsupported LLM_AUTH_TYPE. Supported values: none, key, azure-rbac."),
        }
        let key = env::var("LLM_API_KEY")
            .or_else(|_| env::var("OPENAI_API_KEY"))
            .ok()
            .filter(|key| !key.trim().is_empty());
        let Some(key) = key else {
            ensure!(
                auth != "key",
                "LLM_AUTH_TYPE=key for bitmap OCR requires LLM_API_KEY or OPENAI_API_KEY."
            );
            return Ok(Self::Anonymous);
        };
        Ok(if is_azure_openai(endpoint) {
            Self::AzureKey(key)
        } else {
            Self::Bearer(key)
        })
    }

    pub(crate) fn configure(&self, client: ClientBuilder) -> ClientBuilder {
        match self {
            Self::Anonymous => client,
            _ => client.redirect(reqwest::redirect::Policy::none()),
        }
    }

    pub(crate) fn apply(&self, request: RequestBuilder) -> Result<RequestBuilder> {
        Ok(match self {
            Self::Anonymous => request,
            Self::Bearer(key) => request.bearer_auth(key),
            Self::AzureKey(key) => request.header("api-key", key),
            Self::AzureIdentity(identity) => request.bearer_auth(identity.token()?.secret()),
        })
    }
}

#[derive(Default)]
pub(super) struct Settings {
    pub endpoint: String,
    pub model: String,
    api: String,
    auth: String,
    key: Option<String>,
    system: String,
    max_tokens: i32,
    reasoning: String,
    attempts: i32,
}

impl Settings {
    pub fn load(retry: Option<i32>) -> Result<Self> {
        let endpoint =
            env::var("LLM_ENDPOINT").unwrap_or_else(|_| "http://localhost:1234/api/v1/chat".into());
        let api = env::var("LLM_API_TYPE")
            .unwrap_or_else(|_| "openai".into())
            .trim()
            .to_lowercase();
        ensure!(
            matches!(api.as_str(), "openai" | "claude"),
            "Unsupported LLM_API_TYPE. Supported values: openai, claude."
        );
        let key = key();
        let auth = env::var("LLM_AUTH_TYPE")
            .unwrap_or_else(|_| {
                if is_azure_openai(&endpoint) {
                    "azure-rbac"
                } else if key.is_some() {
                    "key"
                } else {
                    "none"
                }
                .into()
            })
            .trim()
            .to_lowercase();
        ensure!(
            matches!(auth.as_str(), "none" | "key" | "azure-rbac"),
            "Unsupported LLM_AUTH_TYPE. Supported values: none, key, azure-rbac."
        );
        ensure!(
            auth != "key" || key.is_some(),
            "LLM_AUTH_TYPE=key requires LLM_API_KEY (or OPENAI_API_KEY/ANTHROPIC_API_KEY)."
        );
        let reasoning = setting("LLM_REASONING");
        ensure!(
            matches!(
                reasoning.as_str(),
                "" | "off" | "low" | "medium" | "high" | "on"
            ),
            "Unsupported LLM_REASONING. Supported values: off, low, medium, high, on."
        );
        Ok(Self {
            endpoint,
            api,
            auth,
            key,
            reasoning,
            ..Self::sampling(retry)
        })
    }

    fn sampling(retry: Option<i32>) -> Self {
        Self {
            model: env::var("LLM_MODEL")
                .unwrap_or_else(|_| "qwen3.5-9b-uncensored-hauhaucs-aggressive".into()),
            system: env::var("LLM_SYSTEM_PROMPT").unwrap_or_else(|_| SYSTEM.into()),
            max_tokens: positive("LLM_MAX_TOKENS", 2048),
            attempts: retry
                .filter(|v| *v > 0)
                .unwrap_or_else(|| positive("LLM_RETRY_COUNT", 3))
                .min(20),
            ..Self::default()
        }
    }

    pub(super) fn configure(&self, client: ClientBuilder) -> ClientBuilder {
        // Custom provider headers must stay on the selected endpoint.
        if self.auth == "key" && (self.api == "claude" || is_azure_openai(&self.endpoint)) {
            client.redirect(reqwest::redirect::Policy::none())
        } else {
            client
        }
    }

    pub(super) fn apply_key(&self, request: RequestBuilder) -> RequestBuilder {
        // Reachability probes never acquire an Azure identity token.
        if self.auth != "key" {
            return request;
        }
        let key = self.key.as_ref().expect("settings validated API key");
        if self.api == "claude" {
            request.header("x-api-key", key).header(
                "anthropic-version",
                env::var("LLM_ANTHROPIC_VERSION").unwrap_or_else(|_| "2023-06-01".into()),
            )
        } else if is_azure_openai(&self.endpoint) {
            request.header("api-key", key)
        } else {
            request.bearer_auth(key)
        }
    }

    fn payload(&self, input: &str) -> Value {
        if self.api == "claude" {
            return json!({"model":self.model,"system":self.system,"max_tokens":self.max_tokens,
                "messages":[{"role":"user","content":input}]});
        }
        let local_chat = reqwest::Url::parse(self.endpoint.trim()).is_ok_and(|url| {
            url.path()
                .trim_end_matches('/')
                .to_ascii_lowercase()
                .ends_with("/api/v1/chat")
        });
        let mut payload = if local_chat {
            json!({"model":self.model,"system_prompt":self.system,"input":input})
        } else {
            json!({"model":self.model,"messages":[{"role":"system","content":self.system},
                {"role":"user","content":input}],"temperature":0.2})
        };
        if !matches!(self.reasoning.as_str(), "" | "off") {
            payload["reasoning"] = json!(self.reasoning);
        }
        payload
    }

    fn sampling_request(&self, input: &str) -> Value {
        let mut params = json!({"systemPrompt":self.system,"maxTokens":self.max_tokens,"temperature":0.2,
            "messages":[{"role":"user","content":{"type":"text","text":input}}]});
        if !self.model.trim().is_empty() {
            params["modelPreferences"] = json!({"hints":[{"name":self.model}]});
        }
        params
    }
}

struct Http {
    client: Client,
    azure: Option<Azure>,
}

impl Http {
    fn authorize(&self, request: RequestBuilder, cfg: &Settings) -> Result<RequestBuilder> {
        if let Some(azure) = &self.azure {
            return Ok(request.bearer_auth(azure.token()?.secret()));
        }
        Ok(cfg.apply_key(request))
    }

    fn execute(
        &self,
        cfg: &Settings,
        input: &str,
        limit: usize,
        data: &mut Response,
    ) -> Result<()> {
        let request = self
            .client
            .post(&cfg.endpoint)
            .header("Accept", "application/json")
            .json(&cfg.payload(input));
        let response = self
            .authorize(request, cfg)?
            .send()
            .map_err(|e| e.without_url())?;
        let status = response.status();
        data.status = status.to_string();
        let mut bytes = Vec::new();
        response.take(limit as u64 + 1).read_to_end(&mut bytes)?;
        data.bytes = bytes.len();
        if data.bytes > limit {
            data.oversized = true;
            bail!("LLM streaming response exceeded health guard threshold ({} bytes > {limit} bytes). Aborting and retrying.",data.bytes);
        }
        data.raw = String::from_utf8_lossy(&bytes).into_owned();
        if !status.is_success() {
            data.error_prefix = Some("llm-http-error");
            bail!("LLM translation request failed ({status}).");
        }
        let value: Value = serde_json::from_str(&data.raw)?;
        data.text = output(&value, cfg.api == "claude");
        let mut segments = Vec::new();
        collect_reasoning(&value, &mut segments);
        data.reasoning = segments.join("\n");
        data.tokens = token_count(&value, cfg.api == "claude", &data.text);
        Ok(())
    }
}

#[derive(Default)]
struct Response {
    text: String,
    raw: String,
    status: String,
    bytes: usize,
    tokens: u64,
    reasoning: String,
    oversized: bool,
    error_prefix: Option<&'static str>,
}

fn reasoning(v: &Value) -> bool {
    v["type"].as_str().is_some_and(|t| {
        matches!(
            t.to_ascii_lowercase().as_str(),
            "reasoning" | "thinking" | "thought"
        )
    })
}

fn content(value: &Value, skip: bool) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Array(items) => items
            .iter()
            .map(|v| content(v, skip))
            .filter(|t| !t.trim().is_empty())
            .collect::<Vec<_>>()
            .join("\n"),
        Value::Object(_) if !skip || !reasoning(value) => {
            ["output_text", "text", "content", "message", "response"]
                .iter()
                .map(|key| content(&value[key], skip))
                .find(|t| !t.trim().is_empty())
                .unwrap_or_default()
        }
        _ => String::new(),
    }
}

fn collect_reasoning(value: &Value, segments: &mut Vec<String>) {
    match value {
        Value::Array(items) => items.iter().for_each(|v| collect_reasoning(v, segments)),
        Value::Object(map) => {
            if reasoning(value) {
                let text = content(value, false);
                if !text.trim().is_empty() {
                    segments.push(text.trim().into());
                }
            }
            map.values().for_each(|v| collect_reasoning(v, segments));
        }
        _ => {}
    }
}

fn token_count(value: &Value, claude: bool, text: &str) -> u64 {
    let mut keys = ["completion_tokens", "output_tokens", "total_tokens"];
    if claude {
        keys.swap(0, 1);
    }
    keys.iter()
        .find_map(|key| value["usage"][key].as_u64())
        .unwrap_or_else(|| {
            if text.trim().is_empty() {
                0
            } else {
                (text.encode_utf16().count() as u64 / 4).max(1)
            }
        })
}

fn output(value: &Value, claude: bool) -> String {
    let text = if claude {
        value["content"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|v| v["type"] == "text")
            .filter_map(|v| v["text"].as_str())
            .collect::<Vec<_>>()
            .join("\n")
    } else {
        ["output_text", "output", "content", "message"]
            .into_iter()
            .find_map(|key| {
                // Explicit output/content strings are authoritative. A blank
                // string triggers a retry instead of using an unrelated field.
                let field = &value[key];
                if matches!(key, "output" | "content") && field.is_string() {
                    return field.as_str().map(str::to_owned);
                }
                let text = content(field, true);
                (!text.trim().is_empty()).then_some(text)
            })
            .or_else(|| {
                value["choices"].as_array()?.iter().find_map(|choice| {
                    let text = content(&choice["message"]["content"], true);
                    if text.trim().is_empty() {
                        choice["text"].as_str().map(str::to_owned)
                    } else {
                        Some(text)
                    }
                })
            })
            .unwrap_or_else(|| content(value, true))
    };
    if let Some(index) = text.to_ascii_lowercase().rfind("</think>") {
        text[index + 8..]
            .trim_start_matches([' ', '\t', '\r', '\n'])
            .to_owned()
    } else {
        text
    }
}

pub(super) fn indexed(text: &str, expected: usize) -> Result<Vec<String>> {
    let mut results = vec![None; expected];
    for raw in text.lines() {
        let line = raw
            .trim()
            .replace('［', "[")
            .replace('］', "]")
            .replace(['\u{a0}', '\u{3000}'], " ")
            .replace(['\u{200b}', '\u{200c}', '\u{200d}', '\u{feff}'], "");
        let Some((index, value)) = line.strip_prefix('[').and_then(|s| s.split_once(']')) else {
            continue;
        };
        if index.bytes().all(|d| d.is_ascii_digit()) {
            if let Some(slot) = index
                .parse::<usize>()
                .ok()
                .and_then(|i| i.checked_sub(1))
                .and_then(|i| results.get_mut(i))
            {
                *slot = Some(value.trim_start_matches([' ', '\t']).to_owned());
            }
        }
    }
    results
        .into_iter()
        .collect::<Option<Vec<_>>>()
        .ok_or_else(|| anyhow!("LLM returned invalid line count. Expected {expected}, received 0."))
}

fn task_scope(route: &str) -> String {
    format!("{route}-{}", azure_core::Uuid::new_v4().simple())
}

fn health_bucket(scope: &str, model: &str, lang: &str) -> String {
    fn label<'s>(value: &'s str, fallback: &'static str) -> &'s str {
        match value.trim() {
            "" => fallback,
            text => text,
        }
    }
    format!(
        "{}|{}|{}",
        label(scope, "task-unknown"),
        label(model, "model-unknown"),
        label(lang, "lang-unknown")
    )
}

pub(super) struct Provider<'a> {
    config: Settings,
    http: Option<Http>,
    window: Mutex<Window>,
    bucket: String,
    lang: &'a str,
}

impl<'a> Provider<'a> {
    pub fn new(lang: &'a str, retry: Option<i32>, route: &str) -> Result<Self> {
        let (config, http) = if crate::is_mcp() {
            (Settings::sampling(retry), None)
        } else {
            let config = Settings::load(retry)?;
            let http = Http {
                client: config
                    .configure(Client::builder())
                    .timeout(Duration::from_secs(3600))
                    .build()?,
                azure: (config.auth == "azure-rbac").then(Azure::new).transpose()?,
            };
            (config, Some(http))
        };
        let bucket = health_bucket(&task_scope(route), &config.model, lang);
        log("llm", &format!("Response health bucket={bucket}"));
        Ok(Self {
            config,
            bucket,
            http,
            window: Mutex::default(),
            lang,
        })
    }

    pub fn translate(&self, unit: &Unit<'_>, guide: &str, hint: &str) -> Result<Vec<String>> {
        let max = self.config.attempts;
        let qualified = unit.qualified();
        let mut previous_oversized = false;
        let mut last = None;
        for attempt in 1..=max {
            let health = self.window.lock().unwrap().snapshot();
            let rules = include_str!("rules.txt");
            let lang = self.lang;
            let retry = if previous_oversized { RETRY } else { "" };
            let input = super::native_newlines(format!(
                "Translate the following MAIN GROUP subtitle cues to {lang}.\n\
                 {rules}{retry}Return ONLY numbered lines in the exact format: [index]\ttranslated text (translated text only, no source text).\n\
                 Context sections:\n{guide}\n"
            ));
            let mut data = Response::default();
            log("llm", &format!(
                "Request attempt {attempt}/{max}. healthSamples={} healthAvgBytes={:.1} streamGuardBytes={}",
                health.count, health.average, health.guard
            ));
            let result = self.execute(&input, unit, health.guard, qualified, &mut data);
            if self.http.is_some() {
                let record = Record {
                    provider: self,
                    unit,
                    input: &input,
                    hint,
                    attempt,
                    health,
                    qualified,
                    data: &data,
                };
                for &prefix in history_files(data.error_prefix, result.is_err()) {
                    let error = if prefix == "llm-io-error" {
                        result.as_ref().err()
                    } else {
                        None
                    };
                    record.write(prefix, error)?;
                }
            }
            match result {
                Ok(lines) => return Ok(lines),
                Err(error) => {
                    previous_oversized = data.oversized;
                    log("llm", &format!("Attempt {attempt}/{max} failed: {error}"));
                    last = Some(error);
                    if attempt < max {
                        thread::sleep(Duration::from_millis(400 * attempt as u64));
                    }
                }
            }
        }
        let name = if self.http.is_some() {
            "LLM"
        } else {
            "MCP sampling"
        };
        Err(last
            .unwrap()
            .context(format!("{name} translation failed after {max} attempts.")))
    }

    fn execute(
        &self,
        input: &str,
        unit: &Unit<'_>,
        limit: usize,
        qualified: bool,
        data: &mut Response,
    ) -> Result<Vec<String>> {
        if let Some(http) = &self.http {
            http.execute(&self.config, input, limit, data)?;
        } else {
            data.text = crate::sample(self.config.sampling_request(input))?;
            data.bytes = data.text.len();
            if data.bytes > limit {
                data.oversized = true;
                bail!(
                    "Sampling response exceeded health guard threshold ({} bytes > {limit} bytes).",
                    data.bytes
                );
            }
        }
        data.error_prefix = Some("llm-empty-output");
        ensure!(
            !data.text.trim().is_empty(),
            "LLM translation response did not contain usable output text."
        );
        data.error_prefix = Some("llm-linecount-mismatch");
        let lines = indexed(&data.text, unit.body.len())?;
        // Prompt order can differ from chronological order. Validate only the
        // final value of each numbered slot, after duplicate handling.
        data.error_prefix = Some("llm-empty-output");
        for (i, (line, &pos)) in lines.iter().zip(&unit.prompt_order).enumerate() {
            ensure!(
                !line.trim().is_empty() || unit.body[pos].flatten().is_empty(),
                "LLM returned blank text for nonempty cue at prompt position {}.",
                i + 1
            );
        }
        data.error_prefix = None;
        // Invalid HTTP and MCP responses must not lower the limit for a retry.
        if qualified {
            self.window.lock().unwrap().record(data.bytes);
        }
        Ok(lines)
    }
}

// Decoded responses are recorded before subtitle validation in the reference.
fn history_files(reason: Option<&str>, failed: bool) -> &'static [&'static str] {
    match (failed, reason) {
        (false, _) => &["llm-io"],
        (true, Some("llm-empty-output" | "llm-linecount-mismatch")) => &["llm-io", "llm-io-error"],
        (true, _) => &["llm-io-error"],
    }
}

struct Record<'a> {
    provider: &'a Provider<'a>,
    unit: &'a Unit<'a>,
    input: &'a str,
    hint: &'a str,
    attempt: i32,
    health: Snapshot,
    qualified: bool,
    data: &'a Response,
}

impl Record<'_> {
    fn write(&self, prefix: &str, error: Option<&anyhow::Error>) -> Result<()> {
        use std::{fs, io::Write};
        let cfg = &self.provider.config;
        let dir = crate::temp_root().join("translatehistory");
        fs::create_dir_all(&dir)?;
        let tag = format!(
            "{prefix}.main-{}.attempt-{}-of-{}.{}.",
            self.unit.group,
            self.attempt,
            cfg.attempts,
            time::OffsetDateTime::now_utc().unix_timestamp_nanos()
        );
        let mut file = tempfile::Builder::new()
            .prefix(&tag)
            .suffix(".md")
            .tempfile_in(dir)?;
        let mut sections = vec![
            ("attempt", format!("{}/{}", self.attempt, cfg.attempts)),
            ("endpoint", display_url(&cfg.endpoint)),
            ("model", cfg.model.clone()),
            ("apiType", cfg.api.clone()),
            ("targetLanguage", self.provider.lang.to_string()),
            ("expectedLineCount", self.unit.body.len().to_string()),
            ("contextHint", self.hint.to_string()),
            (
                "reasoningSetting",
                if cfg.reasoning.is_empty() {
                    "low".into()
                } else {
                    cfg.reasoning.clone()
                },
            ),
            ("reasoningOutput", self.data.reasoning.clone()),
            ("outputTokens", self.data.tokens.to_string()),
            ("responseBytes", self.data.bytes.to_string()),
            ("healthSampleQualified", self.qualified.to_string()),
            ("healthBucket", self.provider.bucket.clone()),
            ("healthSampleCount", self.health.count.to_string()),
            ("healthAverageBytes", format!("{:.1}", self.health.average)),
            ("healthGuardThresholdBytes", self.health.guard.to_string()),
            ("healthGuardHardCapBytes", HARD_CAP.to_string()),
            ("systemPrompt", cfg.system.clone()),
            ("inputPrompt", self.input.into()),
            ("output", self.data.text.clone()),
        ];
        if let Some(e) = error {
            sections.push(("error", e.to_string()));
            sections.push(("responseStatus", self.data.status.clone()));
            sections.push(("responseBody", self.data.raw.clone()));
        }
        writeln!(
            file,
            "\u{feff}# {prefix}\n\n- timestamp: {}\n",
            crate::timestamp()
        )?;
        for (name, value) in sections {
            let value = if let Some(key) = cfg.key.as_ref() {
                value.replace(key, "[REDACTED]")
            } else {
                value
            };
            writeln!(file, "## {name}\n\n```text\n{value}\n```\n")?;
        }
        let (_, path) = file.keep()?;
        log("llm", &format!("LLM I/O dump written: {}", path.display()));
        if let (Some(prefix), Some(_)) = (self.data.error_prefix, error) {
            crate::snapshot(
                prefix,
                "translate",
                &format!("Detailed LLM log: {}", path.display()),
            );
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn settings() -> Settings {
        Settings {
            endpoint: String::new(),
            model: "local".into(),
            api: "openai".into(),
            auth: "none".into(),
            key: None,
            system: SYSTEM.into(),
            max_tokens: 2048,
            reasoning: String::new(),
            attempts: 1,
        }
    }

    #[test]
    fn azure_keys_require_a_complete_hostname_suffix() {
        let mut cfg = settings();
        cfg.auth = "key".into();
        cfg.key = Some("dummy-only".into());
        let http = Http {
            client: Client::new(),
            azure: None,
        };
        for host in ["notopenai.azure.com", "openai.azure.com.example.org"] {
            cfg.endpoint = format!("https://{host}/v1/chat/completions");
            let request = http
                .authorize(http.client.post(&cfg.endpoint), &cfg)
                .unwrap()
                .build()
                .unwrap();
            assert_eq!(
                request.headers().get("Authorization").unwrap(),
                "Bearer dummy-only"
            );
            assert!(!request.headers().contains_key("api-key"));
        }
    }

    #[test]
    fn azure_preflight_uses_the_configured_key_only_in_key_mode() {
        let mut cfg = settings();
        cfg.endpoint = "https://fixture.openai.azure.com/v1/chat/completions".into();
        cfg.key = Some("dummy-only".into());
        let client = Client::new();
        for mode in ["azure-rbac", "none", "key"] {
            cfg.auth = mode.into();
            let request = cfg
                .apply_key(client.get("https://fixture.openai.azure.com/v1/models"))
                .build()
                .unwrap();
            assert!(!request.headers().contains_key("Authorization"));
            assert_eq!(request.headers().contains_key("api-key"), mode == "key");
        }
    }

    #[test]
    fn azure_key_uses_api_key_header_without_bearer() {
        let mut cfg = settings();
        cfg.endpoint =
            "https://fixture.openai.azure.com/openai/deployments/test/chat/completions".into();
        cfg.auth = "key".into();
        cfg.key = Some("dummy-only".into());
        let http = Http {
            client: Client::new(),
            azure: None,
        };
        let translation = http
            .authorize(http.client.post(&cfg.endpoint), &cfg)
            .unwrap();
        let ocr = OcrAuth::AzureKey("dummy-only".into())
            .apply(http.client.post(&cfg.endpoint))
            .unwrap();
        for request in [translation, ocr] {
            let request = request.build().unwrap();
            assert_eq!(request.headers()["api-key"], "dummy-only");
            assert!(!request.headers().contains_key("Authorization"));
        }
    }

    #[test]
    fn empty_output_string_prevents_content_fallback() {
        let response = json!({"output":"", "content":"[1] unrelated"});
        assert_eq!(output(&response, false), "");
    }

    #[test]
    fn whitespace_content_string_prevents_choices_fallback() {
        let response = json!({"content":" \t", "choices":[{"text":"[1] unrelated"}]});
        assert_eq!(output(&response, false), " \t");
    }

    #[test]
    fn reasoning_only_output_defers_to_an_explicit_empty_content() {
        let response = json!({"output":[{"type":"reasoning","text":"ignored"}],
            "content":"", "message":{"text":"[1] unrelated"}});
        assert_eq!(output(&response, false), "");
    }

    #[test]
    fn blank_output_text_allows_structured_fallback() {
        let response = json!({"output_text":" ", "output":[{"text":"[1] valid"}], "content":""});
        assert_eq!(output(&response, false), "[1] valid");
    }

    #[test]
    fn health_bucket_trims_components_without_changing_case() {
        assert_eq!(
            health_bucket(" translate-ab ", " Model-A ", " zh-CN "),
            "translate-ab|Model-A|zh-CN"
        );
    }

    #[test]
    fn empty_health_bucket_components_use_documented_placeholders() {
        assert_eq!(
            health_bucket("", "  ", "\t"),
            "task-unknown|model-unknown|lang-unknown"
        );
    }

    #[test]
    fn each_task_has_its_own_scope_and_route() {
        let first = task_scope("translate");
        let second = task_scope("translate");
        assert_ne!(first, second);
        let id = first.strip_prefix("translate-").unwrap();
        assert_eq!(id.len(), 32);
        assert!(id.bytes().all(|b| b.is_ascii_hexdigit()));
        assert!(task_scope("workflow").starts_with("workflow-"));
    }

    #[test]
    fn history_preserves_both_entries_for_incomplete_cues() {
        assert_eq!(
            history_files(Some("llm-linecount-mismatch"), true),
            ["llm-io", "llm-io-error"]
        );
    }

    #[test]
    fn history_preserves_both_entries_for_empty_output() {
        assert_eq!(
            history_files(Some("llm-empty-output"), true),
            ["llm-io", "llm-io-error"]
        );
    }

    #[test]
    fn history_does_not_create_a_success_entry_on_transport_failure() {
        assert_eq!(history_files(None, true), ["llm-io-error"]);
        assert_eq!(
            history_files(Some("llm-http-error"), true),
            ["llm-io-error"]
        );
        assert_eq!(history_files(None, false), ["llm-io"]);
    }

    #[test]
    fn single_sampling_block_is_an_object_preserving_multiline_cjk() {
        let text = "第一行\n第二行";
        let params = settings().sampling_request(text);
        assert_eq!(
            params["messages"],
            json!([{"role":"user","content":{"type":"text","text":text}}])
        );
    }

    #[test]
    fn empty_model_omits_preferences_but_preserves_text() {
        let mut cfg = settings();
        cfg.model = "  ".into();
        let params = cfg.sampling_request("[1] test");
        assert!(params.get("modelPreferences").is_none());
        assert_eq!(params["messages"][0]["content"]["text"], "[1] test");
    }

    #[test]
    fn sampling_keeps_system_and_token_settings_outside_message() {
        let mut cfg = settings();
        cfg.max_tokens = 77;
        cfg.system = "context".into();
        let params = cfg.sampling_request("translate");
        assert_eq!(params["maxTokens"], 77);
        assert_eq!(params["systemPrompt"], "context");
        assert_eq!(
            params["modelPreferences"],
            json!({"hints":[{"name":"local"}]})
        );
        assert_eq!(
            params["messages"][0]["content"],
            json!({"type":"text","text":"translate"})
        );
    }
}
