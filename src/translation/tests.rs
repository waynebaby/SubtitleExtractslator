use super::*;
use std::fs;
use std::path::PathBuf;

fn samples() -> Vec<PathBuf> {
    for dir in ["TestSubtitles/InputFiles", "samples"] {
        let mut paths: Vec<_> = fs::read_dir(Path::new(env!("CARGO_MANIFEST_DIR")).join(dir))
            .into_iter()
            .flatten()
            .map(|entry| entry.unwrap().path())
            .filter(|p| p.extension().is_some_and(|v| v == "srt"))
            .collect();
        if !paths.is_empty() {
            paths.sort();
            return paths;
        }
    }
    vec![]
}

#[test]
fn input_files_directory_should_contain_srt_files() {
    assert!(!samples().is_empty());
}

#[test]
fn each_input_file_should_translate_to_chinese_and_write_to_output_files() {
    let tmp = tempfile::tempdir().unwrap();
    for path in samples() {
        let source = parse(&fs::read_to_string(&path).unwrap()).unwrap();
        assert!(!source.is_empty());
        let mut ordered = source.clone();
        ordered.sort_by_key(|c| c.start);
        let units = units(&ordered, 5, 3);
        assert!(!units.is_empty());
        let mut translated = Vec::new();
        for unit in units {
            let fake = unit
                .body
                .iter()
                .enumerate()
                .map(|(i, c)| format!("测试{} {}", i + 1, c.flatten()))
                .collect();
            translated.extend(unit.rebuild(fake).unwrap());
        }
        translated.sort_by_key(|c| c.index);
        assert_eq!(source.len(), translated.len());
        for (a, b) in source.iter().zip(&translated) {
            assert_eq!((a.index, a.start, a.end), (b.index, b.start, b.end));
            for line in &b.lines {
                assert!(!line.starts_with("中文:"));
                assert!(width(line) <= 32, "{line}");
            }
        }
        assert!(translated
            .iter()
            .flat_map(|c| &c.lines)
            .any(|l| l.chars().any(|c| ('一'..='龿').contains(&c))));
        let output = tmp
            .path()
            .join(path.file_name().unwrap())
            .with_extension("zh.srt");
        save(&output, &translated).unwrap();
        assert!(output.is_file());
        let text = fs::read_to_string(output).unwrap();
        assert!(text.starts_with('\u{feff}'));
        assert_eq!(parse(&text).unwrap(), translated);
    }
}

#[test]
fn handles_mixed_separators_skips_noise_and_orders_on_save() {
    let input="\u{feff}2\r\n00:00:00.003 --> 00:00:01,000\r\n X \r\nY\r\n\r\nnoise\n3\nbroken\n1\n00:00:00,000-->00:00:00,002\nZ";
    let cues = parse(input).unwrap();
    assert_eq!(cues.len(), 2);
    assert_eq!(cues[0].start, 3);
    assert_eq!(cues[0].lines, [" X ", "Y"]);
    assert_eq!(cues[0].flatten(), "X Y");
    assert_eq!(
        serialize(&cues).replace("\r\n", "\n"),
        "1\n00:00:00,000 --> 00:00:00,002\nZ\n\n2\n00:00:00,003 --> 00:00:01,000\n X \nY\n\n"
    );
}

#[test]
fn invalid_time_ranges_and_precision_rejected() {
    for t in [
        "24:00:00,000",
        "00:60:00,000",
        "00:00:60,000",
        "0:00:00,000",
        "00:00:00,00",
        "00:00:00,0000",
    ] {
        assert!(
            parse(&format!("1\n{t} --> 00:00:00,100\nx\n")).is_err(),
            "{t}"
        );
    }
}

