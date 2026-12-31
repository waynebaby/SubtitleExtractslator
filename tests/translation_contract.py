"""Offline translation checks. Set SUBTITLE_TEST_CLI to test a packaged apphost."""
import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("SUBTITLE_TEST_CLI", ROOT / "target/debug/subtitle-extractslator")
INPUT = ROOT / "samples/demo.en.srt"
REPLY = "[1]\t你好\n[2]\t好吗？"


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.probes.append((self.path, self.headers))
        if self.path.startswith("/identity?"):
            self.reply(200, {"access_token": "local-test-token", "expires_on": "4070908800",
                             "token_type": "Bearer", "resource": "https://model.invalid"})
        else:
            self.reply(404, {})

    def do_POST(self):
        if self.headers.get("Transfer-Encoding") == "chunked":  # .NET JsonContent
            data = bytearray()
            while count := int(self.rfile.readline(), 16):
                data.extend(self.rfile.read(count))
                self.rfile.readline()
            self.rfile.readline()
        else:
            data = self.rfile.read(int(self.headers["Content-Length"]))
        payload = json.loads(data)
        self.server.requests.append((self.headers, payload))
        if hasattr(self.server, "parallel"):
            # Keep the first unit waiting until the second one has received its response.
            if "[1]\tHello there." in payload["messages"][1]["content"]:
                if not self.server.parallel.wait(timeout=8):
                    self.reply(504, {})
                    return
                self.reply(200, {"output": "[1] 你好"})
            else:
                self.reply(200, {"output": "[1] 好吗？"})
                self.server.parallel.set()
        else:
            self.reply(*self.server.replies.pop(0))


