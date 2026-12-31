"""RID layout and runtime identity tests. No network access or host SDK needed."""
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from pack_rust import NAME, TARGETS, manifest, validate


class PackTests(unittest.TestCase):
    def test_matrix_matches_release_set(self):
        root = Path(__file__).resolve().parents[1]
        rids = json.loads((root / "release-set.json").read_bytes())["packages"]["runtime"]["rids"]
        self.assertEqual(set(TARGETS), set(rids))
        self.assertEqual(len(set(TARGETS.values())), 8)
        for workflow in ("release-nuget-stable", "release-nuget-beta", "validate-beta"):
            text = (root / ".github/workflows" / (workflow + ".yml")).read_text()
            self.assertCountEqual([s.split(": ")[1] for s in text.splitlines() if "- rid: " in s], rids)
            self.assertIn("uses: ./.github/actions/rust-rid", text)

    def test_exact_layout_for_each_platform(self):
        with tempfile.TemporaryDirectory() as d:
            for rid in TARGETS:
                with self.subTest(rid=rid):
                    version = "0.3.0"
                    data = b"fixture"
                    entry = NAME + (".exe" if rid.startswith("win-") else "")
                    path = Path(d) / (rid + ".nupkg")
                    with zipfile.ZipFile(path, "w") as package:
                        package.writestr(f"tools/{rid}/{entry}", data)
                        package.writestr(f"tools/{rid}/runtime.json", json.dumps(manifest(rid, version, data)))
                    validate(path, rid, version, data)
                    with self.assertRaisesRegex(ValueError, "differs"):
                        validate(path, rid, version, b"different")
                    with self.assertRaisesRegex(ValueError, "identity"):
                        validate(path, rid, version + "-beta")
                    with zipfile.ZipFile(path, "a") as package:
                        package.writestr(f"tools/{rid}/old.dll", data)
                    with self.assertRaisesRegex(ValueError, "payload"):
                        validate(path, rid, version)
