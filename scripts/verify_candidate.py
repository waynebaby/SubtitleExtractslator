"""Exercise a local Rust candidate with the real locked SO and a simulated CLI feed.

Only the disposable copy gets a fixture signature entry and local CLI catalog.
This is not public verification. The publish job independently verifies NuGet.
"""
import argparse
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from pack_rust import NAME, validate
from update_package_index_version import update_skill_metadata
from verify_loom_skill import SKILL, verify


def check(candidate, version, root):
    rid = "linux-x64"
    validate(candidate, rid, version)
    skill = root / SKILL.name
    shutil.copytree(SKILL, skill)
    update_skill_metadata(skill / "SKILL.md", "beta" if version.endswith("-beta") else "stable", version)
    fixture = root / "candidate.nupkg"
    shutil.copyfile(candidate, fixture)
    with zipfile.ZipFile(fixture, "a") as package:
        package.writestr(".signature.p7s", b"local test fixture")
        expected = package.read(f"tools/{rid}/{NAME}")
    config = root / "feed.json"
    config.write_text(json.dumps(dict(id=f"{NAME}.{rid}", version=version)))
    hook = Path(__file__).with_name("candidate_feed.cjs").resolve()
    cmd = ["node", "--require", hook, skill / "assets/bootstrap/restore_runtime.cjs",
           "--cache-root", root / "cache"]
    restored = json.loads(subprocess.check_output(cmd, cwd=root, timeout=300))
    assert Path(restored["cli"]).read_bytes() == expected
    assert restored["cli_version"] == version
    verify(root, restored, skill)
    print("Local CLI candidate passed with fixture NuGet metadata and public Rust Loom")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("version")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        check(args.package.resolve(), args.version, Path(directory))
