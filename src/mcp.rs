use crate::{log, media, opensub, snapshot, timestamp, workflow, NAME, VERSION};
use anyhow::{anyhow, bail, ensure, Result};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    fs,
    io::{self, BufRead, Write},
    path::absolute,
    process::ExitCode,
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        mpsc, LazyLock, Mutex,
    },
    time::Duration,
};

// Only the reader consumes stdin. A translation can request several samples
// concurrently. Route replies by id, never by arrival order.
type Replies = HashMap<u64, mpsc::Sender<Value>>;
static SAMPLING: AtomicBool = AtomicBool::new(false);
static PENDING: LazyLock<Mutex<Option<Replies>>> =
    LazyLock::new(|| Mutex::new(Some(HashMap::new())));
static TOOLS: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("tools.json")).unwrap());
fn send(value: Value) -> io::Result<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")?;
    out.flush()
}
pub fn sample(params: Value) -> Result<String> {
    ensure!(
        SAMPLING.load(Ordering::Relaxed),
        "Client does not support sampling."
    );
    static NEXT: AtomicU64 = AtomicU64::new(1);
    let id = NEXT.fetch_add(1, Ordering::Relaxed);
    let (tx, rx) = mpsc::channel();
    PENDING
        .lock()
        .unwrap()
        .as_mut()
        .ok_or_else(|| anyhow!("MCP client disconnected."))?
        .insert(id, tx);
    let response =
        send(json!({"jsonrpc":"2.0","id":id,"method":"sampling/createMessage","params":params}))
            .map_err(anyhow::Error::from)
            .and_then(|_| Ok(rx.recv_timeout(Duration::from_secs(300))?));
    if let Some(p) = PENDING.lock().unwrap().as_mut() {
        p.remove(&id);
    }
    let v = response?;
    if let Some(error) = v.get("error") {
        bail!(
            "{}",
            error["message"]
                .as_str()
                .unwrap_or("Sampling request failed.")
        );
    }
    let content = &v["result"]["content"];
    let blocks = content
        .as_array()
        .map_or_else(|| std::slice::from_ref(content), Vec::as_slice);
    Ok(blocks
        .iter()
        .filter(|b| b["type"] == "text")
        .filter_map(|b| b["text"].as_str())
        .filter(|text| !text.trim().is_empty())
        .collect::<Vec<_>>()
        .join("\n"))
}
pub fn serve() -> ExitCode {
    log("mcp", "Connection state: Starting (server bootstrap)");
    let (tx, rx) = mpsc::channel::<Value>();
    let worker = std::thread::spawn(move || {
        for req in rx {
            let reply = handle(&req);
            if send(reply).is_err() {
                break;
            }
        }
    });
    log("mcp", "Connection state: Starting (stdio transport ready)");
    for line in io::stdin().lock().lines().map_while(Result::ok) {
        if line.trim().is_empty() {
            continue;
        }
        let Ok(req) = serde_json::from_str::<Value>(&line) else {
            let _ = send(error(&Value::Null, -32700, "Parse error"));
            continue;
        };
        if !req.is_object() || req["jsonrpc"] != "2.0" {
            let _ = send(error(&req["id"], -32600, "Invalid Request"));
            continue;
        }
        if req.get("id").is_none() {
            continue;
        }
        if req.get("method").is_none() {
            if let Some(id) = req["id"].as_u64() {
                if let Some(waiter) = PENDING.lock().unwrap().as_mut().and_then(|p| p.remove(&id)) {
                    let _ = waiter.send(req);
                }
            }
        } else if req["method"] == "ping" {
            let _ = send(handle(&req));
        } else if tx.send(req).is_err() {
            break;
        }
    }
    drop(tx);
    PENDING.lock().unwrap().take();
    if worker.join().is_ok() {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}
fn error(id: &Value, code: i32, msg: &str) -> Value {
    json!({"jsonrpc":"2.0","id":id,"error":{"code":code,"message":msg}})
}
fn handle(req: &Value) -> Value {
    let id = &req["id"];
    let p = &req["params"];
    let v = match req["method"].as_str().unwrap_or_default() {
        "initialize" => {
            SAMPLING.store(p["capabilities"]["sampling"].is_object(), Ordering::Relaxed);
            let protocol = p["protocolVersion"]
                .as_str()
                .filter(|v| {
                    matches!(
                        *v,
                        "2024-11-05" | "2025-03-26" | "2025-06-18" | "2025-11-25"
                    )
                })
                .unwrap_or("2025-11-25");
            json!({"protocolVersion":protocol,"capabilities":{"logging":{},"tools":{"listChanged":true}},"serverInfo":{"name":NAME,"version":VERSION}})
        }
        "ping" | "logging/setLevel" => json!({}),
        "tools/list" => json!({"tools":*TOOLS}),
        "tools/call" => {
            let name = p["name"].as_str().unwrap_or_default();
            let Some(tool) = TOOLS.as_array().unwrap().iter().find(|t| t["name"] == name) else {
                return error(id, -32602, &format!("Unknown tool: '{name}'"));
            };
            let a = &p["arguments"];
            if !valid(name, &tool["inputSchema"], a) {
                json!({"isError":true,"content":[{"type":"text","text":format!("An error occurred invoking '{name}'.")}]})
            } else {
                let body = match call(name, a) {
                    Ok(data) => {
                        log("mcp-tool", &format!("{name} completed. ok=true."));
                        json!({"ok":true,"data":wire(data)})
                    }
                    Err(e) => {
                        let mut detail = json!({"code":"tool_execution_failed","message":e.to_string(),"timeUtc":timestamp()});
                        if let Some(path) = snapshot("mcp-tool-error", name, &e.to_string()) {
                            detail["snapshotPath"] = json!(path);
                        }
                        if let Some(auth) = e.downcast_ref::<opensub::AuthError>() {
                            detail["code"] = json!(auth.code);
                            detail["message"] = json!(format!(
                                "OpenSubtitles authentication is required. Reason: {}",
                                auth.message
                            ));
                            detail["guidance"] = json!("Run subtitle auth login and retry.");
                        }
                        log("mcp-tool", &format!("{name} failed. {e}"));
                        json!({"ok":false,"error":detail})
                    }
                };
                json!({"content":[{"type":"text","text":body.to_string()}]})
            }
        }
        method => return error(id, -32601, &format!("Method '{method}' is not available.")),
    };
    json!({"jsonrpc":"2.0","id":id,"result":v})
}
fn integer(v: &Value) -> Option<i32> {
    match v {
        Value::String(s) => s.parse().ok(),
        _ => i32::try_from(v.as_i64()?).ok(),
    }
}
fn valid(name: &str, schema: &Value, a: &Value) -> bool {
    schema["required"]
        .as_array()
        .unwrap()
        .iter()
        .all(|key| a.get(key.as_str().unwrap()).is_some())
        && schema["properties"]
            .as_object()
            .unwrap()
            .iter()
            .all(|(key, s)| {
                let Some(v) = a.get(key) else { return true };
                let t = &s["type"];
                if v.is_null() {
                    return (name == "probe" && key == "lang")
                        || t.as_array()
                            .is_some_and(|ts| ts.iter().any(|t| t == "null"));
                }
                match t.as_str().or_else(|| t[0].as_str()) {
                    Some("boolean") => v.is_boolean(),
                    Some("integer") => integer(v).is_some(),
                    _ => v.is_string(),
                }
            })
}
fn wire(v: Value) -> Value {
    match v {
        Value::Object(map) => Value::Object(
            map.into_iter()
                .filter(|(_, v)| !v.is_null())
                .map(|(mut k, v)| {
                    if let Some(c) = k.get_mut(..1) {
                        c.make_ascii_lowercase();
                    }
                    (k, wire(v))
                })
                .collect(),
        ),
        Value::Array(items) => Value::Array(items.into_iter().map(wire).collect()),
        _ => v,
    }
}
fn call(name: &str, a: &Value) -> Result<Value> {
    let s = |key: &str| a[key].as_str().unwrap_or_default();
    let n = |key: &str| integer(&a[key]);
    let ep = a["opensubtitlesEndpoint"].as_str();
    let ua = a["opensubtitlesUserAgent"].as_str();
    match name {
        "probe" => {
            let mut result = media::probe(s("input"), s("lang"))?;
            if a["lang"].is_null() {
                result["TargetLanguage"] = Value::Null;
            }
            Ok(result)
        }
        "subtitle_timing_check" => media::timing(s("input"), s("subtitle")),
        "opensubtitles_search" => opensub::search(
            s("input"),
            s("lang"),
            s("searchQueryPrimary"),
            s("searchQueryNormalized"),
            ep,
            ua,
        ),
        "opensubtitles_download" => {
            opensub::download("", "", s("output"), None, Some(s("fileId")), ep, ua)
        }
        "extract" => media::extract(
            s("input"),
            s("output"),
            a["prefer"].as_str().unwrap_or("en"),
        ),
        "translate" => workflow::translate(
            s("input"),
            s("lang"),
            s("output"),
            n("cuesPerGroup"),
            n("bodySize"),
            n("llmRetryCount"),
        ),
        "ffmpeg_set_bin_dir" => configure(a),
        _ => bail!("Unknown tool: '{name}'"),
    }
}
fn configure(a: &Value) -> Result<Value> {
    let dir = a["binDir"].as_str().unwrap().trim();
    media::configure(dir)?;
    let dir = absolute(dir)?;
    let persist = a["persistToMcpConfig"].as_bool().unwrap_or(true);
    let mut update = Value::Null;
    if persist {
        let setting = |key: &str| a[key].as_str().map(str::trim).filter(|s| !s.is_empty());
        let path = absolute(setting("mcpConfigPath").unwrap_or(".vscode/mcp.json"))?;
        let server = setting("mcpServerName").unwrap_or("subtitle-extractslator");
        let mut root = json!({});
        if path.is_file() {
            let content = fs::read_to_string(&path)?;
            let data = content.trim_start_matches('\u{feff}').trim();
            if !data.is_empty() {
                root = serde_json::from_str(data)
                    .map_err(|_| anyhow!("MCP config is not valid JSON: {}", path.display()))?;
            }
            ensure!(
                root.is_object(),
                "MCP config root must be a JSON object: {}",
                path.display()
            );
        }
        let mut node = &mut root;
        for k in ["servers", server, "env"] {
            if !node[k].is_object() {
                node[k] = json!({});
            }
            node = &mut node[k];
        }
        node["FFMPEG_BIN_DIR"] = json!(dir);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        fs::write(
            &path,
            format!("\u{feff}{}", serde_json::to_string_pretty(&root)?),
        )?;
        update = json!({"ConfigPath":path,"ServerName":server,"FfmpegBinDir":dir,"EnvKey":"FFMPEG_BIN_DIR"});
    }
    Ok(
        json!({"FfmpegBinDir":dir,"AppliedToCurrentProcess":true,"PersistedToMcpConfig":persist,"McpConfigUpdate":update}),
    )
}
