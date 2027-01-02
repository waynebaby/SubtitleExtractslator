"""Exercise FFmpeg subprocess handling and bitmap OCR using generated fixtures."""
import json
import os
import struct
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("SUBTITLE_TEST_CLI", ROOT / "target/debug/subtitle-extractslator")

# FFprobe is emulated only at the process boundary. Data and SUP payloads are
# decoded by the real apphost. FFmpeg copies a synthetic stream byte-for-byte.
PROBE = """#!/bin/sh
case "$*" in
    *subtitle=*) printf '%s' "$FRAME_TIMES";;
    *packet=*) printf '%s' "$PACKET_TIMES";;
    *format=duration*) printf '%s' "$DURATION";;
    *) printf '{"streams":[{"index":4,"codec_name":"%s","tags":{"language":"eng"}}]}' "$CODEC";;
esac
"""
DUMP = """#!/bin/sh
for arg in "$@"; do out=$arg; done
cp "$STREAM" "$out"
"""


def dvd_packet():
    # 64x4, two interleaved fields, all-opaque SD palette.
    return bytes([0, 39, 0, 16] + [15, 196] * 2 + [0, 3] * 4 +
                 [0, 0, 0, 16, 3, 50, 16, 4, 255, 255, 5, 0, 0, 63, 0, 0, 3, 6, 0, 4, 0, 8, 255])


def sup_stream(pts=90000):
    def segment(code, body):
        return struct.pack(">2sIIBH", b"PG", pts, 0, code, len(body)) + bytes(body)

    return (segment(0x14, [0, 0, 1, 255, 128, 128, 255]) +
            segment(0x15, [0, 0, 0, 192, 0, 0, 8, 0, 2, 0, 1, 1, 1, 0, 0]) +
            segment(0x16, [0, 2, 0, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0]) +
            segment(0x80, []))