#[test]
fn units_have_one_context_group_on_each_side_without_translating_it() {
    let cues: Vec<_> = (1..=9)
        .map(|i| Cue {
            index: i,
            start: 0,
            end: 42,
            lines: vec![format!("Cue {i}")],
        })
        .collect();
    let all = units(&cues, 2, 2);
    assert_eq!(all.len(), 3);
    assert_eq!(all[0].hint(), "main=1; window=[1,2,3]");
    assert_eq!(all[1].hint(), "main=3; window=[2,3,4,5]");
    assert_eq!(all[2].hint(), "main=5; window=[4,5]");
    assert_eq!(all[1].body.len(), 4);
    assert_eq!(all[2].body.len(), 1);
    let guide = all[1].guide().replace("\r\n", "\n");
    assert!(guide.contains("<previous_context>\n    Cue 3\n    Cue 4\n"));
    assert!(guide.contains("<main_section>\n    [1]\tCue 5"));
    assert!(guide.contains("<following_context>\n    Cue 9"));
    assert_eq!(
        all.iter().map(|u| u.qualified()).collect::<Vec<_>>(),
        [false, true, false]
    );
}

#[test]
fn text_width_and_wrap_preserve_long_words() {
    assert_eq!(width("a한日A！"), 8);
    assert_eq!(wrap(&"汉".repeat(17)), ["汉".repeat(16), "汉".to_string()]);
    assert_eq!(wrap("  hello\n  there  "), ["hello there"]);
    assert_eq!(wrap(""), [""]);
    assert_eq!(
        wrap(&format!("prefix {} next", "a".repeat(33))),
        [
            "prefix".to_string(),
            "a".repeat(32),
            "a".to_string(),
            "next".to_string()
        ]
    );
}

#[test]
fn normalized_indices_are_complete_and_last_value_wins() {
    assert_eq!(
        provider::indexed(
            "preface\n[2] x\r\n［1］　好\n\u{feff}[2]\t二\u{200b}\n[3] extra",
            2
        )
        .unwrap(),
        ["好", "二"]
    );
    assert!(provider::indexed("[2] only", 2).is_err());
}

fn models_url(endpoint: &str) -> String {
    health::models_url(endpoint).unwrap().to_string()
}

#[test]
fn models_url_trims_known_suffixes_only() {
    for (input, expected) in [
        ("http://x/api/v1/chat", "http://x/models"),
        ("http://x/v1/chat/completions/", "http://x/v1/models"),
        ("http://x/v1/models/", "http://x/v1/models"),
        ("http://x/api/other", "http://x/api/other/models"),
    ] {
        assert_eq!(models_url(input), expected);
    }
}

#[test]
fn existing_models_route_does_not_append_to_version_query() {
    assert_eq!(
        models_url("https://example.invalid:8443/v1/models/?v=2#ignored"),
        "https://example.invalid:8443/v1/models?v=2"
    );
}

#[test]
fn models_url_preserves_host_named_like_a_route() {
    assert_eq!(models_url("http://chat"), "http://chat/models");
}

#[test]
fn models_url_preserves_ipv6_and_explicit_port() {
    assert_eq!(
        models_url("http://[::1]:8787/api/v1/chat?format=json"),
        "http://[::1]:8787/models?format=json"
    );
}

#[test]
fn models_url_preserves_escaped_tenant_prefix() {
    assert_eq!(
        models_url("https://example.invalid:8443/org%2Fname/v1/chat/completions"),
        "https://example.invalid:8443/org%2Fname/v1/models"
    );
}

#[test]
fn rolling_guard_uses_only_the_five_most_recent_samples() {
    let mut health = health::Window::default();
    assert_eq!(health.snapshot().guard, 65536);
    for n in [100, 101, 100] {
        health.record(n);
    }
    assert_eq!(health.snapshot().guard, 65536);
    health.record(100);
    assert_eq!(health.snapshot().guard, 201);
    health.record(100);
    health.record(200);
    assert_eq!(health.snapshot().guard, 241);
    for _ in 0..5 {
        health.record(40000);
    }
    assert_eq!(health.snapshot().guard, 65536);
}

