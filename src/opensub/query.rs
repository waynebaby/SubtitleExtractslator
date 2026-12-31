use regex::Regex;
use serde::Serialize;
use serde_json::Value;
use std::path::Path;
use std::sync::LazyLock;

static SEPARATORS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[._-]+").unwrap());
static TAGS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"(?i)\b(480p|576p|720p|1080p|2160p|x264|x265|h\.?264|h\.?265|webrip|",
        r"web[- ]?dl|bluray|brrip|hdrip|amzn|nf|hmax|ddp\d(\.\d)?|aac\d(\.\d)?)\b",
    ))
    .unwrap()
});
static EPISODE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)\bs(\d{1,2})[\s._-]*e(\d{1,2})\b").unwrap());
static COMPACT: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)\b(\d{1,2})x(\d{1,2})\b").unwrap());

fn collapse(value: &str) -> String {
    value.split_whitespace().collect::<Vec<_>>().join(" ")
}
fn normalize(value: &str) -> String {
    let value = SEPARATORS.replace_all(value, " ");
    let value = EPISODE.replace_all(&value, "");
    let value = COMPACT.replace_all(&value, "");
    collapse(&TAGS.replace_all(&value, "")).to_lowercase()
}

pub fn queries(input: &str) -> (String, String) {
    let path = Path::new(input);
    let primary = normalize(&path.file_stem().unwrap_or_default().to_string_lossy());
    let parent = normalize(
        &path
            .parent()
            .and_then(Path::file_name)
            .unwrap_or_default()
            .to_string_lossy(),
    );
    let title = if primary.is_empty()
        || ((!parent.is_empty()) && (EPISODE.is_match(&primary) || COMPACT.is_match(&primary)))
    {
        &parent
    } else {
        &primary
    };
    let title = if title.is_empty() { "unknown" } else { title };
    let (season, episode) = EPISODE
        .captures(input)
        .or_else(|| COMPACT.captures(input))
        .and_then(|m| Some((m[1].parse::<u8>().ok()?, m[2].parse::<u8>().ok()?)))
        .unwrap_or_default();
    let fallback = format!("{title} s{season:02}e{episode:02}");
    (primary, fallback)
}

pub(super) fn variants(query: &str) -> Vec<String> {
    let spaced = collapse(&SEPARATORS.replace_all(query, " "));
    let stripped = collapse(&TAGS.replace_all(&spaced, ""));
    let mut values = Vec::<String>::new();
    for value in [query.trim(), &spaced, &stripped] {
        if !value.is_empty() && !values.iter().any(|s| s.eq_ignore_ascii_case(value)) {
            values.push(value.to_owned())
        }
    }
    values
}

pub(super) fn languages(language: &str) -> Vec<String> {
    let language = language.trim().to_lowercase();
    let aliases: &[&str] = match language.as_str() {
        "" | "und" => return vec![],
        "zh" | "zh-cn" | "zh-tw" => &["zh", "zho", "chi", "zh-cn", "zh-tw"],
        "en" | "eng" => &["en", "eng"],
        _ => &[],
    };
    let mut values = vec![language.clone()];
    for &alias in aliases {
        if alias != language {
            values.push(alias.to_owned())
        }
    }
    values
}

#[derive(Serialize)]
#[serde(rename_all = "PascalCase")]
pub(super) struct Candidate {
    pub rank: usize,
    pub language: String,
    pub score: f64,
    pub name: String,
    pub source: &'static str,
    pub download_url: Option<String>,
    pub file_id: Option<String>,
}

impl Candidate {
    pub fn key(&self) -> String {
        match &self.file_id {
            Some(id) => format!("file:{id}"),
            None => format!("name:{}|lang:{}", self.name, self.language),
        }
        .to_lowercase()
    }
}

fn read(value: &Value, key: &str) -> Option<String> {
    match value.get(key)? {
        Value::String(s) => Some(s.clone()),
        Value::Object(_) => None,
        Value::Null => Some(String::new()),
        Value::Bool(b) => Some(if *b { "True" } else { "False" }.into()),
        other => Some(other.to_string()),
    }
}

fn release_name(attributes: &Value) -> String {
    if let Some(name) = read(attributes, "release").filter(|s| !s.trim().is_empty()) {
        return name;
    }
    let info = &attributes["feature_details"];
    let mut label = read(info, "title").unwrap_or_else(|| "subtitle".into());
    let field = |key| read(info, key).filter(|s| !s.trim().is_empty());
    if let (Some(season), Some(episode)) = (field("season_number"), field("episode_number")) {
        label += &format!(" S{season}E{episode}");
    }
    if let Some(year) = field("year") {
        label += &format!(" ({year})");
    }
    label
}

pub(super) const LIMIT: usize = 5;

pub(super) fn candidates(page: &Value, lang: Option<&str>) -> Vec<Candidate> {
    page["data"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|item| item.get("attributes"))
        .take(LIMIT)
        .enumerate()
        .map(|(index, a)| {
            let file_id = a["files"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|f| &f["file_id"])
                .find_map(|id| {
                    id.as_i64().map(|v| v.to_string()).or_else(|| {
                        id.as_str()
                            .filter(|s| !s.trim().is_empty())
                            .map(str::to_owned)
                    })
                });
            let score = ["ratings", "download_count"]
                .iter()
                .find_map(|key| {
                    a[key].as_f64().or_else(|| {
                        a[key]
                            .as_str()?
                            .trim()
                            .parse::<f64>()
                            .ok()
                            .filter(|v| v.is_finite())
                    })
                })
                .unwrap_or_default();
            Candidate {
                rank: index + 1,
                language: read(a, "language").unwrap_or_else(|| lang.unwrap_or("und").into()),
                score,
                name: release_name(a),
                source: "opensubtitles",
                download_url: read(a, "url"),
                file_id,
            }
        })
        .collect()
}