class Vision(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/identity?"):
            self.server.identity = self.headers
            self.reply(200, {"access_token": "local-ocr-token", "expires_on": "4070908800",
                             "token_type": "Bearer", "resource": "https://model.invalid"})
            return
        self.server.health.append(self.path)
        self.server.headers.append(self.headers)
        self.reply(200, {"data": [{"id": "local-vision", "state": "ready", "input_modalities": ["image"]}]})

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.messages.append(request)
        self.server.headers.append(self.headers)
        if getattr(self.server, "required_auth", None) and self.headers.get("Authorization") != self.server.required_auth:
            self.reply(401, {"error": "missing test authorization"})
            return
        status, text = self.server.responses.pop(0)
        self.reply(status, {"choices": [{"message": {"content": text}}]})


@unittest.skipUnless(os.name == "posix", "POSIX subprocess fixtures")
class MediaContract(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.source = root / "movie test.mkv"
        self.output = root / "result.srt"
        self.source.touch()
        for name, script in [("ffmpeg", DUMP), ("ffprobe", PROBE)]:
            path = root / name
            path.write_text(script)
            path.chmod(0o700)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Vision)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.server.health, self.server.messages, self.server.responses = [], [], []
        self.server.headers = []
        self.env = dict(PATH=os.environ["PATH"], FFMPEG_BIN_DIR=str(root), SUBTITLEEXTRACTSLATOR_TEMPDIR=str(root),
                        LLM_MODEL="local-vision", LLM_AUTH_TYPE="none", LLM_RETRY_COUNT="2",
                        LLM_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions",
                        STREAM=str(self.source), CODEC="dvd_subtitle", PACKET_TIMES="1,3,39\n2.2,N/A,39\n")
        self.source.write_bytes(dvd_packet() * 2)

    def run_cli(self, *args):
        return subprocess.run([CLI, *args], env=self.env, capture_output=True, timeout=15, text=True)

    def extract(self):
        return self.run_cli("extract", "--input", self.source, "--out", self.output)

    def test_dvd_key_on_both_health_and_generation(self):
        self.env.update(LLM_AUTH_TYPE="key", LLM_API_KEY="dummy-vision")
        self.server.required_auth = "Bearer dummy-vision"
        self.server.responses = [(200, "[1]\nTest")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([h.get("Authorization") for h in self.server.headers], ["Bearer dummy-vision"] * 2)
        self.assertNotIn("dummy-vision", result.stdout + result.stderr)

    def test_pgs_preserves_inferred_credential_through_reasoning_retry(self):
        self.source.write_bytes(sup_stream())
        self.env.pop("LLM_AUTH_TYPE")
        self.env.update(CODEC="hdmv_pgs_subtitle", OPENAI_API_KEY="dummy-pgs")
        self.server.required_auth = "Bearer dummy-pgs"
        self.server.responses = [(400, ""), (200, "OK")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([h.get("Authorization") for h in self.server.headers], ["Bearer dummy-pgs"] * 3)
        self.assertEqual([m["reasoning"] for m in self.server.messages], ["off", "low"])

    def test_dvd_azure_identity_token_is_used_only_for_model_requests(self):
        self.env.update(LLM_AUTH_TYPE="azure-rbac", LLM_AZURE_SCOPE="https://model.invalid/.default",
                        IDENTITY_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/identity",
                        IDENTITY_HEADER="local-only")
        self.server.required_auth = "Bearer local-ocr-token"
        self.server.responses = [(200, "[1]\nOK")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.identity["X-IDENTITY-HEADER"], "local-only")
        self.assertNotIn("Authorization", self.server.identity)
        self.assertEqual([h.get("Authorization") for h in self.server.headers], ["Bearer local-ocr-token"] * 2)
        for h in self.server.headers:
            self.assertNotIn("X-IDENTITY-HEADER", h)

    def test_key_mode_requires_an_openai_credential_before_ocr(self):
        self.env.update(LLM_AUTH_TYPE="key", ANTHROPIC_API_KEY="other-provider")
        result = self.extract()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires LLM_API_KEY or OPENAI_API_KEY", result.stderr)
        self.assertFalse(self.server.headers)
        self.assertFalse(self.output.exists())

    def test_ocr_none_ignores_key_for_both_calls(self):
        self.env.update(LLM_AUTH_TYPE="none", LLM_API_KEY="unused")
        self.check_anonymous_ocr()

    def test_secondary_ocr_url_never_receives_translation_key(self):
        self.env.update(LLM_AUTH_TYPE="key", LLM_API_KEY="translation-only",
                        SUBTITLEEXTRACTSLATOR_BITMAP_OCR_ENDPOINT=self.env.pop("LLM_ENDPOINT"))
        self.check_anonymous_ocr()

    def check_anonymous_ocr(self):
        self.server.responses = [(200, "[1]\nOK")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.server.headers), 2)
        for h in self.server.headers:
            for header in ("Authorization", "api-key", "x-api-key"):
                self.assertNotIn(header, h)

    def test_dvd_duplicate_timeline_and_retry(self):
        self.server.responses = [(200, "missing markers"), (200, "[1]\nline one\nline two")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.health, ["/v1/models"])
        manifest = json.loads(Path(json.loads(result.stdout)["ArtifactManifestPath"]).read_bytes())
        self.assertEqual((manifest["PacketCount"], manifest["UniqueImageCount"]), (2, 1))
        content = self.server.messages[-1]["messages"][0]["content"]
        self.assertEqual(len(content), 2)
        self.assertIn("invalid", content[0]["text"])
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,iVBOR"))
        srt = self.output.read_text("utf-8-sig")
        self.assertIn("00:00:01,000 --> 00:00:02,200", srt)
        self.assertIn("00:00:02,200 --> 00:00:04,200", srt)
        self.assertEqual(srt.count("line one\nline two"), 2)

    def frame_times(self, *frames):
        self.env["FRAME_TIMES"] = json.dumps({"frames": [
            {"pts_time": str(start), "start_display_time": low, "end_display_time": high}
            for start, low, high in frames
        ]})

    def test_dvd_joins_split_display_with_backward_pts(self):
        self.source.write_bytes(dvd_packet())
        self.env["PACKET_TIMES"] = "1.009,N/A,20\n1.000,N/A,19\n"
        self.frame_times((1, 0, 2696))
        self.server.responses = [(200, "[1]\njoined")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads(Path(json.loads(result.stdout)["ArtifactManifestPath"]).read_bytes())
        self.assertEqual((manifest["PacketCount"], manifest["DecodedImageCount"]), (2, 1))
        self.assertEqual(self.output.read_text("utf-8-sig").strip(),
                         "1\n00:00:01,000 --> 00:00:03,696\njoined")

    def test_dvd_three_fragments_and_one_whole_preserve_distinct_cues(self):
        self.env["PACKET_TIMES"] = "1,N/A,11\n1.1,N/A,17\n1.2,N/A,11\n3,1,39\n"
        self.frame_times((1.2, 100, 5000), (3, 0, 1000))
        self.server.responses = [(200, "[1]\nrepeat")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        cues = self.output.read_text("utf-8-sig").strip().split("\n\n")
        self.assertEqual(cues, ["1\n00:00:01,300 --> 00:00:03,000\nrepeat",
                                "2\n00:00:03,000 --> 00:00:04,000\nrepeat"])
        self.assertEqual(len(self.server.messages[0]["messages"][0]["content"]), 2)

    def test_dvd_fragment_bounds_must_match_exactly(self):
        for cut in (38, 40):
            with self.subTest(cut=cut):
                self.source.write_bytes((dvd_packet() * 2)[:cut])
                self.env["PACKET_TIMES"] = f"1,1,20\n1,1,{cut-20}\n"
                self.frame_times((1, 0, 1000))
                result = self.extract()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("fragment", result.stderr.lower())
                self.assertFalse(self.output.exists())
                self.assertFalse(self.server.health)

    def test_dvd_fragment_frame_count_and_timestamp_must_match(self):
        self.source.write_bytes(dvd_packet())
        self.env["PACKET_TIMES"] = "1,0,20\n1.1,0,19\n"
        for frames in [[], [(9, 0, 500)], [(1, 0, 500), (1.1, 0, 500)]]:
            with self.subTest(frames=frames):
                self.frame_times(*frames)
                result = self.extract()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("frame", result.stderr.lower())
                self.assertFalse(self.output.exists())
                self.assertFalse(self.server.health)

    def test_dvd_out_of_order_packets_keep_text_bound_to_image(self):
        second = bytearray(dvd_packet() + b"\0")
        second[1] = len(second)
        second[9] = 0
        self.source.write_bytes(dvd_packet() + second)
        self.env["PACKET_TIMES"] = "5,1,39\n2,1,40\n"
        self.server.responses = [(200, "[1]\nlater\n[2]\nearlier")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        cues = self.output.read_text("utf-8-sig").strip().split("\n\n")
        self.assertEqual(cues, ["1\n00:00:02,000 --> 00:00:03,000\nearlier",
                                "2\n00:00:05,000 --> 00:00:06,000\nlater"])

    def test_dvd_rejects_corrupt_timeline_before_ocr(self):
        self.env["PACKET_TIMES"] = "1,1,39\n"
        result = self.extract()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("size mismatch", result.stderr)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.server.health)

    def test_dvd_retries_blank_block_before_fanning_out_duplicates(self):
        self.server.responses = [(200, "[1]\n  "), (200, "[1]\nRecovered")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.server.messages), 2)
        self.assertEqual(self.output.read_text("utf-8-sig").splitlines()[2::4], ["Recovered"] * 2)

    def test_dvd_blank_retry_exhaustion_preserves_prior_file(self):
        self.output.write_bytes(b"prior")
        self.server.responses = [(200, "[1]\n\t")] * 2
        result = self.extract()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("empty text", result.stderr)
        self.assertEqual(len(self.server.messages), 2)
        self.assertEqual(self.output.read_bytes(), b"prior")

    def test_dvd_one_blank_block_retries_whole_batch_in_order(self):
        second = bytearray(dvd_packet() + b"\0")
        second[1] = len(second)
        second[9] = 0
        self.source.write_bytes(dvd_packet() + second)
        self.env["PACKET_TIMES"] = "1,1,39\n2,1,40\n"
        self.server.responses = [(200, "[1]\npartial\n[2]\n "), (200, "[1]\nFirst\n[2]\nSecond")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.server.messages), 2)
        self.assertEqual(self.output.read_text("utf-8-sig").splitlines()[2::4], ["First", "Second"])

    def check_last_dvd_error(self, body, message):
        self.server.responses = [(503, "busy"), (200, body)]
        result = self.extract()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.server.messages), 2)
        self.assertIn(message, result.stderr)
        self.assertNotIn("503", result.stderr.split("Last error: ")[-1].splitlines()[0])
        self.assertFalse(self.output.exists())

    def test_dvd_latest_error_has_no_markers(self):
        self.check_last_dvd_error("hello", "no numbered blocks")

    def test_dvd_latest_error_has_wrong_number(self):
        self.check_last_dvd_error("[2] extra", "image numbers [1] are missing")

    def test_dvd_latest_error_has_blank_block(self):
        self.check_last_dvd_error("[1]  ", "empty text")

    def test_dvd_cli_preserves_literal_marker_and_first_block(self):
        self.server.responses = [(200, "[1]\n(empty)\n[1]\nignored")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.output.read_text("utf-8-sig").splitlines()[2::4], ["(empty)"] * 2)

    def test_dvd_refuses_empty_ocr(self):
        self.server.responses = [(200, "[1]\n  ")] * 2
        result = self.extract()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("empty text", result.stderr)
        self.assertFalse(self.output.exists())

    def extract_raw_sup(self, name, *starts):
        # Real FFmpeg, so the test detects its input timestamp normalization.
        self.env.pop("FFMPEG_BIN_DIR")
        self.source = self.source.with_name(name)
        self.source.write_bytes(b"".join(sup_stream(pts) for pts in starts))
        self.server.responses = [(200, "Visible") for _ in starts]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.output.read_text("utf-8-sig").strip().split("\n\n")

    def pgs_track(self, count):
        self.env["CODEC"] = "hdmv_pgs_subtitle"
        self.source.write_bytes(b"".join(sup_stream(i * 90000) for i in range(1, count + 1)))

    def assert_pgs_coverage(self, total, emitted):
        cues = self.output.read_text("utf-8-sig").strip().split("\n\n")
        self.assertEqual(len(cues), emitted)
        self.assertEqual(cues[-1].splitlines()[0], str(emitted))
        self.assertTrue(cues[-1].splitlines()[1].startswith(
            f"{emitted // 3600:02}:{emitted // 60 % 60:02}:{emitted % 60:02},000 --> "))
        manifest, = self.source.parent.glob("pgs/*/manifest.json")
        data = json.loads(manifest.read_bytes())
        self.assertEqual(data["ImageCount"], total)
        self.assertEqual(len(json.loads(Path(data["TimelinePath"]).read_bytes())), total)

    def test_pgs_limit_cli_default_includes_frame_161(self):
        self.pgs_track(161)
        self.server.responses = [(200, "Visible")] * 161
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.server.messages), 161)
        self.assertNotIn("PGS cue count capped for OCR", result.stderr)
        self.assert_pgs_coverage(161, 161)

    def test_pgs_limit_mcp_default_covers_episode(self):
        self.pgs_track(1201)
        self.mcp_extract(["Visible"] * 1201)
        self.assert_pgs_coverage(1201, 1201)

    def test_pgs_limit_nonpositive_uses_new_default(self):
        self.pgs_track(161)
        self.env["SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES"] = "0"
        self.mcp_extract(["Visible"] * 161)
        self.assert_pgs_coverage(161, 161)

    def test_pgs_limit_accepts_override_above_2000(self):
        self.pgs_track(2001)
        self.env["SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES"] = "5000"
        self.mcp_extract(["Visible"] * 2001)
        self.assert_pgs_coverage(2001, 2001)

    def test_pgs_limit_lower_override_keeps_full_timeline(self):
        self.pgs_track(4)
        self.server.responses = [(200, "Visible")] * 4
        result = self.run_cli("extract", "--input", self.source, "--out", self.output,
                              "--env", "SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES=3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.server.messages), 3)
        self.assertIn("PGS cue count capped for OCR. total=4 cap=3", result.stderr)
        self.assert_pgs_coverage(4, 3)

    def test_pgs_raw_delayed_first_display(self):
        self.assertEqual(self.extract_raw_sup("delayed.sup", 679846 * 90),
                         ["1\n00:11:19,846 --> 00:11:21,846\nVisible"])

    def test_pgs_raw_fractional_display(self):
        self.assertEqual(self.extract_raw_sup("fractional.sup", 6072),
                         ["1\n00:00:00,067 --> 00:00:02,067\nVisible"])

    def test_pgs_raw_uppercase_extension_and_multiple_displays(self):
        self.assertEqual(self.extract_raw_sup("multiple frames.SUP", 90000, 315000),
                         ["1\n00:00:01,000 --> 00:00:03,500\nVisible",
                          "2\n00:00:03,500 --> 00:00:05,500\nVisible"])

    def test_pgs_reasoning_fallback(self):
        self.source.write_bytes(sup_stream())
        self.env["CODEC"] = "hdmv_pgs_subtitle"
        self.server.responses = [(400, ""), (400, ""), (200, [{"type": "text", "text": "Hello"}])]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r.get("reasoning") for r in self.server.messages], ["off", "low", None])
        self.assertIn("00:00:01,000 --> 00:00:03,000\nHello", self.output.read_text("utf-8-sig"))

    def mcp_extract(self, responses, expect_error=False):
        with subprocess.Popen([CLI, "--mode", "mcp"], env=self.env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as p:
            timer = threading.Timer(15, p.kill)
            timer.start()
            try:
                def send(**msg):
                    print(json.dumps(dict(jsonrpc="2.0", **msg)), file=p.stdin, flush=True)

                send(id=100, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={"sampling": {}},
                                                             clientInfo=dict(name="test", version="1")))
                self.assertEqual(json.loads(p.stdout.readline())["id"], 100)
                send(method="notifications/initialized")
                send(id=101, method="tools/call",
                     params=dict(name="extract", arguments=dict(input=str(self.source), output=str(self.output))))
                messages = []
                for text in responses:
                    message = json.loads(p.stdout.readline())
                    self.assertEqual(message.get("method"), "sampling/createMessage",
                                     f"Expected another OCR sample after {len(messages)} images")
                    self.assertEqual(message["params"]["maxTokens"], 512)
                    messages.append(message["params"]["messages"][0]["content"])
                    send(id=message["id"], result=dict(role="assistant", model="local-vision",
                                                      content=dict(type="text", text=text), stopReason="endTurn"))
                reply = json.loads(p.stdout.readline())
                self.assertEqual(reply["id"], 101)
                data = json.loads(reply["result"]["content"][0]["text"])
                if expect_error:
                    self.assertFalse(data["ok"])
                    self.assertEqual(data["error"]["code"], "tool_execution_failed")
                    self.assertFalse(self.server.health)
                    return messages
                self.assertTrue(data["ok"])
                self.assertNotIn("artifactDirectory", data["data"])
                self.assertNotIn("artifactManifestPath", data["data"])
                self.assertFalse(self.server.health)
                return messages
            finally:
                p.stdin.close()
                p.wait(timeout=17)
                timer.cancel()

    def test_dvd_http_retries_zero_width_text(self):
        self.server.responses = [(200, "[1] \u200b\ufeff"), (200, "[1] A\u200dB")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.server.messages), 2)
        self.assertEqual(self.output.read_text("utf-8-sig").count("A\u200dB"), 2)

    def test_dvd_mcp_zero_width_exhaustion_preserves_output(self):
        self.output.write_bytes(b"original")
        self.mcp_extract(["\u200c", " \u200d "], expect_error=True)
        self.assertEqual(self.output.read_bytes(), b"original")

    def test_pgs_skips_invisible_frame_preserving_next_start(self):
        self.env.pop("FFMPEG_BIN_DIR")
        self.env["SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM"] = "1"
        self.source = self.source.with_name("mixed.sup")
        self.source.write_bytes(sup_stream(90000) + sup_stream(315000))
        self.server.responses = [(200, "\u200b \ufeff"), (200, "Visible")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.output.read_text("utf-8-sig").strip(),
                         "1\n00:00:03,500 --> 00:00:05,500\nVisible")

    def test_pgs_mcp_only_invisible_fails_with_one_sample(self):
        self.source.write_bytes(sup_stream())
        self.env["CODEC"] = "hdmv_pgs_subtitle"
        self.mcp_extract(["\u200c\u200d"], expect_error=True)
        self.assertFalse(self.output.exists())

    def test_dvd_removes_invisible_lines_before_limit(self):
        self.server.responses = [(200, "[1]\n\u200b\n\u200c\n\ufeff\nVisible")]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.output.read_text("utf-8-sig").splitlines()[2::4], ["Visible"] * 2)

    def test_mcp_pgs_single_text_block(self):
        self.source.write_bytes(sup_stream())
        self.env["CODEC"] = "hdmv_pgs_subtitle"
        (block,) = self.mcp_extract(["Hello"])
        self.assertEqual(block["type"], "text")
        self.assertIn("data:image/png;base64,iVBOR", block["text"])

    def test_mcp_dvd_image_block(self):
        (blocks,) = self.mcp_extract(["Hello"])
        self.assertEqual([block["type"] for block in blocks], ["text", "image"])
        self.assertEqual(blocks[1]["mimeType"], "image/png")
        self.assertTrue(blocks[1]["data"].startswith("iVBOR"))

    def test_mcp_dvd_retry_empty(self):
        first, second = self.mcp_extract(["(empty)", "Recovered"])
        self.assertEqual(first, second)
        self.assertEqual(self.output.read_text("utf-8-sig").count("Recovered"), 2)

    def check_bom(self, bom, encoding):
        data = "1\n00:00:01,000 --> 00:00:02,500\nHi\n"
        self.output.write_bytes(bom + data.encode(encoding))
        self.env["DURATION"] = "2.5"
        result = self.run_cli("subtitle-timing-check", "--input", self.source, "--subtitle", self.output)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["SubtitleCueCount"], 1)
        self.assertEqual(report["SubtitleLastCueSeconds"], 2.5)

    def test_bom_utf16le(self):
        self.check_bom(b"\xff\xfe", "utf-16-le")

    def test_bom_utf16be(self):
        self.check_bom(b"\xfe\xff", "utf-16-be")

    def test_bom_utf32le(self):
        self.check_bom(b"\xff\xfe\x00\x00", "utf-32-le")

    def test_ffmpeg_override_diagnostic(self):
        self.env["SUBTITLEEXTRACTSLATOR_CLI_LOG"] = "false"
        result = self.run_cli("probe", "--input", self.source, "--lang", "eng")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[ffmpeg-bootstrap] Using FFmpeg from FFMPEG_BIN_DIR: " + self.env["FFMPEG_BIN_DIR"], result.stderr)

    def test_ffmpeg_bootstrap_only_once(self):
        self.env["CODEC"] = "subrip"
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count("[ffmpeg-bootstrap]"), 1)

    def test_ffmpeg_process_error_quotes_path(self):
        ffprobe = self.source.parent / "ffprobe"
        ffprobe.write_text("#!/bin/sh\necho 'fixture process error' >&2\nexit 1\n")
        result = self.run_cli("probe", "--input", self.source, "--lang", "eng")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f'-of json "{self.source}")', result.stderr)
        self.assertIn("fixture process error", result.stderr)

    def test_timing_threshold(self):
        self.output.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n")
        for t, verdict in [("601.999", "duration_close_enough"), ("602", "duration_too_far")]:
            self.env["DURATION"] = t
            result = self.run_cli("subtitle-timing-check", "--input", self.source, "--subtitle", self.output)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["Verdict"], verdict)


if __name__ == "__main__":
    unittest.main()
