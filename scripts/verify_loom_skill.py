"""Exercise the public subtitle restore with stable Rust Loom and two independent SO runs in CI."""
import json
import subprocess
import tempfile
import threading
from http.server import ThreadingHTTPServer

from verify_media_samples import LocalModel, cues, exercise, translation
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / ".github/skills/subtitle-extractslator"


def verify_mcp(loom, workflow, version):
    requests = [
        dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={},
             clientInfo=dict(name="subtitle-restore", version="1"))),
        dict(method="notifications/initialized"),
        dict(id=2, method="tools/list"),
        dict(id=3, method="tools/call", params=dict(name="so_inspect_workflow_fragment",
             arguments=dict(operation_id="inspect-binding", workflow_file=str(workflow), json_pointer="/runtimeBinding"))),
    ]
    data = "".join(json.dumps(dict(jsonrpc="2.0", **r)) + "\n" for r in requests)
    lines = subprocess.check_output([loom, "skill", "mcp", "stdio"], input=data, text=True, timeout=20)
    replies = {r["id"]: r["result"] for r in map(json.loads, lines.splitlines())}
    assert replies[1]["serverInfo"]["version"] == version
    tools = {tool["name"] for tool in replies[2]["tools"]}
    assert {"so_compile_workflow", "so_run_workflow", "so_resume_workflow"} <= tools
    assert json.loads(replies[3]["content"][0]["text"]) == "rust-so"


def verify_resume(loom, state_file, state):
    """Submit a real fixture, then replay the identical operation without a second write."""
    sample = SKILL.parents[2] / "samples/demo.en.srt"
    assert sample.is_file()
    group, = state["activeWaitGroups"]
    wait, = group["entries"]
    assert not group.get("completed") and not wait.get("completed")
    assert wait["transitionId"] == "transition.normalize_request" and wait["waitId"]
    node = state["nodes"][wait["transitionId"]]
    params = node["command"]["parameters"]
    assert node["outputPath"] == "normalized_request" and params["resumeOutputKey"] == "result"
    evidence = state_file.with_suffix(".normalized.json")
    evidence.write_text(json.dumps(dict(input=str(sample), target_language="zh", run_id=state["runId"],
                                       output=str(state_file.with_suffix(".fixture") / "translated.srt"), mux_requested=False)))
    payload = dict(result=dict(evidence=str(evidence)), run_id=state["runId"],
                   input_extension=sample.suffix, mux_requested=False)
    assert set(params["requiredInputs"]) == set(payload)
    result_file = state_file.with_suffix(".result.json")
    result_file.write_text(json.dumps(dict(transition_id=wait["transitionId"], wait_id=wait["waitId"], payload=payload)))
    command = [loom, "--no-compat-hint", "skill", "resume", "--workflow-file", state_file,
               "--result-file", result_file, "--operation-id", "normalize-" + state["runId"]]
    for replay in (False, True):
        before = state_file.read_bytes()
        result = subprocess.run(command, capture_output=True, text=True, timeout=20)
        assert result.returncode == 3, (result.stdout, result.stderr)
        after = state_file.read_bytes()
        updated = json.loads(after)
        assert updated["status"] == "waitingExternal"
        for key in ("runId", "caseId", "instanceId", "runtimeVersion", "runtimeBinding"):
            assert updated[key] == state[key], key
        assert updated["context"]["normalized_request"] == payload["result"]
        assert updated["context"]["mux_requested"] is False
        assert updated["activeWaitGroups"][0]["entries"][0]["waitId"] != wait["waitId"]
        if replay:
            assert after == before, "replaying a normalization must leave the workflow unchanged"
    verify_mcp(loom, state_file, state["runtimeVersion"])


def finish_translation(loom, state_file, cli, skill):
    """Complete a sample SRT through the public SO waits using the restored binary."""
    sample = SKILL.parents[2] / "samples/demo.en.srt"
    work = state_file.with_suffix(".fixture")
    work.mkdir()
    output = work / "translated.srt"
    steps = ["ensure_cli_runtime", "read_localpaths", "group_translation_input",
             "update_translation_memory", "model_translate", "merge_translation", "emit_single_summary"]
    run_id = json.loads(state_file.read_bytes())["runId"]
    rows = cues(sample)
    for step in steps:
        current = json.loads(state_file.read_bytes())
        assert current["runId"] == run_id and current["status"] == "waitingExternal"
        group, = current["activeWaitGroups"]
        wait, = group["entries"]
        assert wait["transitionId"] == "transition." + step
        evidence = work / (step + ".json")
        record = dict(step=step, runId=run_id, sample=sample.name, cueCount=len(rows))
        payload = dict(result=dict(evidence=str(evidence)))
        if step == "ensure_cli_runtime":
            record["cli"] = str(cli)
            record["capabilities"] = json.loads(subprocess.check_output([cli, "--capabilities"], timeout=10))
        elif step == "read_localpaths":
            record["localPaths"] = str((skill / "references/localpaths.md").resolve(strict=True))
        elif step == "group_translation_input":
            record["indices"] = [row[0] for row in rows]
        elif step == "update_translation_memory":
            record["priorGroups"] = []  # first and only group of the isolated sample
        elif step == "model_translate":
            assert not output.exists()
            with ThreadingHTTPServer(("127.0.0.1", 0), LocalModel) as model:
                worker = threading.Thread(target=model.serve_forever, daemon=True)
                worker.start()
                try:
                    record["fixture"] = exercise(Path(cli), sample, model, work)
                finally:
                    model.shutdown()
                    worker.join()
        elif step == "merge_translation":
            assert cues(output) == [(i, stamp, translation(text)) for i, stamp, text in rows]
            record["output"] = str(output)
            payload = dict(result=str(output), single_result=dict(evidence=str(evidence)))
        elif step == "emit_single_summary":
            assert current["context"]["final_subtitle_path"] == str(output)
            assert Path(current["context"]["single_result"]["evidence"]).is_file()
            record["output"] = str(output)
            payload = dict(result=str(evidence))
        evidence.write_text(json.dumps(record))
        envelope = dict(transition_id=wait["transitionId"], wait_id=wait["waitId"], payload=payload)
        if group.get("correlationKey") is not None:
            envelope["correlation_key"] = group["correlationKey"]
        result = work / (step + ".result.json")
        result.write_text(json.dumps(envelope))
        resume = subprocess.run([loom, "--no-compat-hint", "skill", "resume", "--workflow-file", state_file,
                                 "--result-file", result, "--operation-id", step + "-" + run_id],
                                capture_output=True, text=True, timeout=25)
        assert resume.returncode == (0 if step == steps[-1] else 3), (step, resume.stdout, resume.stderr)
    done = json.loads(state_file.read_bytes())
    assert done["runId"] == run_id and done["status"] == "succeeded"
    assert done["currentNodeId"] == done["endNodeId"] and Path(done["context"]["run_summary_path"]).is_file()
    print("Restored Rust subtitle CLI and stable SO finished sample translation with a loopback provider")


