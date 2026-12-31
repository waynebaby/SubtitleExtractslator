use super::query::{candidates, languages, variants};
use super::service::{rate_limited, redirected_endpoint, retry_delay, sanitize};
use super::*;
use serde_json::json;
use std::time::Duration;
use time::OffsetDateTime;

#[test]
fn episode_markers_and_stripped_filenames() {
    assert_eq!(
        queries("Shows/Title.Name-S2E4.720p.WEB-DL.mkv"),
        ("title name".into(), "title name s02e04".into())
    );
    assert_eq!(
        queries("Shows/5x09.mkv"),
        ("".into(), "shows s05e09".into())
    );
    assert_eq!(queries("movie.mkv").1, "movie s00e00");
    assert_eq!(queries("1080p.mkv").1, "unknown s00e00");
}

#[test]
fn search_fallbacks_preserve_order() {
    assert_eq!(languages("zh-tw"), ["zh-tw", "zh", "zho", "chi", "zh-cn"]);
    assert_eq!(languages("ENG"), ["eng", "en"]);
    assert!(languages("und").is_empty());
    assert_eq!(
        variants("Film_Title.1080p"),
        ["Film_Title.1080p", "Film Title 1080p", "Film Title"]
    );
    assert_eq!(variants("Title"), ["Title"]);
}

#[test]
fn metadata_parsing() {
    let page = json!({"data":[{"attributes":{
        "files":[{},{"file_id":" "},{"file_id":-8}],
        "feature_details":{"title":"Example","season_number":1,"episode_number":3,"year":2020},
        "ratings":"6.8","download_count":229
    }}, {"missing_attributes":true}, {"attributes":{}}]});
    let parsed = candidates(&page, Some("en"));
    assert_eq!(parsed.len(), 2);
    assert_eq!(parsed[0].file_id.as_deref(), Some("-8"));
    assert_eq!(parsed[0].name, "Example S1E3 (2020)");
    assert_eq!(parsed[0].score, 6.8);
    assert_eq!(parsed[1].name, "subtitle");
    assert_eq!(parsed[1].language, "en");
}

#[test]
fn retry_after_seconds_or_http_date() {
    let now = OffsetDateTime::UNIX_EPOCH;
    for (header, attempt, seconds) in [
        ("500", 1, 120),
        ("2", 1, 2),
        ("0", 2, 6),
        ("Thu, 01 Jan 1970 00:00:10 GMT", 2, 10),
        ("Thu, 01 Jan 1970 03:00:00 GMT", 2, 120),
        ("bad", 3, 8),
    ] {
        assert_eq!(
            retry_delay(Some(header), attempt, now),
            Duration::from_secs(seconds)
        );
    }
    assert_eq!(retry_delay(None, 1, now), Duration::from_secs(4));
}

#[test]
fn retry_trigger() {
    assert!(rate_limited(429, ""));
    assert!(rate_limited(503, "Too Many Requests"));
    assert!(rate_limited(403, "rate LIMIT"));
    assert!(rate_limited(400, "429"));
    assert!(!rate_limited(401, "Unauthorized"));
}

#[test]
fn base_url_rebuilds_api_root() {
    assert_eq!(
        redirected_endpoint("api.opensubtitles.com").as_deref(),
        Some("https://api.opensubtitles.com/api/v1")
    );
    assert_eq!(
        redirected_endpoint("http://vip-api.opensubtitles.com:81/path").as_deref(),
        Some("https://vip-api.opensubtitles.com/api/v1")
    );
    assert!(redirected_endpoint("  ").is_none());
}

#[test]
fn debug_redacts_nested_credentials() {
    let filtered = sanitize(
        r#"{"nested":{"password":"fixture-secret","api_key":"fixture-key","token":"fixture-token"}}"#,
    );
    assert!(!filtered.contains("fixture"));
    assert!(filtered.contains("***REDACTED***"));
}
