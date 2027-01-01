"""Build on the matching native runner and pack only the verified Rust executable."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    f"{os_name}-{arch}": f"{cpu}-{abi}"
    for os_name, abi in (("win", "pc-windows-msvc"), ("osx", "apple-darwin"),
                         ("linux", "unknown-linux-gnu"), ("linux-musl", "unknown-linux-musl"))
    for arch, cpu in (("x64", "x86_64"), ("arm64", "aarch64"))
}
NAME = "SubtitleExtractslator.Cli"


def digest(data):
    return base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")


def manifest(rid, version, data):
    return dict(package_id=f"{NAME}.{rid}", rid=rid, version=version, implementation="rust",
                entrypoint=NAME + (".exe" if rid.startswith("win-") else ""), sha512=digest(data))


def validate(package, rid, version, expected=None):
    prefix = f"tools/{rid}/"
    with zipfile.ZipFile(package) as archive:
        entry = NAME + (".exe" if rid.startswith("win-") else "")
        data = archive.read(prefix + entry)
        members = sorted(p for p in archive.namelist() if p.startswith("tools/"))
        if members != [prefix + entry, prefix + "runtime.json"] or not data:
            raise ValueError(f"Unexpected runtime payload in {package}")
        if expected is not None and data != expected:
            raise ValueError("Packaged executable differs from the Cargo build")
        if json.loads(archive.read(prefix + "runtime.json")) != manifest(rid, version, data):
            raise ValueError("Rust CLI identity mismatch")


def smoke(package, rid, version):
    """Execute the bytes extracted from the package on the actual target runner."""
    entry = NAME + (".exe" if rid.startswith("win-") else "")
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(package) as archive:
        binary = Path(tmp) / entry
        binary.write_bytes(archive.read(f"tools/{rid}/{entry}"))
        binary.chmod(0o700)
        if subprocess.check_output([binary, "--version"], text=True, timeout=20).strip() != version:
            raise ValueError("Incorrect version in unpacked CLI")
        caps = json.loads(subprocess.check_output([binary, "--capabilities"], timeout=20))
        init = dict(protocolVersion="2025-06-18", capabilities={}, clientInfo=dict(name="pack", version="1"))
        messages = [
            dict(id=1, method="initialize", params=init), dict(method="notifications/initialized"),
            dict(id=2, method="tools/list", params={}),
        ]
        wire = "".join(json.dumps(dict(jsonrpc="2.0", **m)) + "\n" for m in messages)
        output = subprocess.check_output([binary, "--mode", "mcp"], input=wire, text=True, timeout=30)
        responses = {r["id"]: r["result"] for r in map(json.loads, output.splitlines())}
        if responses[1]["serverInfo"] != dict(name=NAME, version=version):
            raise ValueError("Incorrect MCP server identity")
        tools = {tool["name"] for tool in responses[2]["tools"]}
        if len(tools) != 7 or tools != set(caps["mcpTools"]):
            raise ValueError("MCP tool list does not match CLI capabilities")


def pack(rid, version, root, debug):
    if not re.fullmatch(r"\d+\.\d+\.\d+(-beta)?", version):
        raise ValueError("Expected exact stable or beta package version")
    target = TARGETS[rid]
    host = next(line[6:] for line in subprocess.check_output(["rustc", "-vV"], text=True).splitlines()
                if line.startswith("host: "))
    if host != target and not (rid.startswith("linux-musl-") and host == target.replace("musl", "gnu")):
        raise ValueError(f"Build {rid} on its matching runner, got {host}")
    args = ["cargo", "build", "--locked"]
    if not debug:
        args.append("--release")
    directory = Path(os.environ.get("CARGO_TARGET_DIR", "target"))
    if host != target:
        args.extend(["--target", target])
        directory /= target
    env = dict(os.environ, SUBTITLE_PACKAGE_VERSION=version)
    subprocess.run(args, check=True, env=env)
    executable = directory / ("debug" if debug else "release") / ("subtitle-extractslator" + (".exe" if rid.startswith("win-") else ""))
    out = root / "publish" / rid
    packages = root / "nuget" / rid
    out.mkdir(parents=True, exist_ok=True)
    packages.mkdir(parents=True, exist_ok=True)
    data = executable.read_bytes()
    info = manifest(rid, version, data)
    binary = out / info["entrypoint"]
    shutil.copy2(executable, binary)
    caps = json.loads(subprocess.check_output([binary, "--capabilities"], timeout=20))
    if caps["version"] != version or caps["name"] != NAME or b"Rust executable" not in subprocess.check_output([binary, "--guide"], timeout=20):
        raise ValueError("Rust apphost failed identity check")
    (out / "runtime.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    project = ROOT / "scripts/RustRuntime.csproj"
    props = [f"-p:PackageRid={rid}", f"-p:PackageVersion={version}", f"-p:RuntimeDirectory={out}",
             f"-p:EntryPoint={binary.name}"]
    subprocess.run(["dotnet", "restore", project, *props], check=True)
    subprocess.run(["dotnet", "pack", project, "--no-build", "--no-restore", "-o", packages, *props], check=True)
    package = packages / f"{info['package_id']}.{version}.nupkg"
    validate(package, rid, version, data)
    smoke(package, rid, version)
    print(f"Verified {package}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("rid", choices=TARGETS)
    parser.add_argument("version")
    parser.add_argument("--output-root", type=Path, default=Path("artifacts"))
    parser.add_argument("--debug", action="store_true")
    options = parser.parse_args()
    os.chdir(ROOT)
    pack(options.rid, options.version, options.output_root.resolve(), options.debug)
