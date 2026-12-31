use super::{auth::Credentials, query, AuthError};
use anyhow::{bail, ensure, Result};
use reqwest::{
    blocking::{Client, RequestBuilder, Response},
    header::{ACCEPT, RETRY_AFTER},
    redirect, StatusCode, Url,
};
use serde_json::{json, Value};
use std::time::Duration;
use time::{format_description::well_known::Rfc2822, OffsetDateTime};

const ATTEMPTS: u64 = 20;

pub(super) struct Session<'a> {
    credentials: &'a Credentials,
    client: Client,
    endpoint: String,
    token: String,
}

pub(super) fn redirected_endpoint(raw: &str) -> Option<String> {
    let host = raw.trim();
    if host.is_empty() {
        return None;
    }
    let absolute = if host.contains("://") {
        host.to_owned()
    } else {
        format!("https://{host}")
    };
    let parsed = Url::parse(&absolute).ok()?;
    Some(format!("https://{}/api/v1", parsed.host_str()?))
}

pub(super) fn rate_limited(status: u16, body: &str) -> bool {
    let lower = body.to_ascii_lowercase();
    status == 429
        || ["rate limit", "too many requests", "429"]
            .iter()
            .any(|needle| lower.contains(needle))
}

pub(super) fn retry_delay(header: Option<&str>, attempt: u64, now: OffsetDateTime) -> Duration {
    let value = header.unwrap_or_default().trim();
    if let Ok(seconds) = value.parse::<i32>() {
        if seconds > 0 {
            return Duration::from_secs(seconds.min(120) as u64);
        }
    }
    if let Ok(when) = OffsetDateTime::parse(value, &Rfc2822) {
        if when > now {
            return (when - now).unsigned_abs().min(Duration::from_secs(120));
        }
    }
    Duration::from_secs((2 + attempt * 2).min(60))
}

pub(super) fn sanitize(body: &str) -> String {
    fn redact(value: &mut Value) {
        match value {
            Value::Object(map) => {
                for (k, v) in map {
                    match k.to_ascii_lowercase().replace(['_', '-'], "").as_str() {
                        "password" | "apikey" | "token" | "accesstoken" | "refreshtoken"
                        | "authorization" => *v = json!("***REDACTED***"),
                        _ => redact(v),
                    }
                }
            }
            Value::Array(array) => array.iter_mut().for_each(redact),
            _ => {}
        }
    }
    if body.trim().is_empty() {
        return "(empty)".into();
    }
    let mut parsed: Value = match serde_json::from_str(body) {
        Ok(v) => v,
        Err(_) => return "(non-JSON body omitted)".into(),
    };
    redact(&mut parsed);
    let mut text = parsed.to_string();
    if let Some((n, _)) = text.char_indices().nth(8000) {
        text.truncate(n);
        text.push_str("\n...(truncated)...");
    }
    text
}

// ProductInfoHeaderValue.Parse accepts a single product[/version] or a
// balanced comment. HeaderValue alone also accepts a list of products.
fn user_agent(value: &str) -> Result<String> {
    fn token(text: &str) -> (&str, &str) {
        let end = text
            .bytes()
            .take_while(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(b))
            .count();
        text.split_at(end)
    }

    let invalid = |part: &str| anyhow::anyhow!("The format of value '{part}' is invalid.");
    let mut product = String::new();
    let suffix = if value.starts_with('(') {
        let mut depth = 0;
        let mut escaped = false;
        let mut end = None;
        for (index, c) in value.char_indices() {
            if escaped {
                escaped = false;
                continue;
            }
            match c {
                '\\' => escaped = true,
                '(' => depth += 1,
                ')' => {
                    depth -= 1;
                    if depth == 0 {
                        end = Some(index + 1);
                        break;
                    }
                }
                _ => {}
            }
        }
        let end = end.ok_or_else(|| invalid(value))?;
        product.push_str(&value[..end]);
        &value[end..]
    } else {
        let (name, tail) = token(value);
        ensure!(!name.is_empty(), invalid(value));
        product.push_str(name);
        if let Some(part) = tail.trim_start().strip_prefix('/') {
            let (version, rest) = token(part.trim_start());
            ensure!(!version.is_empty(), invalid(value));
            product.push('/');
            product.push_str(version);
            rest
        } else {
            tail
        }
    };
    if !suffix.is_empty() {
        let rest = suffix.trim_start();
        return Err(invalid(if rest == suffix { value } else { rest }));
    }
    Ok(product)
}

