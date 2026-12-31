"""Run the same isolated CLI contracts against either the C# or Rust executable."""
import json
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

EXE = Path(sys.argv[1]).resolve() if __name__ == "__main__" else None
LOGIN = ("subtitle", "auth", "login", "--api-key", "fixture-key", "--username", "fixture-user",
         "--password", "fixture-password", "--opensubtitles-user-agent", "Fixture/1.0")
SEARCH = ("opensubtitles-search", "--input", "movie.mkv", "--lang", "en",
          "--search-query-primary", "A B", "--search-query-normalized", "Movie")
DOWNLOAD = ("opensubtitles-download", "--input", "movie.mkv", "--lang", "en",
            "--output", "subs/test.srt")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.headers.get("Transfer-Encoding") == "chunked":
            while size := int(self.rfile.readline(), 16):
                body += self.rfile.read(size)
                self.rfile.readline()
            self.rfile.readline()
        self.server.requests.append((self.command, url.path, parse_qs(url.query),
                                     self.headers, json.loads(body) if body else None))
        code, data = self.server.replies.pop(0) if self.server.replies else (500, {})
        payload = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Retry-After", "1")
        self.end_headers()
        self.wfile.write(payload)

    do_POST = do_GET


class OpenSubtitles(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        (self.root / "movie.mkv").touch()
        (self.root / "Library/Application Support").mkdir(parents=True)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.requests = []
        self.server.replies = []
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}"
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def command(self, *args, error=None, **env):
        child = dict(os.environ)
        child.pop("OPENSUBTITLES_MOCK", None)
        for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_DATA_HOME", "TMPDIR", "TMP", "TEMP"):
            child[key] = str(self.root)
        child.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1", **env)
        result = subprocess.run([EXE, *args], env=child, cwd=self.root, capture_output=True,
                                text=True, stdin=subprocess.DEVNULL, timeout=15)
        self.assertEqual(result.returncode, int(error is not None), result.stderr)
        if error:
            self.assertIn(error, result.stderr)
            return None
        return json.loads(result.stdout)

    def login(self):
        self.server.replies.append((200, {"token": "fixture-token"}))
        result = self.command(*LOGIN, "--opensubtitles-endpoint", self.endpoint)
        cache = Path(result["CachePath"])
        self.assertTrue(cache.is_relative_to(self.root))
        self.assertEqual(result["Action"], "login")
        self.assertTrue(result["Ok"] and result["HasAuth"])
        self.assertEqual(self.server.requests[0][4], {"username": "fixture-user", "password": "fixture-password"})
        return cache

    def test_auth_lifecycle(self):
        self.assertFalse(self.command("subtitle", "auth", "status")["HasAuth"])
        self.command("subtitle", "auth", "login", error="Non-interactive mode cannot prompt")
        self.command("subtitle", "auth", "aquire", error="Run subtitle auth login")
        cache = self.login()
        self.assertEqual(json.loads(cache.read_text())["Endpoint"], self.endpoint)
        self.assertTrue(self.command("subtitle", "auth", "status")["HasAuth"])
        self.server.replies.append((200, {"token": "fixture-token"}))
        self.assertEqual(self.command("subtitle", "auth", "aquire")["Action"], "aquire")
        self.assertFalse(self.command("subtitle", "auth", "clear")["HasAuth"])
        self.assertFalse(cache.exists())
        self.assertEqual(len(self.server.requests), 2)

    def test_login_validation_before_write(self):
        for response in ((403, {}), (200, {})):
            self.server.replies.append(response)
            self.command(*LOGIN, "--opensubtitles-endpoint", self.endpoint, error="Run subtitle auth login")
            self.assertFalse(self.command("subtitle", "auth", "status")["HasAuth"])

    def test_mock_after_auth(self):
        self.command(*SEARCH, OPENSUBTITLES_MOCK="1", error="Run subtitle auth login")
        self.login()
        result = self.command(*SEARCH, OPENSUBTITLES_MOCK="1")
        self.assertEqual(result["Candidates"], [dict(Rank=1, Language="en", Score=0.92, Name="movie.en.srt",
                                                     Source="mock-source", DownloadUrl=None, FileId=None)])
        self.assertEqual(len(self.server.requests), 1)

    def test_rate_limit_ranking_and_aliases(self):
        self.login()
        self.server.replies.extend([
            (200, {"token": "fixture-token"}), (429, {}),
            (200, {"data": [{"attributes": {"files": [{"file_id": 45}], "release": "Movie", "ratings": "4.3"}}]}),
            (200, {"data": [{"attributes": {"files": [{"file_id": "45"}], "ratings": 99}},
                            {"attributes": {"download_count": 10, "feature_details": {
                                "title": "Title", "season_number": 1, "episode_number": 2, "year": 2000}}}]})])
        rows = self.command(*SEARCH)["Candidates"]
        self.assertEqual([(r["Rank"], r["Name"], r["FileId"]) for r in rows],
                         [(1, "Title S1E2 (2000)", None), (2, "Movie", "45")])
        self.assertEqual([r[2]["languages"] for r in self.server.requests[2:]], [["en"], ["en"], ["eng"]])
        for _, _, query, headers, _ in self.server.requests[2:]:
            self.assertEqual(query["query"], ["A B"])
            self.assertEqual(headers["Authorization"], "Bearer fixture-token")
            self.assertEqual(headers["Api-Key"], "fixture-key")
            self.assertEqual(headers["User-Agent"], "Fixture/1.0")

    def test_search_failure_policy(self):
        self.login()
        self.server.replies.extend([(200, {"token": "test"}), (500, {})])
        self.assertEqual(self.command(*SEARCH)["Candidates"], [])
        self.server.replies.extend([(200, {"token": "test"}), (401, {})])
        self.command(*SEARCH, error="search authorization failed")

    def test_direct_download(self):
        self.login()
        self.server.replies.extend([(200, {"token": "test"}), (200, {"link": self.endpoint + "/file"}),
                                    (200, b"test\x00raw\r\n")])
        result = self.command(*DOWNLOAD, "--file-id", "123")
        self.assertEqual(result["Strategy"], "direct-file-id")
        self.assertEqual(result["FileId"], "123")
        self.assertEqual((self.root / "subs/test.srt").read_bytes(), b"test\x00raw\r\n")
        self.assertEqual(self.server.requests[-2][4], {"file_id": "123"})
        self.assertIsNone(self.server.requests[-1][3].get("Authorization"))

    def test_rank_download_with_url_fallback(self):
        self.login()
        self.server.replies.extend([(200, {"token": "test"}),
                                    (200, {"data": [{"attributes": {"url": self.endpoint + "/direct"}}]}),
                                    (200, {"data": []}), (200, {"token": "fresh"}), (200, b"subtitle")])
        result = self.command(*DOWNLOAD)
        self.assertEqual(result["Strategy"], "search-rank")
        self.assertEqual(result["CandidateRank"], 1)
        self.assertEqual(self.server.requests[-1][1], "/direct")

    def test_cli_validation(self):
        self.command(*DOWNLOAD, "--candidate-rank", "0", error="--candidate-rank must be greater than 0")
        self.command(*SEARCH, "--opensubtitles-api-key", "fake", error="is no longer supported")
        self.command("subtitle", "auth", "acquire", error="Unsupported subtitle auth action")


if __name__ == "__main__":
    # On Windows the .NET reference can ignore child environment overrides
    # for known folders. Never point this harness at a live Windows profile.
    if os.name == "nt" and os.getenv("SUBTITLE_DISPOSABLE_WINDOWS_PROFILE") != "1":
        sys.exit("Run on a disposable Windows profile and set SUBTITLE_DISPOSABLE_WINDOWS_PROFILE=1")
    unittest.main(argv=[sys.argv[0]])
