"""Verify Cargo's embedded CLI version against release and branch metadata."""
import json
import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
VERSION_KEY = "SUBTITLE_PACKAGE_VERSION"


class BuildVersionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.check_output(
            ["cargo", "metadata", "--no-deps", "--locked", "--format-version=1"], cwd=ROOT
        )
        cls.default_version = next(p["version"] for p in json.loads(result)["packages"]
                                   if p["name"] == "subtitle-extractslator")

    def check_version(self, selected, **metadata):
        env = {k: v for k, v in os.environ.items() if k.lower() not in (
            VERSION_KEY.lower(), "version", "versionprefix", "versionsuffix", "informationalversion"
        )}
        env.update(metadata)
        if selected:
            env[VERSION_KEY] = selected
        expected = selected or self.default_version

        def run(flag):
            return subprocess.check_output(
                ["cargo", "run", "--quiet", "--locked", "--bin", "subtitle-extractslator", "--", flag],
                cwd=ROOT, env=env, text=True,
            )

        self.assertEqual(run("--version").strip(), expected)
        self.assertEqual(json.loads(run("--capabilities"))["version"], expected)

    def test_beta_overrides_development_metadata(self):
        self.check_version("0.2.8-beta", informationalVersion="0.1.21-beta.40+Branch.development.Sha.badc816")

    def test_stable_overrides_main_metadata(self):
        self.check_version("1.2.3", InformationalVersion="1.2.2+Branch.main.Sha.abc123")

    def test_patch_rollover_overrides_mixed_case_variable(self):
        self.check_version("1.2.100-beta", INFORMATIONALVERSION="1.2.99-beta.5")

    def test_default_ignores_branch_metadata_without_a_release_version(self):
        self.check_version(None, informationalVersion="0.1.21-beta.40+Branch.development")

    def test_default_ignores_msbuild_prefix(self):
        self.check_version(None, VersionPrefix="2.3.4")

    def test_default_ignores_msbuild_suffix(self):
        self.check_version(None, VersionSuffix="preview")

    def test_release_version_precedes_prefix_and_suffix(self):
        self.check_version("2.0.0", VersionPrefix="1.9.9", VersionSuffix="beta", Version="1.9.9-beta")


if __name__ == "__main__":
    unittest.main()