impl<'a> Session<'a> {
    pub fn login(credentials: &'a Credentials) -> Result<Self> {
        // Never forward custom credential headers or POST bodies across origins.
        let redirects = redirect::Policy::custom(|attempt| {
            if attempt.previous().len() >= 10 {
                return attempt.error("too many HTTP redirects");
            }
            if attempt
                .previous()
                .iter()
                .any(|u| u.origin() != attempt.url().origin())
            {
                attempt.stop()
            } else {
                attempt.follow()
            }
        });
        let client = Client::builder()
            .timeout(Duration::from_secs(60))
            .no_gzip()
            .redirect(redirects)
            .user_agent(user_agent(credentials.user_agent())?)
            .build()?;
        let mut session = Self {
            client,
            credentials,
            endpoint: credentials.endpoint().into(),
            token: String::new(),
        };
        let req = session
            .request("/login")?
            .json(&json!({"username":credentials.username,"password":credentials.password}));
        let result = session.json(req.send()?, "login")?;
        session.token = result["token"]
            .as_str()
            .filter(|v| !v.trim().is_empty())
            .ok_or_else(|| {
                AuthError::required(
                    "OpenSubtitles login succeeded but token was missing in response.",
                )
            })?
            .to_owned();
        if let Some(endpoint) = result["base_url"].as_str().and_then(redirected_endpoint) {
            session.endpoint = endpoint;
            crate::log(
                "opensubtitles",
                &format!(
                    "Login resolved base_url. Active endpoint switched to {}",
                    session.endpoint
                ),
            );
        }
        Ok(session)
    }

    fn request(&self, path: &str) -> Result<RequestBuilder> {
        let url = format!("{}{path}", self.endpoint);
        let req = if path.starts_with("/subtitles?") {
            self.client.get(url)
        } else {
            self.client.post(url)
        };
        let req = req.header(ACCEPT, "application/json").header(
            "Api-Key",
            self.credentials.api_key.as_deref().unwrap_or_default(),
        );
        if path == "/login" {
            return Ok(req);
        }
        ensure!(
            !self.token.trim().is_empty(),
            AuthError::required(
                "Missing OpenSubtitles Authorization token for protected endpoint."
            )
        );
        Ok(req.bearer_auth(&self.token))
    }

    fn failure(&self, operation: &str, status: StatusCode, body: &str) -> anyhow::Error {
        let (name, auth, method) = match operation {
            "login" => ("login failed", "login failed", "POST"),
            "resolve-download-link" => (
                "download-link request failed",
                "download-link authorization failed",
                "POST",
            ),
            "download-file" => (
                "download failed",
                "file download authorization failed",
                "GET",
            ),
            _ => ("search failed", "search authorization failed", "GET"),
        };
        if operation != "search-rate-limited" && matches!(status.as_u16(), 401 | 403) {
            return AuthError::required(format!("OpenSubtitles {auth} ({status})."));
        }
        let mut body = sanitize(body);
        for secret in [
            self.credentials.password.as_deref(),
            self.credentials.api_key.as_deref(),
            Some(self.token.as_str()),
        ]
        .into_iter()
        .flatten()
        .filter(|s| !s.is_empty())
        {
            body = body.replace(secret, "***REDACTED***");
        }
        let title = if operation == "search-rate-limited" {
            format!("OpenSubtitles search rate-limited after {ATTEMPTS} retries. Last response: {status}.")
        } else {
            format!("OpenSubtitles {name} ({status}).")
        };
        anyhow::anyhow!("{title} Body: {body}\nOPEN_SUB_HTTP_DEBUG_START\noperation: {operation}\nrequest.method: {method}\nresponse.status: {status}\nresponse.body:\n{body}\nOPEN_SUB_HTTP_DEBUG_END")
    }

