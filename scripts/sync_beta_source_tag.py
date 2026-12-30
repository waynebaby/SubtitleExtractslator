#!/usr/bin/env python3
"""Move the beta source tag to the published version's metadata commit."""

import argparse
import re
import subprocess


TAG_REF = "refs/tags/nuget-beta-latest"
BRANCH_REF = "refs/heads/development"
SKILL_PATH = ".github/skills/subtitle-extractslator/SKILL.md"


def git(*args):
    return subprocess.run(
        ["git", *args], check=True, text=True, stdout=subprocess.PIPE
    ).stdout.strip()


def remote_ref(remote, ref):
    result = git("ls-remote", "--refs", remote, ref)
    if not result:
        return ""
    lines = result.splitlines()
    if len(lines) != 1:
        raise ValueError(f"Unexpected remote refs for {ref}.")
    commit, name = lines[0].split("\t", 1)
    if name != ref:
        raise ValueError(f"Unexpected remote ref: {name}.")
    return commit


def sync(version, remote="origin"):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-beta", version):
        raise ValueError("Invalid beta version.")
    commit = git("rev-parse", "HEAD^{commit}")
    if remote_ref(remote, BRANCH_REF) != commit:
        raise ValueError("Development branch changed after release metadata was synchronized.")
    skill = git("show", f"{commit}:{SKILL_PATH}")
    frontmatter = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", skill, re.DOTALL)
    if frontmatter is None:
        raise ValueError("Skill metadata is missing.")
    versions = re.findall(r"(?m)^  version:\s*([^\s]+)\s*$", frontmatter.group(1))
    channels = re.findall(r"(?m)^  channel:\s*([^\s]+)\s*$", frontmatter.group(1))
    if versions != [version] or channels != ["beta"]:
        raise ValueError("Skill metadata does not match the published beta version.")
    previous = remote_ref(remote, TAG_REF)
    git(
        "push",
        f"--force-with-lease={TAG_REF}:{previous}",
        remote,
        f"{commit}:{TAG_REF}",
    )
    if remote_ref(remote, TAG_REF) != commit:
        raise ValueError("Beta source tag does not point to the published metadata commit.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--remote", default="origin")
    args = parser.parse_args()
    sync(args.version, args.remote)


if __name__ == "__main__":
    main()
