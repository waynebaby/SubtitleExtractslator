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

    def batch(self, paths, suffix=".zh.srt", manifest="jobs.txt", directory="."):
        root = Path(self.temp.name)
        listing = root / manifest
        listing.write_text("\n".join(map(str, paths)), encoding="utf-8")
        before = {p: p.read_bytes() for p in [listing, *(root / x for x in paths)] if p.exists()}
        self.server.replies = [(200, {"output": f"[1] Output {i}"}) for i in range(len(paths))]
        result = subprocess.run(
            [CLI, "translate-batch", "--lang", "zh", "--input-list", listing, "--output-dir",
             directory, "--output-suffix", suffix, "--quiet"], cwd=root, capture_output=True,
            text=True, timeout=20, env=dict(PATH=os.environ["PATH"], SUBTITLEEXTRACTSLATOR_TEMPDIR=str(root),
                LLM_RETRY_COUNT="1", LLM_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"))
        self.assertEqual(result.returncode, 0, result.stderr)
        for path, contents in before.items():
            self.assertEqual(path.read_bytes(), contents, path)
        data = json.loads(result.stdout)
        self.assertEqual([row["Input"] for row in data["Items"]], list(map(str, paths)))
        outputs = [root / row["OutputPath"] for row in data["Items"] if row["Success"]]
        for i, path in enumerate(outputs):
            self.assertIn(f"Output {i}", path.read_text("utf-8-sig"))
        return data, [p.name for p in outputs]

    def make_source(self, name, text):
        path = Path(self.temp.name, name)
        path.write_text("1\n00:00:01,000 --> 00:00:02,000\n" + text + "\n", encoding="utf-8")
        return path

    def test_batch_reserves_later_source(self):
        a = self.make_source("movie.srt", "Source one")
        b = self.make_source("movie.zh.srt", "Source two")
        _, names = self.batch([a, b])
        self.assertEqual(names, ["movie.2.zh.srt", "movie.zh.zh.srt"])
        self.assertIn("Source two", self.server.requests[1][1]["messages"][1]["content"])

    def test_batch_reserves_previous_relative_source(self):
        a = self.make_source("movie.srt", "Source one")
        b = self.make_source("movie.zh.srt", "Source two")
        _, names = self.batch([b.name, a])
        self.assertEqual(names, ["movie.zh.zh.srt", "movie.2.zh.srt"])

    def test_batch_preserves_duplicates_and_custom_suffix(self):
        a = self.make_source("m.srt", "One")
        b = self.make_source("m.fr.srt", "Two")
        _, names = self.batch([a, a, b], suffix=".fr.srt")
        self.assertEqual(names, ["m.2.fr.srt", "m.3.fr.srt", "m.fr.fr.srt"])

    def test_batch_reserves_manifest_and_missing_input(self):
        a = self.make_source("m.srt", "One")
        data, names = self.batch([a, "m.2.zh.srt"], manifest="m.zh.srt")
        self.assertEqual(names, ["m.3.zh.srt"])
        self.assertEqual(data["Failed"], 1)
        self.assertFalse(a.with_name("m.2.zh.srt").exists())

    def test_batch_detects_hardlinked_input(self):
        a = self.make_source("m.srt", "One")
        b = self.make_source("next.srt", "Two")
        os.link(b, a.with_name("m.zh.srt"))
        self.assertEqual(self.batch([a, b])[1][0], "m.2.zh.srt")

    def test_batch_separates_linked_outputs_and_updates_unrelated_target(self):
        a = self.make_source("m.srt", "One")
        b = self.make_source("next.srt", "Two")
        old = self.make_source("m.zh.srt", "Previous")
        os.link(old, a.with_name("next.zh.srt"))
        self.assertEqual(self.batch([a, b])[1], ["m.zh.srt", "next.2.zh.srt"])

    def test_batch_avoids_broken_link_and_symlink_to_source(self):
        a = self.make_source("m.srt", "One")
        a.with_name("m.zh.srt").symlink_to("missing.srt")
        a.with_name("m.2.zh.srt").symlink_to(a)
        data, names = self.batch([a, "missing.srt"])
        self.assertEqual(data["Failed"], 1)
        self.assertEqual(names, ["m.3.zh.srt"])

    def test_batch_avoids_aliased_directory_with_missing_input(self):
        a = self.make_source("m.srt", "One")
        a.with_name("alias").symlink_to(a.parent, target_is_directory=True)
        data, names = self.batch([a, "m.zh.srt"], directory="alias")
        self.assertEqual(data["Failed"], 1)
        self.assertEqual(names, ["m.2.zh.srt"])

    def check_dangling_input(self, first, output_dir=".", collision=True):
        a = self.make_source("m.srt", "Source")
        data, names = self.batch([a, first], directory=output_dir)
        expected = "m.2.zh.srt" if collision else "m.zh.srt"
        self.assertEqual(names, [expected])
        self.assertEqual(data["Failed"], 1)
        self.assertEqual(len(self.server.requests), 1)
        self.assertFalse(first.exists())
        if collision:
            self.assertFalse((a.parent / output_dir / "m.zh.srt").exists())

    def test_batch_follows_two_relative_links(self):
        root = Path(self.temp.name)
        first = root / "first.srt"
        first.symlink_to("second.srt")
        (root / "second.srt").symlink_to("m.zh.srt")
        self.check_dangling_input(first)

    def test_batch_mixed_links_with_distinct_spellings(self):
        root = Path(self.temp.name)
        second = root / "FiRsT.srt"
        second.symlink_to(root / "third.srt")
        first = root / "first.srt"
        if first.is_symlink():  # Case-insensitive volume.
            first = root / "other.srt"
        first.symlink_to(second.name)
        (root / "third.srt").symlink_to("m.zh.srt")
        self.check_dangling_input(first)

    def test_batch_links_resolve_parent_after_directory_alias(self):
        root = Path(self.temp.name)
        (root / "dir/deep").mkdir(parents=True)
        (root / "alias").symlink_to("dir/deep", target_is_directory=True)
        first = root / "first.srt"
        first.symlink_to("alias/second.srt")
        (root / "dir/deep/second.srt").symlink_to("../m.zh.srt")
        self.check_dangling_input(first, "dir")

    def test_batch_preserves_end_of_deep_link_chain(self):
        root = Path(self.temp.name)
        for i in range(40):
            (root / f"{i}.srt").symlink_to(f"{i+1}.srt" if i < 39 else "m.zh.srt")
        self.check_dangling_input(root / "0.srt")

    def test_batch_link_cycle_does_not_rename_unrelated_output(self):
        root = Path(self.temp.name)
        (root / "loop.srt").symlink_to("other.srt")
        (root / "other.srt").symlink_to("loop.srt")
        self.check_dangling_input(root / "loop.srt", collision=False)

    def test_zero_cues_does_not_overwrite_output(self):
        src = Path(self.temp.name, "empty.srt")
        src.write_bytes(b"")
        self.out.write_bytes(b"Keep me")
        result = subprocess.run([CLI, "translate", "--input", src, "--output", self.out, "--lang", "zh"],
            capture_output=True, text=True, timeout=10, env=dict(PATH=os.environ["PATH"],
                SUBTITLEEXTRACTSLATOR_TEMPDIR=self.temp.name,
                LLM_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("no subtitle cues", result.stderr.lower())
        self.assertEqual(self.out.read_bytes(), b"Keep me")
        self.assertEqual(len(self.server.probes), 1)
        self.assertFalse(self.server.requests)

    def test_batch_reports_zero_cues_and_continues(self):
        invalid = Path(self.temp.name, "bad.srt")
        invalid.write_bytes(b"no subtitle")
        data, names = self.batch([invalid, self.make_source("ok.srt", "Valid")])
        self.assertEqual(names, ["ok.zh.srt"])
        self.assertEqual(data["Failed"], 1)
        self.assertEqual(len(self.server.requests), 1)
        self.assertFalse(invalid.with_name("bad.zh.srt").exists())

    def test_rbac_preflight_ignores_generic_key(self):
        self.server.replies.append((200, {"output": REPLY}))
        self.run_cli(LLM_AUTH_TYPE="azure-rbac", LLM_API_KEY="not-selected",
                     IDENTITY_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/identity",
                     IDENTITY_HEADER="local-test-only")
        (path, headers), _ = self.server.probes
        self.assertEqual(path, "/v1/models")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(self.server.requests[0][0]["Authorization"], "Bearer local-test-token")

    def test_claude_preflight_uses_claude_headers(self):
        self.check_route("/v1/messages", "/v1/models", "dummy", LLM_API_TYPE="claude",
                         LLM_ANTHROPIC_VERSION="custom")
        headers = self.server.probes[0][1]
        self.assertNotIn("Authorization", headers)
        self.assertEqual(headers["x-api-key"], "dummy")
        self.assertEqual(headers["anthropic-version"], "custom")

    def test_anonymous_claude_ignores_ambient_key(self):
        post, _ = self.check_route("/v1/messages", "/v1/models", "unselected", LLM_API_TYPE="claude",
                                   LLM_AUTH_TYPE="none")
        for headers in (post, self.server.probes[0][1]):
            self.assertNotIn("Authorization", headers)
            self.assertNotIn("x-api-key", headers)

    def test_cli_still_validates_provider_before_health_check(self):
        for setting in ("LLM_REASONING", "LLM_API_TYPE", "LLM_AUTH_TYPE"):
            with self.subTest(setting=setting):
                self.assertIn(setting, self.run_cli(expected=1, **{setting: "invalid"}))
        self.assertFalse(self.server.probes)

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

    def check_retry_guard(self, rejected, *, four_valid=False):
        count = 7 if four_valid else 6
        source = Path(self.temp.name, "six.srt")
        source.write_text("".join(
            f"{i}\n00:00:0{i},000 --> 00:00:0{i},500\nsource {i}\n\n" for i in range(1, count + 1)
        ), encoding="utf-8")
        # Only groups 2 through 5 have both preceding and following context.
        retry_text = "a longer but valid translation"
        replies = ["[1] a"] * (count - 2) + [rejected, "[1] " + retry_text, "[1] z"]
        self.server.replies.extend((200, {"output": text}) for text in replies)
        env = dict(PATH=os.environ["PATH"], HOME=self.temp.name,
                   LLM_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions",
                   LLM_AUTH_TYPE="none", SUBTITLEEXTRACTSLATOR_TEMPDIR=self.temp.name,
                   SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM="1")
        result = subprocess.run([CLI, "translate", "--input", source, "--output", self.out,
                                 "--lang", "zh", "--body-size", "1", "--cues-per-group", "1",
                                 "--llm-retry-count", "2", "--quiet"], env=env,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(len(self.server.requests), count + 1)
        if four_valid:
            self.assertEqual(result.returncode, 1)
            self.assertFalse(self.out.exists())
            self.assertIn("failed after 2 attempts", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.out.read_text("utf-8-sig").splitlines()[2::4],
                         ["a"] * 4 + [retry_text, "z"])

    def test_blank_numbered_reply_cannot_lower_guard_for_valid_retry(self):
        self.check_retry_guard("[1]")

    def test_empty_output_cannot_lower_guard_for_valid_retry(self):
        self.check_retry_guard("")

    def test_out_of_range_index_cannot_lower_guard_for_valid_retry(self):
        self.check_retry_guard("[2] ok")

    def test_unnumbered_output_cannot_lower_guard_for_valid_retry(self):
        self.check_retry_guard("hello")

    def test_four_valid_samples_still_limit_excessive_replies(self):
        self.check_retry_guard("[1] a longer but valid translation", four_valid=True)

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
