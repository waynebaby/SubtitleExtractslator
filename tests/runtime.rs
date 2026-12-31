use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    process::{Command, Stdio},
};

fn cli() -> Command {
    let mut c = Command::new(env!("CARGO_BIN_EXE_subtitle-extractslator"));
    c.env("SUBTITLEEXTRACTSLATOR_CLI_LOG", "false");
    c
}
fn run(args: &str) -> String {
    let o = cli().args(args.split_whitespace()).output().unwrap();
    assert!(o.status.success(), "{o:?}");
    String::from_utf8(o.stdout).unwrap()
}
#[test]
fn exact_version_and_precedence() {
    let expected = option_env!("SUBTITLE_PACKAGE_VERSION").unwrap_or(env!("CARGO_PKG_VERSION"));
    for args in [
        "--version",
        "--mode cli --version",
        "--VERSION",
        "--version --quiet",
    ] {
        assert_eq!(run(args).trim(), expected);
    }
    assert_eq!(run("--help --capabilities"), run("unknown"));
    assert!(run("--guide --version").contains("SubtitleExtractslator Guide"));
    let j: Value = serde_json::from_str(&run(
        "probe --input samples/demo.en.srt --lang zh --capabilities",
    ))
    .unwrap();
    assert_eq!(j["Tracks"][0]["Language"], "en");
}
#[test]
fn invalid_args_and_snapshot_redaction() {
    let dir = tempfile::tempdir().unwrap();
    for (args, why) in [
        ("translate --llm-retry-count 0", "greater than 0"),
        ("probe --lang en", "Missing required argument --input"),
        ("translate --llm-retry-count abc", "Invalid integer"),
        ("subtitle auth acquire", "login|aquire|status|clear"),
        ("guide --env abc", "Invalid env override"),
    ] {
        let o = cli()
            .env("SUBTITLEEXTRACTSLATOR_TEMPDIR", dir.path())
            .args(args.split_whitespace())
            .args(["--password", "dummy-secret"])
            .output()
            .unwrap();
        assert_eq!(o.status.code(), Some(1));
        assert!(o.stdout.is_empty());
        let err = String::from_utf8(o.stderr).unwrap();
        assert!(err.contains(why), "{err}");
        let path = err.split("Detailed error log: ").nth(1).unwrap().trim();
        assert!(!fs::read_to_string(path).unwrap().contains("dummy-secret"));
    }
}
#[test]
fn batch_keeps_failed_items_and_reserves_names() {
    let dir = tempfile::tempdir().unwrap();
    let list = dir.path().join("test list");
    fs::write(&list, "\u{feff}# ignore\r\na.mov\n\nA.mp4\na.mov\n").unwrap();
    let o = cli()
        .args(["translate-batch", "--input-list"])
        .arg(list)
        .args(["--lang", "zh", "--output-dir"])
        .arg(dir.path())
        .output()
        .unwrap();
    assert!(o.status.success());
    let v: Value = serde_json::from_slice(&o.stdout).unwrap();
    assert_eq!(v["Failed"], 3);
    for (i, name) in ["a.zh.srt", "A.2.zh.srt", "a.3.zh.srt"].iter().enumerate() {
        let row = &v["Items"][i];
        assert_eq!(row["OutputPath"], json!(dir.path().join(name)));
        assert_eq!(row["Success"], false);
        assert!(row["Error"].as_str().unwrap().contains("*.srt"));
    }
}
fn rpc(method: &str, params: Value) -> Value {
    let mut p = cli()
        .args(["--mode", "mcp", "--version"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    writeln!(
        p.stdin.take().unwrap(),
        "{}",
        json!({"jsonrpc":"2.0","id":1,"method":method,"params":params})
    )
    .unwrap();
    let o = p.wait_with_output().unwrap();
    assert!(o.status.success());
    serde_json::from_slice(&o.stdout).unwrap()
}
#[test]
fn metadata_agrees_with_wire_schemas() {
    let s = run("--capabilities");
    assert_eq!(s.lines().count(), 1);
    let caps: Value = serde_json::from_str(&s).unwrap();
    assert_eq!(caps["modes"], json!(["cli", "mcp"]));
    assert!(caps["commands"]
        .as_array()
        .unwrap()
        .contains(&json!("translate-batch")));
    let init = rpc(
        "initialize",
        json!({"protocolVersion":"2025-06-18","capabilities":{}}),
    );
    for k in ["name", "version"] {
        assert_eq!(init["result"]["serverInfo"][k], caps[k]);
    }
    let list = rpc("tools/list", json!({}));
    let tools = list["result"]["tools"].as_array().unwrap();
    assert_eq!(tools.len(), 7);
    for name in caps["mcpTools"].as_array().unwrap() {
        let p = &tools.iter().find(|t| t["name"] == *name).unwrap()["inputSchema"]["properties"];
        assert!(p.is_object() && p.get("mcpServer").is_none());
        if name == "translate" {
            assert!(p.get("cuesPerGroup").is_some())
        }
        if name == "ffmpeg_set_bin_dir" {
            assert!(p.get("persistToMcpConfig").is_some())
        }
    }
}
#[test]
fn wire_success_and_errors() {
    let call = |name: &str, a: Value| rpc("tools/call", json!({"name":name,"arguments":a}));
    let body = |v: Value| {
        serde_json::from_str::<Value>(v["result"]["content"][0]["text"].as_str().unwrap()).unwrap()
    };
    let v = body(call(
        "probe",
        json!({"input":"samples/demo.en.srt","lang":"zh"}),
    ));
    assert_eq!(v["data"]["tracks"][0]["language"], "en");
    assert!(v.get("error").is_none());
    let v = body(call(
        "extract",
        json!({"input":"missing.mkv","output":"none"}),
    ));
    assert_eq!(v["error"]["code"], "tool_execution_failed");
    assert!(v.get("data").is_none());
    assert_eq!(call("extract", json!({}))["result"]["isError"], true);
    assert_eq!(call("unknown", json!({}))["error"]["code"], -32602);
    for n in [Value::Null, json!(0), json!(i32::MAX)] {
        let v = body(call(
            "translate",
            json!({"input":"none","output":"none","lang":"zh","bodySize":n}),
        ));
        assert_eq!(v["ok"], false);
    }
}

fn invocation(key: &str, value: Value) -> Value {
    rpc("tools/call",json!({"name":"translate","arguments":{"input":"unsupported","lang":"zh","output":"none",key:value}}))["result"].clone()
}
#[test]
fn quoted_integer_boundaries() {
    for (k, s) in [
        ("cuesPerGroup", "2"),
        ("bodySize", "-2147483648"),
        ("llmRetryCount", "2147483647"),
    ] {
        assert!(invocation(k, json!(s)).get("isError").is_none());
    }
}
#[test]
fn oversized_integer_is_an_invocation_error() {
    for n in [json!("2147483648"), json!(-2147483649i64)] {
        assert_eq!(invocation("bodySize", n)["isError"], true);
    }
}
#[test]
fn non_integer_is_an_invocation_error() {
    for n in [json!("2.5"), json!("1d"), json!(false)] {
        assert_eq!(invocation("cuesPerGroup", n)["isError"], true);
    }
}
#[test]
fn explicit_null_probe_language_is_omitted() {
    let v = rpc(
        "tools/call",
        json!({"name":"probe","arguments":{"input":"samples/demo.en.srt","lang":null}}),
    );
    let b: Value =
        serde_json::from_str(v["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(b["ok"], true);
    assert!(b["data"].get("targetLanguage").is_none());
}
#[test]
fn empty_probe_language_is_retained() {
    let v = rpc(
        "tools/call",
        json!({"name":"probe","arguments":{"input":"samples/demo.en.srt","lang":""}}),
    );
    let b: Value =
        serde_json::from_str(v["result"]["content"][0]["text"].as_str().unwrap()).unwrap();
    assert_eq!(b["data"]["targetLanguage"], "");
}
#[test]
fn missing_probe_language_is_invalid() {
    let v = rpc(
        "tools/call",
        json!({"name":"probe","arguments":{"input":"samples/demo.en.srt"}}),
    );
    assert_eq!(v["result"]["isError"], true);
}
