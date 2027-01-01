"""Full duplex MCP tests with a synthetic client, isolated from user settings."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("SUBTITLE_TEST_CLI", ROOT / "target/debug/subtitle-extractslator")


class McpContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out.srt"

    def launch(self, **config):
        self.p = subprocess.Popen([CLI, "--mode", "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, cwd=self.root, env={"PATH": os.environ["PATH"],
                                  "SUBTITLEEXTRACTSLATOR_TEMPDIR": str(self.root), "SUBTITLEEXTRACTSLATOR_MCP_LOG": "false", **config})
        timer = threading.Timer(20, self.p.kill)
        timer.start()
        self.addCleanup(timer.cancel)
        self.addCleanup(self.p.stdout.close)
        self.addCleanup(self.p.wait, 22)
        self.addCleanup(self.p.stdin.close)

    def send(self, **kwargs):
        print(json.dumps(dict(jsonrpc="2.0", **kwargs)), file=self.p.stdin, flush=True)

    def read(self):
        return json.loads(self.p.stdout.readline())

    def start(self, caps, **config):
        self.launch(**config)
        self.send(id=100, method="initialize", params=dict(protocolVersion="2025-06-18",
                  capabilities=caps, clientInfo=dict(name="smoke", version="1")))
        self.assertEqual(self.read()["id"], 100)
        self.send(method="notifications/initialized")

    def translate(self):
        self.send(id=101, method="tools/call", params=dict(name="translate", arguments=dict(
            input=str(ROOT / "samples/demo.en.srt"), output=str(self.out), lang="zh", llmRetryCount=1)))

    def body(self):
        response = self.read()
        self.assertEqual(response["id"], 101)
        return json.loads(response["result"]["content"][0]["text"])

    def test_zero_cues_fails_without_sampling(self):
        self.start({"sampling": {}})
        self.out.write_bytes(b"previous")
        source = self.root / "broken.srt"
        source.write_bytes(b"no times or cues")
        self.send(id=101, method="tools/call", params=dict(name="translate", arguments=dict(
            input=str(source), output=str(self.out), lang="zh")))
        self.assertEqual(self.body()["error"]["code"], "tool_execution_failed")
        self.assertEqual(self.out.read_bytes(), b"previous")

    def sample_with_http_settings(self, **config):
        self.start({"sampling": {}}, LLM_MODEL="test-model", LLM_SYSTEM_PROMPT="test-system",
                   LLM_MAX_TOKENS="123", LLM_ENDPOINT="invalid-url", **config)
        self.translate()
        request = self.read()
        self.assertEqual(request.get("method"), "sampling/createMessage")
        params = request["params"]
        self.assertEqual(params["maxTokens"], 123)
        self.assertEqual(params["modelPreferences"]["hints"][0]["name"], "test-model")
        self.assertEqual(params["systemPrompt"], "test-system")
        self.send(id=request["id"], result=dict(role="assistant", model="local",
                  content=dict(type="text", text="[1] First\n[2] Second")))
        self.assertTrue(self.body()["ok"])
        self.assertIn("Second", self.out.read_text("utf-8-sig"))

    def test_sampling_without_http_key(self):
        self.sample_with_http_settings(LLM_AUTH_TYPE="key")

    def test_sampling_without_supported_http_api(self):
        self.sample_with_http_settings(LLM_API_TYPE="custom")

    def test_sampling_ignores_http_reasoning(self):
        self.sample_with_http_settings(LLM_REASONING="unknown")

    def test_missing_capability_cannot_request_sample(self):
        self.start({})
        self.translate()
        self.assertEqual(self.body()["error"]["code"], "tool_execution_failed")
        self.assertFalse(self.out.exists())

    def test_client_rejects_sampling(self):
        self.start({"sampling": {}})
        self.translate()
        self.send(id=self.read()["id"], error={"code": -32603, "message": "Declined"})
        self.assertFalse(self.body()["ok"])
        self.assertFalse(self.out.exists())

    def test_ping_during_sampling_and_compact_result(self):
        self.start({"sampling": {}})
        self.translate()
        request = self.read()
        self.assertEqual(request["method"], "sampling/createMessage")
        self.assertEqual(request["params"]["messages"][0]["content"]["type"], "text")
        self.send(id=102, method="ping", params={})
        self.assertEqual(self.read()["id"], 102)
        self.send(id=request["id"], result=dict(role="assistant", model="local",
                  content=dict(type="text", text="[1] 你好\n[2] 好吗？")))
        data = self.body()["data"]
        self.assertEqual(data["groups"], [])
        self.assertNotIn("muxedOutputPath", data)
        self.assertEqual(self.out.read_text("utf-8-sig").splitlines(),
                         ["1", "00:00:01,000 --> 00:00:03,000", "你好", "",
                          "2", "00:00:05,000 --> 00:00:07,000", "好吗？", ""])

    def test_parallel_samples_in_reverse_reply_order(self):
        self.start({"sampling": {}})
        self.send(id=101, method="tools/call", params=dict(name="translate", arguments=dict(
            input=str(ROOT / "samples/demo.en.srt"), output=str(self.out), lang="zh",
            llmRetryCount=1, cuesPerGroup=1, bodySize=1)))
        samples = [self.read(), self.read()]
        self.assertNotEqual(samples[0]["id"], samples[1]["id"])
        for request in reversed(samples):
            self.assertEqual(request["method"], "sampling/createMessage")
            prompt = request["params"]["messages"][0]["content"]["text"]
            response = "你好" if "[1]\tHello there." in prompt else "好吗？"
            self.send(id=request["id"], result=dict(role="assistant", model="local",
                      content=dict(type="text", text="[1] " + response)))
        self.assertTrue(self.body()["ok"])
        self.assertEqual(self.out.read_text("utf-8-sig").splitlines()[2::4], ["你好", "好吗？"])

    def sample_blocks(self, blocks):
        self.start({"sampling": {}})
        self.translate()
        self.send(id=self.read()["id"], result=dict(role="assistant", model="local",
                  content=[dict(type="text", text=b) for b in blocks]))
        return self.body()["ok"]

    def test_zero_width_retry_exhaustion_preserves_previous_file(self):
        self.out.write_bytes(b"previous")
        self.start({"sampling": {}})
        self.send(id=101, method="tools/call", params=dict(name="translate", arguments=dict(
            input=str(ROOT / "samples/demo.en.srt"), output=str(self.out), lang="zh", llmRetryCount=2)))
        for _ in range(2):
            request = self.read()
            self.assertEqual(request.get("method"), "sampling/createMessage")
            self.send(id=request["id"], result=dict(role="assistant", model="local",
                      content=dict(type="text", text="[1] valid\n[2] \u200b\ufeff")))
        self.assertFalse(self.body()["ok"])
        self.assertEqual(self.out.read_bytes(), b"previous")

    def translate_with_blank_source(self, reply):
        source = self.root / "unordered.srt"
        source.write_text("2\n00:00:01,000 --> 00:00:02,000\nfirst\n\n"
                          "1\n00:00:04,000 --> 00:00:05,000\n\n", encoding="utf-8")
        self.start({"sampling": {}})
        self.send(id=101, method="tools/call", params=dict(name="translate", arguments=dict(
            input=str(source), output=str(self.out), lang="zh", llmRetryCount=1)))
        request = self.read()
        self.assertIn("[2]\tfirst", request["params"]["messages"][0]["content"]["text"])
        self.send(id=request["id"], result=dict(role="assistant", model="local",
                  content=dict(type="text", text=reply)))
        return self.body()["ok"]

    def test_last_duplicate_cannot_erase_nonblank_source(self):
        self.assertFalse(self.translate_with_blank_source("[1] context\n[2] valid\n[2]"))
        self.assertFalse(self.out.exists())

    def test_blank_source_can_remain_blank_in_prompt_order(self):
        self.assertTrue(self.translate_with_blank_source("[1]\n[2] translated"))
        self.assertEqual(self.out.read_text("utf-8-sig"),
                         "1\n00:00:04,000 --> 00:00:05,000\n\n\n"
                         "2\n00:00:01,000 --> 00:00:02,000\ntranslated\n\n")

    def test_leading_blank_block(self):
        self.assertTrue(self.sample_blocks([" " * 65536, "[1] 好\n[2] 好"]))

    def test_trailing_blank_block(self):
        self.assertTrue(self.sample_blocks(["[1] 好\n[2] 好", "\t" * 65536]))

    def test_interleaved_blank_block(self):
        self.assertTrue(self.sample_blocks(["[1] 好", "\n" * 65536, "[2] 好"]))

    def test_only_blank_blocks(self):
        self.assertFalse(self.sample_blocks(["", "  "]))
        self.assertFalse(self.out.exists())

    def missing_path(self, path):
        self.start({"sampling": {}})
        self.send(id=101, method="tools/call", params=dict(name="translate", arguments=dict(
            input=str(path), output=str(self.out), lang="zh", llmRetryCount=1)))
        return self.body()["error"]["message"]

    def test_missing_parent(self):
        path = self.root / "absent" / "test.srt"
        self.assertEqual(self.missing_path(path), f"Could not find a part of the path '{path}'.")

    def test_missing_leaf(self):
        path = self.root / "absent.srt"
        self.assertEqual(self.missing_path(path), f"Could not find file '{path}'.")

    def test_missing_output_parent(self):
        self.out = self.root / "absent" / "nested" / "test.srt"
        self.start({"sampling": {}})
        self.translate()
        self.send(id=self.read()["id"], result=dict(role="assistant", model="local",
                  content=dict(type="text", text="[1] 你好\n[2] 好吗？")))
        self.assertEqual(self.body()["error"]["message"], f"Could not find a part of the path '{self.out}'.")

    def test_preserve_config(self):
        self.start({})
        cfg = self.root / "mcp.json"
        cfg.write_text('{"existing": 1, "servers":{"test":{"env":{"KEEP":"ok"}}}}')
        for name in ("ffmpeg", "ffprobe"):
            (self.root / name).touch()
        self.send(id=101, method="tools/call", params=dict(name="ffmpeg_set_bin_dir", arguments=dict(
            binDir=str(self.root), mcpConfigPath=f" {cfg} ", mcpServerName=" test ")))
        self.assertTrue(self.body()["data"]["persistedToMcpConfig"])
        self.assertEqual(json.loads(cfg.read_text("utf-8-sig")), dict(existing=1, servers=dict(
            test=dict(env=dict(KEEP="ok", FFMPEG_BIN_DIR=str(self.root))))))


if __name__ == "__main__":
    unittest.main()
