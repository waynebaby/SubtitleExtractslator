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
        self.server.paths.append(self.path)
        if hasattr(self.server, "rendezvous"):
            # Require overlapping requests even if the second one arrives first.
            try:
                self.server.rendezvous.wait(timeout=8)
            except threading.BrokenBarrierError:
                self.reply(504, {})
                return
            if "[1]\tHello there." in payload["messages"][1]["content"]:
                if not self.server.second_done.wait(timeout=8):
                    self.reply(504, {})
                    return
                self.server.premature_output = self.server.destination.exists()
                self.reply(200, {"output": "[1] 你好"})
            else:
                self.reply(self.server.second_status, {"output": "[1] 好吗？"})
                self.server.second_done.set()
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
        self.server.paths = []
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

    def test_empty_numbered_translation_retries_entire_group(self):
        self.server.replies.extend([(200, {"output": "[1] \t \n[2] transient"}), (200, {"output": REPLY})])
        self.run_cli(LLM_RETRY_COUNT="2")
        self.assertEqual(len(self.server.requests), 2)
        history = Path(self.temp.name, "translatehistory")
        self.assertEqual(len(list(history.glob("llm-io.*.md"))), 2)
        self.assertEqual(len(list(history.glob("llm-io-error.*.md"))), 1)

    def test_duplicate_final_correction_before_validation(self):
        self.server.replies.append((200, {"output": "[1]\n" + REPLY}))
        self.run_cli()
        self.assertEqual(len(self.server.requests), 1)

    def test_blank_numbered_reply_cannot_lower_guard_for_valid_retry(self):
        source = Path(self.temp.name, "six.srt")
        source.write_text("".join(
            f"{i}\n00:00:0{i},000 --> 00:00:0{i},500\nsource {i}\n\n" for i in range(1, 7)
        ), encoding="utf-8")
        # Only groups 2 through 5 have both preceding and following context.
        retry_text = "a longer but valid translation"
        replies = ["[1] a"] * 4 + ["[1]", "[1] " + retry_text, "[1] z"]
        self.server.replies.extend((200, {"output": text}) for text in replies)
        env = dict(PATH=os.environ["PATH"], HOME=self.temp.name,
                   LLM_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions",
                   LLM_AUTH_TYPE="none", SUBTITLEEXTRACTSLATOR_TEMPDIR=self.temp.name,
                   SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM="1")
        result = subprocess.run([CLI, "translate", "--input", source, "--output", self.out,
                                 "--lang", "zh", "--body-size", "1", "--cues-per-group", "1",
                                 "--llm-retry-count", "2", "--quiet"], env=env,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.server.requests), 7)
        self.assertEqual(self.out.read_text("utf-8-sig").splitlines()[2::4],
                         ["a"] * 4 + [retry_text, "z"])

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

    def check_route(self, path, health, key, **env):
        reply = {"content": [{"type": "text", "text": REPLY}]} if env.get("LLM_API_TYPE") == "claude" else {"output": REPLY}
        self.server.replies.append((200, reply))
        self.run_cli(path, LLM_API_KEY=key, **env)
        self.assertEqual(self.server.paths, [path])
        (probe, probe_headers), = self.server.probes
        self.assertEqual(probe, health)
        (headers, payload), = self.server.requests
        for h in (probe_headers, headers):
            self.assertEqual(h["Host"], f"127.0.0.1:{self.server.server_port}")
        self.assertEqual(headers.get_content_type(), "application/json")
        return headers, payload

    def test_prefixed_openai_port_and_bearer_precedence(self):
        headers, payload = self.check_route("/tenant/foo/v1/chat/completions", "/tenant/foo/v1/models",
                                            "first", OPENAI_API_KEY="second", ANTHROPIC_API_KEY="third",
                                            LLM_MODEL="test-model", LLM_SYSTEM_PROMPT="System")
        self.assertEqual(headers["Authorization"], "Bearer first")
        self.assertEqual(self.server.probes[0][1]["Authorization"], "Bearer first")
        self.assertNotIn("x-api-key", headers)
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(payload["messages"][0], {"role": "system", "content": "System"})

    def test_azure_domain_in_query_keeps_explicit_bearer(self):
        headers, _ = self.check_route("/v1/chat/completions?name=openai.azure.com",
                                      "/v1/models?name=openai.azure.com", "dummy", LLM_AUTH_TYPE="key")
        self.assertEqual(headers["Authorization"], "Bearer dummy")
        self.assertNotIn("api-key", headers)

    def test_azure_domain_in_path_does_not_request_identity(self):
        headers, _ = self.check_route("/demo.openai.azure.com/v1/chat/completions",
                                      "/demo.openai.azure.com/v1/models", "fixture",
                                      IDENTITY_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/identity",
                                      IDENTITY_HEADER="local-test-only")
        self.assertEqual(headers["Authorization"], "Bearer fixture")
        self.assertNotIn("api-key", headers)

    def test_versioned_url_preserves_query_for_health(self):
        headers, _ = self.check_route("/v1/chat/completions?api-version=2025-02-01",
                                      "/v1/models?api-version=2025-02-01", "dummy")
        self.assertEqual(headers["Authorization"], "Bearer dummy")

    def test_claude_encoded_query_is_not_a_path_suffix(self):
        headers, payload = self.check_route("/gateway/v1/messages?route=alpha%2Fbeta&v=2",
                                            "/gateway/v1/models?route=alpha%2Fbeta&v=2",
                                            "test-only", LLM_API_TYPE="claude")
        self.assertEqual(headers["x-api-key"], "test-only")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(payload["messages"][0]["role"], "user")

    def test_local_chat_with_trailing_slash_and_query_keeps_wire_format(self):
        headers, payload = self.check_route("/api/v1/chat/?stream=false", "/models?stream=false",
                                            "ignored", LLM_AUTH_TYPE="none")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(set(payload), {"model", "input", "system_prompt"})

    def test_claude_headers_and_blocks(self):
        self.server.replies.append((200, {"content": [
            {"type": "thinking", "text": "[1] no"},
            {"type": "text", "text": REPLY},
        ]}))
        self.run_cli("/v1/messages", LLM_API_TYPE="claude", ANTHROPIC_API_KEY="test",
                     LLM_ANTHROPIC_VERSION="test-version", LLM_MAX_TOKENS="57")
        headers, body = self.server.requests[0]
        self.assertEqual(self.server.paths, ["/v1/messages"])
        self.assertNotIn("Authorization", headers)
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
        self.assertEqual(self.server.paths, ["/api/v1/chat"] * 3)
        self.assertTrue(all("Authorization" not in h for h, _ in self.server.requests))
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
        self.assertNotIn("api-key", headers)
        self.assertNotIn("X-IDENTITY-HEADER", headers)
        self.assertEqual(self.server.paths, ["/v1/chat/completions"])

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

    def parallel_translation(self, second_status, expected):
        self.server.rendezvous = threading.Barrier(2)
        self.server.second_done = threading.Event()
        self.server.second_status = second_status
        self.server.destination = self.out
        result = self.run_cli(expected=expected, flags=["--body-size", "1", "--cues-per-group", "1"],
                              SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM="2")
        self.assertEqual(len(self.server.requests), 2)
        self.assertFalse(self.server.premature_output)
        return result

    def test_parallel_completion_keeps_source_order(self):
        result = self.parallel_translation(second_status=200, expected=0)
        self.assertEqual([g["GroupIndex"] for g in result["Groups"]], [1, 2])

    def test_parallel_failure_does_not_commit_partial_output(self):
        error = self.parallel_translation(second_status=503, expected=1)
        self.assertIn("LLM translation failed after 1 attempts.", error)

    def test_context_and_order_across_unit_boundaries(self):
        self.server.replies.extend([(200, {"output": "[1] 你好"}), (200, {"output": "[1] 好吗？"})])
        result = self.run_cli(flags=["--body-size", "1", "--cues-per-group", "1"],
                              SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM="1")
        self.assertEqual([g["GroupIndex"] for g in result["Groups"]], [1, 2])
        self.assertIn("    Hello there.", result["Groups"][1]["ParaphraseSummary"])
        self.assertIn("    How are you?", result["Groups"][0]["ParaphraseSummary"])


if __name__ == "__main__":
    unittest.main()