class TranslationContract(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name, "result.srt")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        self.server.replies = []
        self.server.probes = []
        self.server.requests = []
        worker = threading.Thread(target=self.server.serve_forever, args=(0.05,))
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def run_cli(self, path="/v1/chat/completions", expected=0, flags=(), **env):
        env = {
            **{k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ},
            "LLM_ENDPOINT": f"http://127.0.0.1:{self.server.server_port}{path}",
            "LLM_RETRY_COUNT": "1",
            "SUBTITLEEXTRACTSLATOR_TEMPDIR": self.temp.name,
            **env,
        }
        result = subprocess.run(
            [CLI, "translate", "--input", INPUT, "--lang", "zh", "--output", self.out,
             "--quiet", *flags], env=env, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected:
            self.assertFalse(self.out.exists())
            return result.stderr
        text = self.out.read_text(encoding="utf-8")
        self.assertEqual(text, "\ufeff1\n00:00:01,000 --> 00:00:03,000\n你好\n\n2\n00:00:05,000 --> 00:00:07,000\n好吗？\n\n")
        return json.loads(result.stdout)

    def test_batch_continues_after_failure_and_keeps_duplicate_order(self):
        self.server.replies.extend([(200, {"output": REPLY}), (200, {"output": REPLY})])
        out = Path(self.temp.name, "output dir")
        inputs = Path(self.temp.name, "list.txt")
        inputs.write_text(f"\ufeff# test\n{INPUT}\nnot-a-subtitle.mov\n{INPUT}\n", encoding="utf-8")
        result = subprocess.run(
            [CLI, "translate-batch", "--input-list", inputs, "--output-dir", out, "--lang", "zh",
             "--env", f"LLM_ENDPOINT=http://127.0.0.1:{self.server.server_port}/api/v1/chat;LLM_AUTH_TYPE=none"],
            env={"PATH": os.environ["PATH"], "SUBTITLEEXTRACTSLATOR_TEMPDIR": self.temp.name},
            capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads(result.stdout)
        self.assertEqual([body[k] for k in ("Total", "Succeeded", "Failed")], [3, 2, 1])
        first, failed, last = body["Items"]
        self.assertIn("*.srt", failed["Error"])
        self.assertFalse(Path(failed["OutputPath"]).exists())
        for item, name in ((first, "demo.en.zh.srt"), (last, "demo.en.2.zh.srt")):
            self.assertEqual(item["OutputPath"], str(out / name))
            self.assertTrue(item["Success"])
            self.assertEqual((out / name).read_text("utf-8-sig").splitlines()[2::4], ["你好", "好吗？"])

    def test_openai_payload_and_response(self):
        self.server.replies.append((200, {"choices": [{"message": {"content": "<think>skip</think>\n" + REPLY}}]}))
        workflow = self.run_cli(OPENAI_API_KEY="test-only", LLM_REASONING="medium")
        self.assertEqual(workflow["Branch"], "translate-only")
        group, = workflow["Groups"]
        self.assertEqual(group["GroupIndex"], 1)
        self.assertEqual(group["ParaphraseHistory"], "main=1; window=[1]")
        self.assertEqual(group["Cues"][0], {"Index": 1, "Start": "00:00:01", "End": "00:00:03", "Lines": ["你好"]})
        self.assertEqual(self.server.probes[0][0], "/v1/models")
        headers, body = self.server.requests[0]
        self.assertEqual(headers["Authorization"], "Bearer test-only")
        self.assertEqual(body["reasoning"], "medium")
        self.assertIn("[2]\tHow are you?", body["messages"][1]["content"])
        history, = Path(self.temp.name, "translatehistory").glob("llm-io.*.md")
        self.assertNotIn("test-only", history.read_text(encoding="utf-8"))

    def test_claude_headers_and_blocks(self):
        self.server.replies.append((200, {"content": [
            {"type": "thinking", "text": "[1] no"},
            {"type": "text", "text": REPLY},
        ]}))
        self.run_cli("/v1/messages", LLM_API_TYPE="claude", ANTHROPIC_API_KEY="test",
                     LLM_ANTHROPIC_VERSION="test-version", LLM_MAX_TOKENS="57")
        headers, body = self.server.requests[0]
        self.assertEqual(headers["x-api-key"], "test")
        self.assertEqual(headers["anthropic-version"], "test-version")
        self.assertEqual(body["max_tokens"], 57)
        self.assertIn("system", body)

    def test_legacy_local_http_error_then_incomplete_then_success(self):
        self.server.replies.extend([(503, {"error": "busy"}), (200, {"output": "[1] only"}),
                                    (200, {"output": [{"type": "message", "text": REPLY}]})])
        self.run_cli("/api/v1/chat", flags=["--llm-retry-count", "3"],
                     LLM_AUTH_TYPE="none", LLM_API_KEY="unused", LLM_REASONING="off")
        self.assertEqual(len(self.server.requests), 3)
        self.assertEqual(self.server.probes[0][0], "/models")
        headers, body = self.server.requests[0]
        self.assertNotIn("Authorization", headers)
        self.assertEqual(set(body), {"model", "system_prompt", "input"})
        self.assertTrue(list(Path(self.temp.name, "snapshots").glob("llm-http-error.*.log")))
        self.assertTrue(list(Path(self.temp.name, "snapshots").glob("llm-linecount-mismatch.*.log")))

    def test_bad_key_configuration_fails_before_connecting(self):
        error = self.run_cli(expected=1, LLM_AUTH_TYPE="key")
        self.assertIn("LLM_AUTH_TYPE=key requires", error)
        self.assertFalse(self.server.probes)

    def test_invalid_response_stops_without_output(self):
        self.server.replies.append((200, {"output": "[1] only"}))
        self.assertIn("LLM translation failed after 1 attempts.", self.run_cli(expected=1))

    def test_azure_managed_identity_uses_requested_scope(self):
        self.server.replies.append((200, {"output": REPLY}))
        self.run_cli(LLM_AUTH_TYPE="azure-rbac", LLM_AZURE_SCOPE="https://model.invalid/.default",
                     IDENTITY_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/identity",
                     IDENTITY_HEADER="local-test-only")
        _, (url, identity_headers) = self.server.probes
        self.assertIn("model.invalid", url)
        self.assertEqual(identity_headers["X-IDENTITY-HEADER"], "local-test-only")
        headers, _ = self.server.requests[0]
        self.assertEqual(headers["Authorization"], "Bearer local-test-token")

    def test_invalid_azure_certificate_fails_before_translation(self):
        fixture = Path(self.temp.name, "invalid.pfx")
        fixture.write_bytes(b"deliberately-invalid")
        error = self.run_cli(expected=1, LLM_AUTH_TYPE="azure-rbac",
                             AZURE_TENANT_ID="00000000-0000-0000-0000-000000000001",
                             AZURE_CLIENT_ID="00000000-0000-0000-0000-000000000002",
                             AZURE_CLIENT_CERTIFICATE_PATH=str(fixture),
                             AZURE_CLIENT_CERTIFICATE_PASSWORD="dummy-only")
        self.assertIn("LLM translation failed after 1 attempts.", error)
        self.assertFalse(self.server.requests)
        self.assertEqual(len(self.server.probes), 1)

    def test_guard_aborts_oversize_then_retries(self):
        self.server.replies.extend([(200, {"output": "x" * 70000}), (200, {"output": REPLY})])
        self.run_cli(LLM_RETRY_COUNT="2")
        self.assertEqual(len(self.server.requests), 2)

    def test_parallel_completion_keeps_source_order(self):
        self.server.parallel = threading.Event()
        result = self.run_cli(flags=["--body-size", "1", "--cues-per-group", "1"],
                              SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM="2")
        self.assertEqual([g["GroupIndex"] for g in result["Groups"]], [1, 2])
        self.assertEqual(len(self.server.requests), 2)

    def test_context_and_order_across_unit_boundaries(self):
        self.server.replies.extend([(200, {"output": "[1] 你好"}), (200, {"output": "[1] 好吗？"})])
        result = self.run_cli(flags=["--body-size", "1", "--cues-per-group", "1"],
                              SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM="1")
        self.assertEqual([g["GroupIndex"] for g in result["Groups"]], [1, 2])
        self.assertIn("    Hello there.", result["Groups"][1]["ParaphraseSummary"])
        self.assertIn("    How are you?", result["Groups"][0]["ParaphraseSummary"])


if __name__ == "__main__":
    unittest.main()
