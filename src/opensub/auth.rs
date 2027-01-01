use super::{AuthError, Session};
use anyhow::{bail, ensure, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::env;
use std::fs;
use std::io::{self, IsTerminal, Write};
use std::path::{Path, PathBuf};
use time::{macros::format_description, OffsetDateTime};

const ENDPOINT: &str = "https://api.opensubtitles.com/api/v1";
const USER_AGENT: &str = "SubtitleExtractslator/0.1";

#[derive(Default, Deserialize, Serialize)]
#[serde(default, rename_all = "PascalCase")]
pub(super) struct Credentials {
    pub api_key: Option<String>,
    pub username: Option<String>,
    pub password: Option<String>,
    pub endpoint: Option<String>,
    pub user_agent: Option<String>,
    updated_utc: Option<String>,
}

fn nonempty(value: Option<&str>) -> Option<&str> {
    value.map(str::trim).filter(|s| !s.is_empty())
}

fn relative_path() -> PathBuf {
    Path::new("SubtitleExtractslator").join("opensubtitles.auth.json")
}

fn cache_path() -> PathBuf {
    // Resolve the same user path before and after the first successful login.
    #[cfg(windows)]
    let base = env::var_os("LOCALAPPDATA").map(PathBuf::from);
    #[cfg(target_os = "macos")]
    let base = env::var_os("HOME").map(|v| PathBuf::from(v).join("Library/Application Support"));
    #[cfg(not(any(windows, target_os = "macos")))]
    let base = env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .or_else(|| env::var_os("HOME").map(|v| PathBuf::from(v).join(".local/share")));
    base.filter(|path| path.is_absolute())
        .unwrap_or_default()
        .join(relative_path())
}

fn write_cache(path: &Path, data: &[u8]) -> Result<()> {
    let dir = path.parent().expect("cache path includes a directory");
    fs::create_dir_all(dir)?;
    // A private temporary file avoids leaving truncated credentials on failure.
    let mut temp = tempfile::NamedTempFile::new_in(dir)?;
    temp.write_all(data)?;
    temp.persist(path)?;
    Ok(())
}

impl Credentials {
    fn complete(&self) -> bool {
        [&self.api_key, &self.username, &self.password]
            .into_iter()
            .all(|s| nonempty(s.as_deref()).is_some())
    }

    pub(super) fn endpoint(&self) -> &str {
        nonempty(self.endpoint.as_deref())
            .unwrap_or(ENDPOINT)
            .trim_end_matches('/')
    }

    pub(super) fn user_agent(&self) -> &str {
        nonempty(self.user_agent.as_deref()).unwrap_or(USER_AGENT)
    }

    fn read(cache: &Path) -> Result<Self> {
        let legacy = relative_path();
        let path = if cache.is_file() {
            cache
        } else if legacy.is_file() {
            &legacy
        } else {
            return Err(AuthError::required("OpenSubtitles sk auth is empty."));
        };
        let data = fs::read(path)
            .map_err(|_| AuthError::required("OpenSubtitles sk auth cache cannot be parsed."))?;
        if path != cache {
            let message = match write_cache(cache, &data) {
                Ok(()) => "Migrated legacy OpenSubtitles auth cache.",
                Err(_) => "Legacy OpenSubtitles auth cache migration failed; reading legacy file in place.",
            };
            crate::log("auth", message);
        }
        let data = data.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&data);
        serde_json::from_slice::<Option<Self>>(data)
            .map_err(|_| AuthError::required("OpenSubtitles sk auth cache cannot be parsed."))?
            .ok_or_else(|| AuthError::required("OpenSubtitles sk auth cache is invalid."))
    }

    pub(super) fn acquire(endpoint: Option<&str>, ua: Option<&str>) -> Result<Self> {
        let mut state = Self::read(&cache_path())?;
        ensure!(
            state.complete(),
            AuthError::required("OpenSubtitles sk auth is empty or incomplete.")
        );
        if let Some(s) = nonempty(endpoint) {
            state.endpoint = Some(s.to_owned());
        }
        if let Some(s) = nonempty(ua) {
            state.user_agent = Some(s.to_owned());
        }
        Ok(state)
    }
}

