//! OpenSubtitles API, credentials and candidate selection shared by CLI and MCP.
mod auth;
mod query;
mod service;
#[cfg(test)]
mod tests;

use anyhow::{ensure, Result};
pub use auth::auth;
use auth::Credentials;
pub use query::queries;
use query::{Candidate, LIMIT};
use serde_json::{json, Value};
use service::Session;
use std::{
    collections::HashSet,
    env, fmt, fs,
    io::{self, Write},
    path::Path,
};

#[derive(Debug)]
pub struct AuthError {
    pub code: String,
    pub message: String,
}

impl AuthError {
    fn required(reason: impl fmt::Display) -> anyhow::Error {
        let message = format!(
            "{reason} Authentication missing, expired, or unauthorized. Please Run subtitle auth login and retry."
        );
        Self {
            code: "auth_relogin_required".into(),
            message,
        }
        .into()
    }
}

impl fmt::Display for AuthError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}
impl std::error::Error for AuthError {}

fn stage(session: &Session<'_>, query: &str, language: &str, name: &str) -> Result<Vec<Candidate>> {
    crate::log(
        "opensubtitles",
        &format!("Search stage={name} query={query} lang={language}"),
    );
    let mut rows = vec![];
    let mut seen = HashSet::new();
    let variants = query::variants(query);
    let languages = query::languages(language);
    // The reference tries every strict alias before considering any unfiltered pages.
    'pages: for unrestricted in [false, true] {
        if unrestricted && !rows.is_empty() {
            break;
        }
        let filters: Vec<_> = if unrestricted {
            vec![None]
        } else {
            languages.iter().map(|s| Some(s.as_str())).collect()
        };
        for variant in &variants {
            for &filter in &filters {
                for item in session.page(variant, filter)? {
                    if seen.insert(item.key()) {
                        rows.push(item);
                        if rows.len() == LIMIT {
                            break 'pages;
                        }
                    }
                }
            }
        }
    }
    rows.sort_by(|a, b| {
        b.score
            .total_cmp(&a.score)
            .then_with(|| a.name.to_lowercase().cmp(&b.name.to_lowercase()))
    });
    for (index, item) in rows.iter_mut().enumerate() {
        item.rank = index + 1;
    }
    crate::log(
        "opensubtitles",
        &format!(
            "Search stage={name} completed. candidateCount={}",
            rows.len()
        ),
    );
    Ok(rows)
}

fn find(
    credentials: &Credentials,
    primary: &str,
    normalized: &str,
    language: &str,
) -> Result<Vec<Candidate>> {
    let primary = primary.trim();
    let normalized = normalized.trim();
    let run = || -> Result<Vec<Candidate>> {
        ensure!(
            !primary.is_empty(),
            "OpenSubtitles search requires non-empty searchQueryPrimary."
        );
        ensure!(
            !normalized.is_empty(),
            "OpenSubtitles search requires non-empty searchQueryNormalized."
        );
        let session = Session::login(credentials)?;
        for (query, lang, stage_name) in [
            (primary, language, "primary-target-language"),
            (normalized, language, "normalized-target-language"),
            (primary, "und", "primary-any-language"),
            (normalized, "und", "normalized-any-language"),
        ] {
            let rows = stage(&session, query, lang, stage_name)?;
            if !rows.is_empty() || primary.eq_ignore_ascii_case(normalized) {
                return Ok(rows);
            }
        }
        Ok(vec![])
    };
    match run() {
        Err(error) if !error.is::<AuthError>() => {
            crate::log(
                "opensubtitles",
                &format!("Real search failed. Returning empty candidate list. reason={error}"),
            );
            Ok(vec![])
        }
        other => other,
    }
}

fn lookup(
    credentials: &Credentials,
    input: &str,
    lang: &str,
    primary: &str,
    normalized: &str,
) -> Result<Vec<Candidate>> {
    crate::log(
        "opensubtitles",
        &format!("Searching candidates. input={input} target={lang}"),
    );
    if env::var("OPENSUBTITLES_MOCK").is_ok_and(|s| !s.trim().is_empty()) {
        let stem = Path::new(input)
            .file_stem()
            .unwrap_or_default()
            .to_string_lossy();
        return Ok(vec![Candidate {
            rank: 1,
            language: lang.into(),
            score: 0.92,
            name: format!("{stem}.{lang}.srt"),
            source: "mock-source",
            download_url: None,
            file_id: None,
        }]);
    }
    find(credentials, primary, normalized, lang)
}

