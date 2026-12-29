#!/usr/bin/env python3
"""CI-only Linux smoke test for a packaged or installed SubtitleExtractslator apphost."""

import asyncio
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile


NAME = "SubtitleExtractslator.Cli"
SAMPLE = Path(__file__).resolve().parents[1] / "samples/demo.en.srt"
TOOLS = {"probe", "subtitle_timing_check", "opensubtitles_search", "opensubtitles_download",
         "extract", "ffmpeg_set_bin_dir", "translate"}


def check(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def apphost(source, version, root):
    if source.suffix != ".nupkg":
        return source
    with zipfile.ZipFile(source) as package:
        nuspec, = [name for name in package.namelist() if name.endswith(".nuspec")]
        metadata = ET.fromstring(package.read(nuspec)).find("{*}metadata")
        package_id = metadata.findtext("{*}id")
        rid = package_id.removeprefix(NAME + ".")
        check(package_id == f"{NAME}.{rid}" and re.fullmatch(r"linux-(musl-)?(x64|arm64)", rid), package_id)
        check(metadata.findtext("{*}version") == version, f"{nuspec}: expected {version}")
        executable = root / NAME
        executable.write_bytes(package.read(f"tools/{rid}/{NAME}"))
        executable.chmod(0o700)
        return executable


async def verify_mcp(exe, options, version, media, subtitle, output):
    proc = await asyncio.create_subprocess_exec(exe, "--mode", "mcp", **options,
                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)

    async def rpc(method, params, request_id=None):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            request["id"] = request_id
        proc.stdin.write(json.dumps(request).encode() + b"\n")
        await proc.stdin.drain()
        while request_id is not None:
            line = await proc.stdout.readline()
            check(line, f"MCP stopped during {method} {params.get('name', '')}")
            response = json.loads(line)
            if "method" in response and "id" not in response:
                continue  # server notification
            check(response.get("id") == request_id and "result" in response, response)
            return response["result"]

    async def call(request_id, name, **arguments):
        result = await rpc("tools/call", {"name": name, "arguments": arguments}, request_id)
        check(not result.get("isError"), result)
        body = result.get("structuredContent") or json.loads(result["content"][0]["text"])
        if body["ok"] is False:
            check(name == "probe" and arguments["input"] == "missing.mkv", body)
            return body["error"]
        check(body["ok"] is True, body)
        return body["data"]

    try:
        hello = await rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "native-smoke", "version": "1.0"}}, 1)
        info = hello["serverInfo"]
        check(info["name"] == NAME and info["version"] == version, info)
        await rpc("notifications/initialized", {})
        tools = (await rpc("tools/list", {}, 2))["tools"]
        check({tool["name"] for tool in tools} == TOOLS, tools)
        probe = await call(3, "probe", input=media, lang="zh")
        check(probe["tracks"][0]["language"] == "eng" and probe["hasTargetLanguage"] is False, probe)
        timing = await call(4, "subtitle_timing_check", input=media, subtitle=str(subtitle))
        check(timing["subtitleCueCount"] == 2 and timing["isWithinThreshold"] is True, timing)
        error = await call(5, "probe", input="missing.mkv", lang="zh")
        check(error["code"] == "tool_execution_failed" and "missing.mkv" in error["message"], error)
        extracted = await call(6, "extract", input=media, output=str(output), prefer="en")
        check(extracted["strategy"] == "ffmpeg-extract" and output.read_bytes() == subtitle.read_bytes(), extracted)
        proc.stdin.close()
        check(await proc.wait() == 0, f"MCP exited with {proc.returncode}")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def verify(source, version, root):
    exe = apphost(source, version, root)
    home = str(root)
    env = {"HOME": home, "TMPDIR": home, "XDG_DATA_HOME": home, "XDG_CONFIG_HOME": home,
           "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin", "FFMPEG_BIN_DIR": home,
           "SUBTITLEEXTRACTSLATOR_CLI_LOG": "false", "SUBTITLEEXTRACTSLATOR_MCP_LOG": "false"}
    options = {"cwd": root, "env": env}

    def run(*args):
        return subprocess.check_output(args, **options, text=True, timeout=25, stdin=subprocess.DEVNULL)

    reported = run(exe, "--version")
    check(reported == version + "\n", f"Expected {version}, got {reported[:80]!r}")
    caps = json.loads(run(exe, "--capabilities"))
    check(caps["name"] == NAME and caps["version"] == version and set(caps["mcpTools"]) == TOOLS, caps)
    check(set(caps["modes"]) == {"cli", "mcp"} and {"probe", "extract", "translate"} <= set(caps["commands"]), caps)
    check("SubtitleExtractslator Guide" in run(exe, "--guide"), "CLI guide unavailable")
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        check(path, f"{tool} required for native smoke")
        (root / tool).symlink_to(Path(path).resolve())
    media = str(root / "demo.mkv")
    run(root / "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:r=2:d=8", "-i", SAMPLE,
        "-map", "0:v:0", "-map", "1:s:0", "-c:v", "mpeg4", "-c:s", "srt", "-metadata:s:s:0", "language=eng", media)
    probe = json.loads(run(exe, "--mode", "cli", "probe", "--input", media, "--lang", "zh"))
    check(probe["Tracks"][0]["Language"] == "eng" and probe["HasTargetLanguage"] is False, probe)
    subtitle = root / "cli.srt"
    extracted = json.loads(run(exe, "--mode", "cli", "extract", "--input", media, "--out", subtitle, "--prefer", "en"))
    check(extracted["Strategy"] == "ffmpeg-extract" and
          subtitle.read_text(encoding="utf-8-sig").strip() == SAMPLE.read_text(encoding="utf-8-sig").strip(), extracted)
    print(f"{NAME} {version} CLI passed, testing MCP", flush=True)
    asyncio.run(asyncio.wait_for(verify_mcp(exe, options, version, media, subtitle, root / "mcp.srt"), 60))
    print(f"{NAME} {version} MCP passed: handshake, seven tools, probe, timing, failure and extraction")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: verify_native_beta.py <linux.nupkg|executable> <exact-version>")
    with tempfile.TemporaryDirectory(prefix="native-smoke-") as directory:
        verify(Path(sys.argv[1]).resolve(), sys.argv[2], Path(directory))
