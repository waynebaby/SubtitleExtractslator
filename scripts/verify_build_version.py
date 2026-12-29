"""Exercise the MSBuild environment used by the release job without publishing."""
import json
import os
from pathlib import Path
import subprocess
import unittest


PROJECT = Path(__file__).resolve().parents[1] / "SubtitleExtractslator.Cli/SubtitleExtractslator.Cli.csproj"


class BuildVersionTests(unittest.TestCase):
    def check_properties(self, selected, key, branch_version, *, sdk=None, expected=None):
        env = {k: v for k, v in os.environ.items()
               if k.lower() not in ("version", "versionprefix", "versionsuffix", "informationalversion")}
        env[key] = branch_version
        # GetAssemblyVersion fills the defaults before the SDK writes assembly attributes.
        args = ["dotnet", "msbuild", str(PROJECT), "-target:GetAssemblyVersion",
                "-getProperty:Version,InformationalVersion,PackageVersion"]
        args.extend(f"-p:{name}={value}" for name, value in (sdk or {}).items())
        if selected:
            args.append("-p:Version=" + selected)
        result = json.loads(subprocess.check_output(args, env=env, timeout=45))["Properties"]
        self.assertEqual(result["Version"], expected or selected or "1.0.0")
        self.assertEqual(result["InformationalVersion"], result["Version"])
        self.assertEqual(result["PackageVersion"], result["Version"])

    def test_beta_overrides_development_metadata(self):
        self.check_properties("0.2.8-beta", "informationalVersion", "0.1.21-beta.40+Branch.development.Sha.badc816")

    def test_stable_overrides_main_metadata(self):
        self.check_properties("1.2.3", "InformationalVersion", "1.2.2+Branch.main.Sha.abc123")

    def test_patch_rollover_overrides_mixed_case_variable(self):
        self.check_properties("1.2.100-beta", "INFORMATIONALVERSION", "1.2.99-beta.5")

    def test_sdk_default_ignores_branch_metadata_without_a_release_version(self):
        self.check_properties(None, "informationalVersion", "0.1.21-beta.40+Branch.development")

    def test_sdk_prefix(self):
        self.check_properties(None, "informationalVersion", "9.9.9", sdk={"VersionPrefix": "2.3.4"}, expected="2.3.4")

    def test_sdk_suffix(self):
        self.check_properties(None, "informationalVersion", "9.9.9", sdk={"VersionSuffix": "beta"}, expected="1.0.0-beta")

    def test_release_version_precedes_sdk_prefix_and_suffix(self):
        self.check_properties("2.0.0", "informationalVersion", "9.9.9",
                              sdk={"VersionPrefix": "1.9.9", "VersionSuffix": "beta"})


if __name__ == "__main__":
    unittest.main()
