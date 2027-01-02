"""Keep live installation and MCP instructions in step with the Rust server."""

import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".github/skills/subtitle-extractslator"
READMES = [ROOT / name for name in ("README.md", "README.zh-CN.md")]
MCP = SKILL / "references/mcp.md"


class RustDocumentationTests(unittest.TestCase):
    def test_listed_tools_match_the_rust_server(self):
        tools = json.loads((ROOT / "src/tools.json").read_text(encoding="utf-8"))
        for page in [*READMES, MCP]:
            with self.subTest(page=page.name):
                section = page.read_text(encoding="utf-8").split("## MCP ", 1)[1]
                if page == MCP:
                    section = section.split("## MCP Tools", 1)[1].strip().split("\n\n", 1)[0]
                names = re.findall(r"^(?:-|\d+\.) `([a-z_]+)`\s*$", section.split("\n## ", 1)[0], re.M)
                self.assertCountEqual(names, [tool["name"] for tool in tools])

    def test_mcp_readers_distinguish_wire_and_tool_errors(self):
        for page in [*READMES, MCP]:
            with self.subTest(page=page.name):
                doc = page.read_text(encoding="utf-8")
                for term in ("result.content[0].text", "isError", "ok=false", "JSON-RPC"):
                    self.assertIn(term, doc, f"{page.name} needs {term}")

    def test_pgs_limit_is_visible_to_callers_and_batch_workers(self):
        guide = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        for term in ("SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES", "60000", "ImageCount", "TimelinePath"):
            self.assertIn(term, guide)
        for role in ("worker", "supervisor"):
            page = (SKILL / f"references/{role}.md").read_text(encoding="utf-8")
            self.assertIn("../SKILL.md#pgs-ocr-coverage", page)

    def test_active_instructions_select_rust(self):
        installed = [SKILL / "SKILL.md", *SKILL.glob("references/*.md")]
        for page in [*READMES, *installed, ROOT / "SubtitleExtractslator.Cli/README.md"]:
            with self.subTest(page=page.name):
                doc = page.read_text(encoding="utf-8")
                self.assertIsNone(re.search(
                    r"AddMcpServer|ModelContextProtocol|dotnet\s+(?:run|publish|exec)|SubtitleExtractslator\.Cli\.dll",
                    doc, re.I))
                if page in READMES:
                    self.assertIn("cargo run --locked -- --guide", doc)
                if page in READMES or page == SKILL / "SKILL.md":
                    self.assertIn("runtime.json", doc)
                    self.assertIn("--capabilities", doc)

    def test_installed_commands_track_rust_help(self):
        reference = (SKILL / "references/commands.md").read_text(encoding="utf-8")
        help_text = (ROOT / "src/help.txt").read_text(encoding="utf-8")
        for line in help_text.split("Commands:\n")[1].split("\nGlobal CLI options:")[0].splitlines():
            if line:
                self.assertIn(line, reference)
