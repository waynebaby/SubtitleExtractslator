"""Exercise the public beta restore and two independent SO runs in CI."""
import json
import subprocess
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / ".github/skills/subtitle-extractslator"


def verify_mcp(loom, workflow, version):
    requests = [
        dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={},
             clientInfo=dict(name="subtitle-beta", version="1"))),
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
                                       output=str(state_file.with_suffix(".zh.srt")), mux_requested=False)))
    payload = dict(result=dict(evidence=str(evidence)), run_id=state["runId"],
                   input_extension=sample.suffix, mux_requested=False)
    assert set(params["requiredInputs"]) == set(payload)
    result_file = state_file.with_suffix(".result.json")
    result_file.write_text(json.dumps(dict(transition_id=wait["transitionId"], wait_id=wait["waitId"], payload=payload)))
    command = [loom, "skill", "resume", "--workflow-file", state_file,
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


def verify(root, restored=None):
    lock = json.loads((SKILL / "assets/so-workflow/so-package-lock.json").read_bytes())
    # Simulate an upgrade with both a cached managed apphost and an existing external file.
    legacy = lock["runtime_implementation_selection"]["legacy_sessions"]
    previous = root / "subtitle-extractslator--previous.json"
    previous_bytes = (SKILL / legacy["template"]).read_bytes()
    previous.write_bytes(previous_bytes)
    old_host = root / "cache/nuget/techne.loom.runtime.linux-x64/0.5.13/runtime/loom"
    old_host.parent.mkdir(parents=True)
    old_host.write_text("#!/bin/sh\nexit 99\n")
    old_host.chmod(0o700)
    if restored is None:
        restored = json.loads(subprocess.check_output([
            "node", SKILL / "assets/bootstrap/restore_runtime.cjs", "--cache-root", root / "cache"
        ], timeout=300))
    loom = restored["loom"]
    assert Path(loom).parent.parent.parent.name == "techne.loom.runtime.rust." + restored["rid"]
    info = json.loads(subprocess.check_output([loom, "--version"], timeout=10))
    assert info["implementation"] == "rust" and info["version"] == lock["resolved_version"], info
    assert restored["loom_version"] == info["version"]
    cli_version = subprocess.check_output([restored["cli"], "--version"], text=True, timeout=10).strip()
    assert cli_version == restored["cli_version"], (cli_version, restored["cli_version"])
    assert "Rust executable" in subprocess.check_output([restored["cli"], "--guide"], text=True, timeout=15)
    for binary in (loom, restored["cli"]):
        subprocess.run([binary, "--guide"], check=True, timeout=15, stdout=subprocess.DEVNULL)

    context = root / "context.json"
    context.write_text(json.dumps(dict(request_kind="single", mode="cli", target_language="zh")))
    run_ids = set()
    for i in range(2):
        state_file = root / f"subtitle-extractslator--{i}.json"
        result = subprocess.run([
            loom, "skill", "start", "--skill-root", SKILL, "--workflow-file", state_file,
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
    assert previous.read_bytes() == previous_bytes
    assert old_host.read_text() == "#!/bin/sh\nexit 99\n"
    print(f"Verified upgrade to public Rust Loom {info['version']} with CLI {restored['cli_version']}, two SO runs, resume, replay and MCP")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory))
