"""Offline checks for the optional Linux Rust profile and the released SO lock."""
import base64
import json
import unittest
from pathlib import Path


SKILL = Path(__file__).resolve().parents[1] / ".github/skills/subtitle-extractslator"


def load(relative_path):
    return json.loads((SKILL / relative_path).read_bytes())


class LoomProfilesTests(unittest.TestCase):
    def setUp(self):
        self.released = load("assets/so-workflow/so-package-lock.json")
        profile = self.released["rust_beta_profile"]
        self.assertEqual(profile["selection"], "explicit")
        self.beta = load(profile["lock"])

    def test_candidate_is_separate_from_released_installation(self):
        self.assertEqual(self.released["channel"], "released")
        self.assertEqual(self.released["package_id"], "Techne.Loom.Runtime.<rid>")
        self.assertEqual(self.beta["channel"], "beta")
        self.assertFalse(self.beta["published"])
        source = self.beta["runtime_restore"]
        self.assertTrue(source["offline"])
        self.assertFalse(source["allow_fallback"])
        self.assertEqual(source["rid"], "linux-x64")
        self.assertEqual(source["package_id"], "Techne.Loom.Runtime.Rust.linux-x64")
        self.assertEqual(source["package_id"], self.beta["package_id"])
        self.assertEqual(source["version"], self.beta["resolved_version"])
        self.assertEqual(source["candidate_file"], f"{source['package_id']}.{source['version']}.nupkg")
        self.assertEqual(len(base64.b64decode(source["candidate_sha512"], validate=True)), 64)
        self.assertEqual(len(bytes.fromhex(source["artifact_sha256"])), 32)

    def test_beta_template_uses_its_own_contract(self):
        profiles = self.beta["runtime_implementation_selection"]
        beta = profiles["new_beta_so_workflow"]
        legacy = profiles["legacy_sessions"]
        workflow = load(beta["template"])
        self.assertNotEqual(beta["template"], legacy["template"])
        self.assertEqual(load(legacy["template"])["runtimeBinding"], "dotnet-so")
        self.assertEqual(workflow["runtimeBinding"], "rust-so")
        self.assertEqual(workflow["runtimeBinding"], beta["runtime_binding"])
        self.assertEqual(workflow["runtimeVersion"], self.beta["resolved_version"])
        self.assertEqual(workflow["expressionBinding"]["language"], "lua")
        contract = workflow["contractBinding"]["path"]
        self.assertEqual(contract, "assets/so-workflow/contract.lua.json")
        self.assertTrue(load(contract)["context_fields"]["fields"])


if __name__ == "__main__":
    unittest.main()