    fn json(&self, response: Response, operation: &str) -> Result<Value> {
        let status = response.status();
        let body = response.text()?;
        if !status.is_success() {
            return Err(self.failure(operation, status, &body));
        }
        Ok(serde_json::from_str(body.trim_start_matches('\u{feff}'))?)
    }

    pub fn page(&self, query: &str, language: Option<&str>) -> Result<Vec<query::Candidate>> {
        let mut path = format!(
            "/subtitles?query={}&order_by=download_count&order_direction=desc",
            escape(query)
        );
        if let Some(lang) = language {
            path.push_str("&languages=");
            path.push_str(&escape(lang));
        }
        for attempt in 1..=ATTEMPTS {
            let response = self.request(&path)?.send()?;
            let status = response.status();
            if status.is_success() {
                return Ok(query::candidates(&self.json(response, "search")?, language));
            }
            let retry_after = response
                .headers()
                .get(RETRY_AFTER)
                .and_then(|h| h.to_str().ok())
                .map(str::to_owned);
            let body = response.text()?;
            if !rate_limited(status.as_u16(), &body) {
                return Err(self.failure("search", status, &body));
            }
            if attempt == ATTEMPTS {
                return Err(self.failure("search-rate-limited", status, &body));
            }
            let delay = retry_delay(retry_after.as_deref(), attempt, OffsetDateTime::now_utc());
            crate::log(
                "opensubtitles",
                &format!(
                    "Search rate-limited. attempt={attempt}/{ATTEMPTS} waitSeconds={:.0}",
                    delay.as_secs_f64()
                ),
            );
            std::thread::sleep(delay);
        }
        bail!("OpenSubtitles search failed due to unexpected retry loop termination.")
    }

    pub fn file(&self, candidate: &query::Candidate) -> Result<Vec<u8>> {
        let link = if let Some(id) = &candidate.file_id {
            let request = self.request("/download")?.json(&json!({"file_id":id}));
            let data = self.json(request.send()?, "resolve-download-link")?;
            data["link"]
                .as_str()
                .filter(|s| !s.trim().is_empty())
                .ok_or_else(|| {
                    anyhow::anyhow!("OpenSubtitles response does not contain download link.")
                })?
                .to_owned()
        } else if let Some(url) = candidate
            .download_url
            .as_ref()
            .filter(|v| !v.trim().is_empty())
        {
            url.clone()
        } else {
            bail!("OpenSubtitles candidate has neither file_id nor direct download URL.")
        };
        let url = Url::parse(&link)?;
        let request = if url.origin() == Url::parse(&self.endpoint)?.origin() {
            self.client.get(url).header(
                "Api-Key",
                self.credentials.api_key.as_deref().unwrap_or_default(),
            )
        } else {
            // A CDN may redirect to another file host. No credentials travel with this request.
            Client::builder()
                .timeout(Duration::from_secs(60))
                .no_gzip()
                .user_agent(user_agent(self.credentials.user_agent())?)
                .build()?
                .get(url)
        };
        let response = request
            .header(ACCEPT, "application/json")
            .send()
            .map_err(reqwest::Error::without_url)?;
        let status = response.status();
        if !status.is_success() {
            return Err(self.failure("download-file", status, &response.text()?));
        }
        Ok(response.bytes()?.to_vec())
    }
}

// Uri.EscapeDataString encodes spaces as %20 and leaves only RFC 3986 unreserved characters.
fn escape(input: &str) -> String {
    use std::fmt::Write;
    let mut escaped = String::new();
    for b in input.bytes() {
        if b.is_ascii_alphanumeric() || b"-._~".contains(&b) {
            escaped.push(char::from(b))
        } else {
            write!(&mut escaped, "%{b:02X}").unwrap()
        }
    }
    escaped
}