#[test]
fn reads_endian_bom_files_without_changing_text_or_milliseconds() {
    let sample = "1\n00:00:00,123 --> 00:00:09,000\n示例😃";
    let bytes = format!("\u{feff}{sample}");
    let cases = [
        bytes
            .encode_utf16()
            .flat_map(u16::to_le_bytes)
            .collect::<Vec<u8>>(),
        bytes.encode_utf16().flat_map(u16::to_be_bytes).collect(),
        bytes
            .chars()
            .flat_map(|c| (c as u32).to_be_bytes())
            .collect(),
        bytes
            .chars()
            .flat_map(|c| (c as u32).to_le_bytes())
            .collect(),
    ];
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path().join("fixture.srt");
    for data in cases {
        fs::write(&p, data).unwrap();
        let cues = read(&p).unwrap();
        assert_eq!(cues, parse(sample).unwrap());
        assert_eq!(json!(cues)[0]["Start"], "00:00:00.1230000");
    }
}

fn bad_timestamp(t: &str) -> String {
    parse(&format!("1\n{t} --> 00:00:01,000\ntext"))
        .unwrap_err()
        .to_string()
}

#[test]
fn missing_milliseconds_report_format() {
    assert_eq!(
        bad_timestamp("00:00:00,00"),
        "Input string was not in a correct format."
    );
}
#[test]
fn bad_separator_reports_format() {
    assert_eq!(
        bad_timestamp("00:00-00,001"),
        "Input string was not in a correct format."
    );
}
#[test]
fn unicode_digit_reports_format() {
    assert_eq!(
        bad_timestamp("00:00:00,00１"),
        "Input string was not in a correct format."
    );
}
#[test]
fn trailing_characters_preserve_normalized_input() {
    assert_eq!(
        bad_timestamp("00:00:00,0001"),
        "String '00:00:00.0001' was not recognized as a valid TimeSpan."
    );
}
#[test]
fn out_of_range_hours_report_normalized_timestamp() {
    assert_eq!(bad_timestamp("24:00:00,001"),"The TimeSpan string '24:00:00.001' could not be parsed because at least one of the numeric components is out of range or contains too many digits.");
}
#[test]
fn out_of_range_minutes_report_normalized_timestamp() {
    assert!(bad_timestamp("00:61:00,999").contains("'00:61:00.999'"));
}
#[test]
fn out_of_range_seconds_keep_zero_precision() {
    assert!(bad_timestamp("00:00:60.000").contains("'00:00:60.000'"));
}

#[test]
fn group_labels_extend_beyond_single_letters() {
    assert_eq!(symbols(1..=3), "abc");
    assert_eq!(symbols(26..=28), "zaaab");
    assert_eq!(symbols(std::iter::empty()), "-");
}

fn check_numbered_replies(indices: &[i32], starts: &[i64], prompt_order: &[usize]) {
    let cues: Vec<_> = indices
        .iter()
        .enumerate()
        .map(|(i, &index)| Cue {
            index,
            start: starts[i],
            end: starts[i] + 300 + i as i64,
            lines: vec![format!("line-{i}")],
        })
        .collect();
    let unit = &units(&cues, indices.len(), 1)[0];
    let prompt = unit.guide();
    let sent: Vec<_> = prompt
        .lines()
        .filter_map(|line| line.trim().split_once('\t'))
        .collect();
    let mut replies = Vec::new();
    for (slot, &i) in prompt_order.iter().enumerate() {
        assert_eq!(sent[slot].0, format!("[{}]", slot + 1));
        assert_eq!(sent[slot].1, format!("line-{i}"));
        replies.push(format!("translated-{}", sent[slot].1));
    }
    let result = unit.rebuild(replies).unwrap();
    for (i, (cue, original)) in result.iter().zip(cues).enumerate() {
        assert_eq!(
            (cue.index, cue.start, cue.end),
            (original.index, original.start, original.end)
        );
        assert_eq!(cue.lines, [format!("translated-line-{i}")]);
    }
}

#[test]
fn numbered_replies_preserve_reversed_cue_times() {
    check_numbered_replies(&[2, 1], &[1000, 2000], &[1, 0]);
}

#[test]
fn numbered_replies_undo_three_way_permutation() {
    check_numbered_replies(&[30, 10, 20], &[100, 200, 300], &[1, 2, 0]);
}

#[test]
fn numbered_replies_are_stable_for_tied_indices_and_times() {
    check_numbered_replies(&[7, 4, 4, 7], &[50, 50, 50, 70], &[1, 2, 0, 3]);
}