def verify(root, restored=None, skill=SKILL):
    lock = json.loads((skill / "assets/so-workflow/so-package-lock.json").read_bytes())
    # Simulate an upgrade with both a cached managed apphost and an existing external file.
    legacy = lock["runtime_implementation_selection"]["legacy_sessions"]
    previous = root / "subtitle-extractslator--previous.json"
    previous_bytes = (skill / legacy["template"]).read_bytes()
    previous.write_bytes(previous_bytes)
    old_host = root / "cache/nuget/techne.loom.runtime.linux-x64/0.5.13/runtime/loom"
    old_host.parent.mkdir(parents=True)
    old_host.write_text("#!/bin/sh\nexit 99\n")
    old_host.chmod(0o700)
    if restored is None:
        restored = json.loads(subprocess.check_output([
            "node", skill / "assets/bootstrap/restore_runtime.cjs", "--cache-root", root / "cache"
        ], timeout=300))
    loom = restored["loom"]
    assert Path(loom).parent.parent.parent.name == "techne.loom.runtime.rust." + restored["rid"]
    info = json.loads(subprocess.check_output([loom, "--no-compat-hint", "--version"], timeout=10))
    assert info["implementation"] == "rust" and info["version"] == lock["resolved_version"], info
    assert restored["loom_version"] == info["version"]
    cli_version = subprocess.check_output([restored["cli"], "--version"], text=True, timeout=10).strip()
    assert cli_version == restored["cli_version"], (cli_version, restored["cli_version"])
    assert "Rust executable" in subprocess.check_output([restored["cli"], "--guide"], text=True, timeout=15)
    assert lock["channel"] == "stable" and "-" not in info["version"] and info["lua"] == "5.4"
    guide = json.loads(subprocess.check_output([loom, "--no-compat-hint", "--guide"], timeout=15))
    assert guide["implementation"] == "rust" and guide["version"] == info["version"]
    docs = Path(guide["docs_root"])
    assert docs.is_absolute() and docs.resolve() == Path(loom).parent / "docs/en"
    for field in ("guide_path", "contract_index_path", "builder_template_path"):
        asset = Path(guide[field])
        assert asset.is_absolute() and asset.resolve().is_relative_to(docs) and asset.is_file()
    caps = json.loads(subprocess.check_output([loom, "--no-compat-hint", "--capabilities"], timeout=15))
    assert {"start", "compile", "resume", "mcp stdio"} <= set(caps["capabilities"]["skill"])

    context = root / "context.json"
    context.write_text(json.dumps(dict(request_kind="single", mode="cli", target_language="zh")))
    run_ids = set()
    for i in range(2):
        state_file = root / f"subtitle-extractslator--{i}.json"
        result = subprocess.run([
            loom, "--no-compat-hint", "skill", "start", "--skill-root", skill, "--workflow-file", state_file,
            "--context-file", context, "--operation-id", "start"
        ], capture_output=True, text=True, timeout=20)
        assert result.returncode == 3, (result.stdout, result.stderr)
        opening, data, closing = result.stdout.strip().splitlines()
        assert (opening, closing) == ("<so_property>", "</so_property>")
        frame = json.loads(data)
        state = json.loads(state_file.read_bytes())
        assert frame["type"] == "boundary" and frame["payload"]["can_resume"]
        assert state["status"] == "waitingExternal"
        assert state["activeWaitGroups"][0]["entries"][0]["transitionId"] == "transition.normalize_request"
        assert state["runtimeVersion"] == info["version"] and state["runtimeBinding"] == "rust-so"
        run_id = state["runId"]
        assert run_id and not run_id.startswith("template:") and run_id == frame["payload"]["run_id"]
        assert run_id not in run_ids
        run_ids.add(run_id)
        verify_mcp(loom, state_file, info["version"])
        verify_resume(loom, state_file, state)
        if i == 0:
            finish_translation(loom, state_file, restored['cli'], skill)
    assert previous.read_bytes() == previous_bytes
    assert old_host.read_text() == "#!/bin/sh\nexit 99\n"
    print(f"Verified upgrade to public Rust Loom {info['version']} with CLI {restored['cli_version']}, two SO runs, resume, replay and MCP")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory))
