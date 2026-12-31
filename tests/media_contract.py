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


def sup_stream():
    def segment(code, body):
        return struct.pack(">2sIIBH", b"PG", 90000, 0, code, len(body)) + bytes(body)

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
        self.server.health.append(self.path)
        self.reply(200, {"data": [{"id": "local-vision", "state": "ready", "input_modalities": ["image"]}]})

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.messages.append(request)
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
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.server.health, self.server.messages, self.server.responses = [], [], []
        self.env = dict(os.environ, FFMPEG_BIN_DIR=str(root), SUBTITLEEXTRACTSLATOR_TEMPDIR=str(root),
                        LLM_MODEL="local-vision", LLM_AUTH_TYPE="none", LLM_RETRY_COUNT="2",
                        LLM_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions",
                        STREAM=str(self.source), CODEC="dvd_subtitle", PACKET_TIMES="1,3,39\n2.2,N/A,39\n")
        self.source.write_bytes(dvd_packet() * 2)

    def run_cli(self, *args):
        return subprocess.run([CLI, *args], env=self.env, capture_output=True, timeout=15, text=True)

    def extract(self):
        return self.run_cli("extract", "--input", self.source, "--out", self.output)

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

    def test_dvd_rejects_corrupt_timeline_before_ocr(self):
        self.env["PACKET_TIMES"] = "1,1,39\n"
        result = self.extract()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("size mismatch", result.stderr)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.server.health)

    def test_dvd_refuses_empty_ocr(self):
        self.server.responses = [(200, "[1]\n  ")]
        result = self.extract()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("empty text", result.stderr)
        self.assertFalse(self.output.exists())

    def test_pgs_reasoning_fallback(self):
        self.source.write_bytes(sup_stream())
        self.env["CODEC"] = "hdmv_pgs_subtitle"
        self.server.responses = [(400, ""), (400, ""), (200, [{"type": "text", "text": "Hello"}])]
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r.get("reasoning") for r in self.server.messages], ["off", "low", None])
        self.assertIn("00:00:01,000 --> 00:00:03,000\nHello", self.output.read_text("utf-8-sig"))

    def mcp_extract(self, responses):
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
                    self.assertEqual(message["method"], "sampling/createMessage")
                    self.assertEqual(message["params"]["maxTokens"], 512)
                    messages.append(message["params"]["messages"][0]["content"])
                    send(id=message["id"], result=dict(role="assistant", model="local-vision",
                                                      content=dict(type="text", text=text), stopReason="endTurn"))
                reply = json.loads(p.stdout.readline())
                self.assertEqual(reply["id"], 101)
                data = json.loads(reply["result"]["content"][0]["text"])
                self.assertTrue(data["ok"])
                self.assertNotIn("artifactDirectory", data["data"])
                self.assertNotIn("artifactManifestPath", data["data"])
                self.assertFalse(self.server.health)
                return messages
            finally:
                p.stdin.close()
                p.wait(timeout=17)
                timer.cancel()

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
