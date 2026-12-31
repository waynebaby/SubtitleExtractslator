#!/usr/bin/env python3
"""Move the channel source tag to the published version's metadata commit."""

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


def sync(version, remote="origin", channel="beta"):
    if channel not in ("stable", "beta"):
        raise ValueError("Invalid channel")
    suffix = "-beta" if channel == "beta" else ""
    branch_ref = BRANCH_REF if channel == "beta" else "refs/heads/main"
    tag_ref = TAG_REF if channel == "beta" else "refs/tags/nuget-stable-latest"
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+" + suffix, version):
        raise ValueError(f"Invalid {channel} version.")
    commit = git("rev-parse", "HEAD^{commit}")
    if remote_ref(remote, branch_ref) != commit:
        branch = branch_ref.split("/")[-1].capitalize()
        raise ValueError(f"{branch} branch changed after release metadata was synchronized.")
    skill = git("show", f"{commit}:{SKILL_PATH}")
    frontmatter = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", skill, re.DOTALL)
    if frontmatter is None:
        raise ValueError("Skill metadata is missing.")
    versions = re.findall(r"(?m)^  version:\s*([^\s]+)\s*$", frontmatter.group(1))
    channels = re.findall(r"(?m)^  channel:\s*([^\s]+)\s*$", frontmatter.group(1))
    if versions != [version] or channels != [channel]:
        raise ValueError(f"Skill metadata does not match the published {channel} version.")
    previous = remote_ref(remote, tag_ref)
    git(
        "push",
        f"--force-with-lease={tag_ref}:{previous}",
        remote,
        f"{commit}:{tag_ref}",
    )
    if remote_ref(remote, tag_ref) != commit:
        raise ValueError(f"{channel.capitalize()} source tag does not point to the published metadata commit.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--channel", choices=["stable", "beta"], default="beta")
    args = parser.parse_args()
    sync(args.version, args.remote, args.channel)


if __name__ == "__main__":
    main()