pub fn search(
    input: &str,
    lang: &str,
    primary: &str,
    normalized: &str,
    endpoint: Option<&str>,
    ua: Option<&str>,
) -> Result<Value> {
    let credentials = Credentials::acquire(endpoint, ua)?;
    let mut rows = lookup(&credentials, input, lang, primary, normalized)?;
    if crate::is_mcp() {
        for row in &mut rows {
            row.download_url = None;
        }
    }
    Ok(json!({"Input":input,"TargetLanguage":lang,"Candidates":rows}))
}

fn save(credentials: &Credentials, item: &Candidate, output: &str) -> Result<()> {
    ensure!(
        item.source != "mock-source",
        "Mock OpenSubtitles candidate cannot be adopted as a real subtitle file."
    );
    ensure!(
        !output.trim().is_empty(),
        "OpenSubtitles output path is empty."
    );
    crate::log(
        "opensubtitles",
        &format!(
            "Downloading candidate. fileId={} name={}",
            item.file_id.as_deref().unwrap_or("n/a"),
            item.name
        ),
    );
    let bytes = Session::login(credentials)?.file(item)?;
    if let Some(dir) = Path::new(output).parent() {
        fs::create_dir_all(dir)?;
    }
    fs::write(output, bytes)?;
    crate::log(
        "opensubtitles",
        &format!("Candidate downloaded to: {output}"),
    );
    Ok(())
}

pub fn download(
    input: &str,
    lang: &str,
    output: &str,
    rank: Option<i32>,
    file_id: Option<&str>,
    endpoint: Option<&str>,
    ua: Option<&str>,
) -> Result<Value> {
    let rank = rank.unwrap_or(1);
    ensure!(rank > 0, "--candidate-rank must be greater than 0.");
    let credentials = Credentials::acquire(endpoint, ua)?;
    let id = file_id.filter(|s| !s.trim().is_empty());
    let (input, lang) = if crate::is_mcp() {
        ensure!(
            id.is_some(),
            "OpenSubtitles download requires a non-empty fileId from a previous search result."
        );
        ("", "unknown")
    } else {
        crate::media::ensure_file(input)?;
        (input, lang)
    };
    let (strategy, item) = if let Some(file) = id {
        let label = if crate::is_mcp() { file.trim() } else { file };
        (
            "direct-file-id",
            Candidate {
                rank: 1,
                language: lang.into(),
                score: 0.0,
                name: format!("opensubtitles-file-{label}"),
                source: "opensubtitles",
                download_url: None,
                file_id: Some(file.trim().into()),
            },
        )
    } else {
        let (primary, normalized) = queries(input);
        let choices = find(&credentials, &primary, &normalized, lang)?;
        let count = choices.len();
        ensure!(
            count != 0,
            "OpenSubtitles search returned no candidates to download."
        );
        let selected = choices.into_iter().nth(rank as usize - 1).ok_or_else(|| {
            anyhow::anyhow!(
                "OpenSubtitles candidate rank {rank} is out of range. candidates={count}."
            )
        })?;
        ("search-rank", selected)
    };
    save(&credentials, &item, output)?;
    Ok(
        json!({"Input":input,"TargetLanguage":lang,"OutputPath":output,"Strategy":strategy,
        "CandidateRank":rank,"FileId":item.file_id,"CandidateName":item.name}),
    )
}

/// Only the internal workflow asks before adopting a download. Standalone
/// search/download and MCP tools never prompt.
pub fn adopt(input: &str, lang: &str, output: &str) -> Result<bool> {
    let (primary, normalized) = queries(input);
    let credentials = Credentials::acquire(None, None)?;
    let rows = lookup(&credentials, input, lang, &primary, &normalized)?;
    if rows.is_empty() || crate::is_mcp() {
        return Ok(false);
    }
    print!("OpenSubtitles has candidates. Use candidate #1? [y/N]: ");
    io::stdout().flush()?;
    let mut answer = String::new();
    io::stdin().read_line(&mut answer)?;
    if !matches!(
        answer
            .trim_end_matches(['\r', '\n'])
            .to_ascii_lowercase()
            .as_str(),
        "y" | "yes"
    ) {
        return Ok(false);
    }
    match save(&credentials, &rows[0], output) {
        Ok(()) => Ok(true),
        Err(e) => {
            crate::log(
                "workflow",
                &format!(
                    "OpenSubtitles adoption failed. Falling back to local extraction. reason={e}"
                ),
            );
            Ok(false)
        }
    }
}
