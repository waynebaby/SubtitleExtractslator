"""Offline invariants for the two supported SO session bindings."""
import base64
import json
import unittest
from pathlib import Path


SKILL = Path(__file__).resolve().parents[1] / ".github/skills/subtitle-extractslator"


def load(relative_path):
    return json.loads((SKILL / relative_path).read_bytes())


def expressions(value):
    if isinstance(value, dict):
        if "source" in value:
            yield value["source"]
        for child in value.values():
            yield from expressions(child)
    elif isinstance(value, list):
        for child in value:
            yield from expressions(child)


class LoomProfilesTests(unittest.TestCase):
    def setUp(self):
        self.lock = load("assets/so-workflow/so-package-lock.json")
        profiles = self.lock["runtime_implementation_selection"]
        self.new = profiles["new_beta_so_workflow"]
        self.legacy = profiles["legacy_sessions"]
        self.workflow = load(self.new["template"])

    def test_exact_public_rust_packages(self):
        self.assertEqual(self.lock["package_id"], "Techne.Loom.Runtime.Rust.<rid>")
        self.assertEqual(self.lock["channel"], "stable")
        self.assertTrue(self.lock["published"])
        self.assertGreaterEqual(tuple(map(int, self.lock["resolved_version"].split("."))), (0, 5, 26))
        self.assertEqual(self.lock["runtime_restore"]["package_index"],
                         "https://github.com/waynebaby/Techne-Loom/blob/main/packages.released.md")
        self.assertEqual(self.lock["runtime_implementation_selection"]["new_cli_and_mcp"], "rust-only")
        self.assertEqual(self.new["contract"], self.workflow["contractBinding"]["path"])
        self.assertEqual(self.new["expression_language_version"], "5.4")
        self.assertEqual(self.new["expression_language"], "lua")
        self.assertRegex(self.lock["resolved_version"], r"^\d+\.\d+\.\d+$")
        source = self.lock["runtime_restore"]
        self.assertEqual(source["source"], "nuget")
        self.assertFalse(source["allow_fallback"])
        self.assertTrue(source["never_float_to_latest"])
        packages = source["packages"]
        self.assertEqual(set(packages), {
            f"{os}-{arch}" for os in ("win", "linux", "linux-musl", "osx") for arch in ("arm64", "x64")
        })
        for rid, item in packages.items():
            with self.subTest(rid=rid):
                self.assertEqual(item["package_id"], f"Techne.Loom.Runtime.Rust.{rid}")
                self.assertEqual(len(base64.b64decode(item["sha512"], validate=True)), 64)
                self.assertGreater(item["size_bytes"], 0)

    def test_upgrade_instructions_and_download_example_use_the_locked_version(self):
        version = self.lock["resolved_version"]
        for relative in ("SKILL.md", "references/rust-stable.md", "references/binary-missing.md",
                         "references/cli.md", "references/mcp.md"):
            with self.subTest(relative=relative):
                self.assertIn(version, (SKILL / relative).read_text(encoding="utf-8"))
        key = self.lock["runtime_restore"]["packages"]["linux-x64"]["package_id"].lower()
        expected = f"https://api.nuget.org/v3-flatcontainer/{key}/{version}/{key}.{version}.nupkg"
        self.assertIn(expected, (SKILL / "references/binary-missing.md").read_text(encoding="utf-8"))
        self.assertRegex(self.lock["runtime_restore"]["publication"],
                         r"^https://github\.com/waynebaby/Techne-Loom/actions/runs/[0-9]+$")

    def test_legacy_binding_is_preserved_but_never_selected_for_new_runs(self):
        released = load(self.legacy["released_lock"])
        self.assertEqual(released["channel"], "released")
        self.assertEqual(released["package_id"], "Techne.Loom.Runtime.<rid>")
        self.assertFalse(self.legacy["new_session"])
        self.assertNotEqual(self.new["template"], self.legacy["template"])
        old = load(self.legacy["template"])
        self.assertEqual(old["runtimeBinding"], "dotnet-so")
        self.assertEqual(old["runtimeVersion"], self.legacy["runtime_version"])
        self.assertNotEqual(old["contractBinding"]["path"], self.workflow["contractBinding"]["path"])

    def test_stable_template_uses_its_own_contract(self):
        workflow = self.workflow
        self.assertEqual(workflow["runtimeBinding"], "rust-so")
        self.assertEqual(workflow["runtimeBinding"], self.new["runtime_binding"])
        self.assertEqual(workflow["runtimeVersion"], self.lock["resolved_version"])
        self.assertEqual(workflow["runId"], "template:" + SKILL.name)
        self.assertEqual(workflow["ownerSkillSlug"], SKILL.name)
        self.assertEqual(workflow["expressionBinding"]["language"], "lua")
        contract = workflow["contractBinding"]["path"]
        self.assertEqual(contract, "assets/so-workflow/contract.lua.json")
        self.assertTrue(load(contract)["context_fields"]["fields"])

    def test_all_branch_expressions_have_explicit_boolean_results(self):
        sources = list(expressions(self.workflow["nodes"]))
        self.assertTrue(sources)
        for source in sources:
            with self.subTest(source=source):
                self.assertRegex(source, r"^return \(.+\) == (true|false)$")

    def test_installed_skill_uses_node_bootstrap(self):
        self.assertTrue((SKILL / "assets/bootstrap/restore_runtime.cjs").is_file())
        self.assertFalse(list(SKILL.rglob("*.py")))
        for name in ("SKILL.md", self.legacy["template"], self.new["template"]):
            self.assertNotIn("restore_runtime.py", (SKILL / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