fn field(args: &HashMap<String, String>, key: &str, prompt: &str) -> Result<String> {
    if let Some(value) = args.get(key).filter(|s| !s.trim().is_empty()) {
        return Ok(value.clone());
    }
    ensure!(io::stdin().is_terminal() && io::stdout().is_terminal(),
        "Missing required argument --{key}. Non-interactive mode cannot prompt. Provide --api-key, --username, and --password explicitly.");
    print!("{prompt}: ");
    io::stdout().flush()?;
    let mut entered = String::new();
    if key == "password" {
        entered = rpassword::read_password()?;
    } else {
        io::stdin().read_line(&mut entered)?;
    }
    ensure!(!entered.trim().is_empty(), "{prompt} cannot be empty.");
    Ok(entered.trim().to_owned())
}

pub fn auth(action: &str, args: &HashMap<String, String>) -> Result<Value> {
    let action = action.to_lowercase();
    let cache = cache_path();
    let endpoint = args.get("opensubtitles-endpoint").map(String::as_str);
    let ua = args.get("opensubtitles-user-agent").map(String::as_str);
    let (message, has_auth) = match action.as_str() {
        "login" | "aquire" => {
            let mut state = if action == "login" {
                Credentials {
                    api_key: Some(field(args, "api-key", "OpenSubtitles API key")?),
                    username: Some(field(args, "username", "OpenSubtitles username")?),
                    password: Some(field(args, "password", "OpenSubtitles password")?),
                    endpoint: Some(nonempty(endpoint).unwrap_or(ENDPOINT).to_owned()),
                    user_agent: Some(nonempty(ua).unwrap_or(USER_AGENT).to_owned()),
                    updated_utc: None,
                }
            } else {
                ensure!(nonempty(args.get("opensubtitles-api-key").map(String::as_str)).is_none(),
                    "--opensubtitles-api-key is no longer supported. Run subtitle auth login to store api-key and retry.");
                Credentials::acquire(endpoint, ua)?
            };
            if let Err(error) = Session::login(&state) {
                if error.is::<AuthError>() {
                    return Err(error);
                }
                return Err(AuthError::required(format!(
                    "OpenSubtitles auth {action} failed. {error}"
                )));
            }
            if action == "login" {
                state.api_key = state.api_key.map(|s| s.trim().to_owned());
                state.username = state.username.map(|s| s.trim().to_owned());
                state.updated_utc = Some(OffsetDateTime::now_utc().format(format_description!(
                    "[year]-[month]-[day]T[hour]:[minute]:[second].[subsecond digits:7]+00:00"
                ))?);
                write_cache(&cache, &serde_json::to_vec_pretty(&state)?)?;
                ("OpenSubtitles auth login saved.", true)
            } else {
                ("OpenSubtitles auth acquired successfully.", true)
            }
        }
        "status" if !cache.is_file() => ("OpenSubtitles auth cache not found.", false),
        "status" => match Credentials::read(&cache) {
            Ok(state) if state.complete() => ("OpenSubtitles auth cache is ready.", true),
            Ok(_) => ("OpenSubtitles auth cache is incomplete.", false),
            Err(_) => (
                "OpenSubtitles auth cache exists but is invalid. Run subtitle auth login.",
                false,
            ),
        },
        "clear" => {
            for path in [&cache, &relative_path()] {
                if path.is_file() {
                    fs::remove_file(path)?;
                }
            }
            ("OpenSubtitles auth cache cleared.", false)
        }
        _ => bail!(
            "Unsupported subtitle auth action. Use: subtitle auth <login|aquire|status|clear>."
        ),
    };
    Ok(json!({"Action":action,"Ok":true,"Message":message,"HasAuth":has_auth,"CachePath":cache}))
}
