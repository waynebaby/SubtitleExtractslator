"""Run the same isolated CLI contracts against either the C# or Rust executable."""
import asyncio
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

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("SUBTITLE_TEST_CLI", ROOT / "target/debug/subtitle-extractslator")).resolve()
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
        if os.name == "nt" and os.getenv("SUBTITLE_DISPOSABLE_WINDOWS_PROFILE") != "1":
            self.fail("Use a disposable Windows profile and set SUBTITLE_DISPOSABLE_WINDOWS_PROFILE=1")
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

    def environment(self, **env):
        child = {key: os.environ[key] for key in ("PATH", "SystemRoot", "LANG") if key in os.environ}
        for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_DATA_HOME", "TMPDIR", "TMP", "TEMP"):
            child[key] = str(self.root)
        child.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1", **env)
        return child

    def command(self, *args, error=None, cwd=None, **env):
        result = subprocess.run([EXE, *args], env=self.environment(**env), cwd=cwd or self.root, capture_output=True,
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

    def check_cross_directory_login(self, base, **env):
        first, second = self.root / "first", self.root / "second"
        first.mkdir()
        second.mkdir()
        self.server.replies.append((200, {"token": "fixture-token"}))
        result = self.command(*LOGIN, "--opensubtitles-endpoint", self.endpoint, cwd=first, **env)
        cache = base / "SubtitleExtractslator/opensubtitles.auth.json"
        self.assertEqual(Path(result["CachePath"]), cache)
        self.assertTrue(cache.is_file())
        self.assertFalse((first / "SubtitleExtractslator").exists())
        self.assertTrue(self.command("subtitle", "auth", "status", cwd=second, **env)["HasAuth"])
        self.assertFalse(self.command("subtitle", "auth", "clear", cwd=second, **env)["HasAuth"])
        self.assertFalse(self.command("subtitle", "auth", "status", cwd=first, **env)["HasAuth"])
        self.assertFalse(cache.exists())
        self.assertEqual(len(self.server.requests), 1)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux data path")
    def test_login_with_new_home_and_relative_xdg(self):
        home = self.root / "new-user"
        home.mkdir()
        self.check_cross_directory_login(home / ".local/share", HOME=str(home), XDG_DATA_HOME="relative")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux data path")
    def test_login_creates_absolute_data_path(self):
        base = self.root / "new-data"
        self.check_cross_directory_login(base, XDG_DATA_HOME=str(base))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux data path")
    def test_login_in_existing_absolute_data_path(self):
        self.check_cross_directory_login(self.root, XDG_DATA_HOME=str(self.root))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux data path")
    def test_read_only_status_before_legacy_migration_to_new_root(self):
        legacy = self.login()
        base = self.root / "new-home-data"
        env = dict(XDG_DATA_HOME=str(base))
        status = self.command("subtitle", "auth", "status", **env)
        self.assertFalse(status["HasAuth"])
        self.assertFalse(base.exists())
        self.assertEqual(len(self.server.requests), 1)
        self.server.replies.append((200, {"token": "test"}))
        migrated = self.command("subtitle", "auth", "aquire", **env)
        self.assertEqual(Path(migrated["CachePath"]).read_bytes(), legacy.read_bytes())
        self.assertTrue(self.command("subtitle", "auth", "status", cwd=base, **env)["HasAuth"])
        self.command("subtitle", "auth", "clear", **env)
        self.assertFalse(legacy.exists())
        self.assertFalse(Path(migrated["CachePath"]).exists())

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

    def test_download_missing_second_session_token(self):
        self.login()
        self.server.replies.append((200, {"token": " "}))
        self.command(*DOWNLOAD, "--file-id", "123", error="token was missing")
        self.assertEqual([r[1] for r in self.server.requests], ["/login", "/login"])

    def test_rejected_file_keeps_previous_copy(self):
        self.login()
        original = self.root / "subs/test.srt"
        original.parent.mkdir()
        original.write_bytes(b"keep")
        self.server.replies.extend([(200, {"token": "test"}), (200, {"link": self.endpoint + "/file"}), (401, {})])
        self.command(*DOWNLOAD, "--file-id", "123", error="file download authorization failed")
        self.assertEqual(original.read_bytes(), b"keep")

    def test_rank_prefers_file_id_to_stale_url(self):
        self.login()
        entry = {"files": [{"file_id": 321}], "url": self.endpoint + "/stale"}
        self.server.replies.extend([(200, {"token": "test"}), (200, {"data": [{"attributes": entry}]}),
                                    (200, {}), (200, {"token": "new"}),
                                    (200, {"link": self.endpoint + "/fresh"}), (200, b"bytes")])
        result = self.command(*DOWNLOAD)
        self.assertEqual(result["FileId"], "321")
        self.assertEqual(self.server.requests[-2][4], {"file_id": "321"})
        self.assertEqual(self.server.requests[-1][1], "/fresh")

    def test_user_agent_extra_product(self):
        self.server.replies.append((200, {"token": "test"}))
        self.command(*LOGIN, "--opensubtitles-endpoint", self.endpoint,
                     "--opensubtitles-user-agent", "App/1.0 Extra", error="The format of value 'Extra' is invalid.")
        self.assertFalse(self.server.requests)

    def test_user_agent_missing_version(self):
        self.command(*LOGIN, "--opensubtitles-endpoint", self.endpoint,
                     "--opensubtitles-user-agent", "Client/", error="The format of value 'Client/' is invalid.")
        self.assertFalse(self.server.requests)

    def test_user_agent_normalized_version(self):
        self.server.replies.append((200, {"token": "test"}))
        self.command(*LOGIN, "--opensubtitles-endpoint", self.endpoint,
                     "--opensubtitles-user-agent", "Client / 1.0")
        self.assertEqual(self.server.requests[0][3]["User-Agent"], "Client/1.0")

    def test_user_agent_nested_comment(self):
        self.server.replies.append((200, {"token": "test"}))
        self.command(*LOGIN, "--opensubtitles-endpoint", self.endpoint,
                     "--opensubtitles-user-agent", "(App (nested))")
        self.assertEqual(self.server.requests[0][3]["User-Agent"], "(App (nested))")
        self.command(*LOGIN, "--opensubtitles-endpoint", self.endpoint,
                     "--opensubtitles-user-agent", "(bad", error="The format of value '(bad' is invalid.")
        self.assertEqual(len(self.server.requests), 1)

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

    def test_different_origin_download(self):
        self.login()
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as cdn:
            cdn.requests = []
            cdn.replies = [(200, b"subtitle")]
            threading.Thread(target=cdn.serve_forever, args=(0.02,), daemon=True).start()
            try:
                self.server.replies.extend([(200, {"token": "test"}), (200, {"link": f"http://127.0.0.1:{cdn.server_port}/sub"})])
                self.command(*DOWNLOAD, "--file-id", "123")
                self.assertIsNone(cdn.requests[0][3].get("Authorization"))
                # The reference sent the API key to every external file host.
                if os.getenv("TEST_DOTNET_REFERENCE") != "1":
                    self.assertIsNone(cdn.requests[0][3].get("Api-Key"))
            finally:
                cdn.shutdown()

    def test_cache_invalid_incomplete_and_migration(self):
        cache = self.login()
        data = cache.read_bytes()
        cache.write_text("{")
        self.assertIn("invalid", self.command("subtitle", "auth", "status")["Message"])
        cache.write_text("{}")
        self.assertIn("incomplete", self.command("subtitle", "auth", "status")["Message"])
        cache.unlink()
        legacy = self.root / "SubtitleExtractslator/opensubtitles.auth.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_bytes(data)
        alternate = self.root / "data"
        alternate.mkdir()
        self.server.replies.append((200, {"token": "test"}))
        result = self.command("subtitle", "auth", "aquire", XDG_DATA_HOME=str(alternate))
        self.assertEqual(Path(result["CachePath"]).read_bytes(), data)
        self.command("subtitle", "auth", "clear", XDG_DATA_HOME=str(alternate))
        self.assertFalse(legacy.exists())

    def test_normalized_query(self):
        self.login()
        self.server.replies.extend([(200, {"token": "test"}), (200, {}), (200, {}), (200, {}),
                                    (200, {"data": [{"attributes": {"release": "Found"}}]}), (200, {})])
        self.assertEqual(self.command(*SEARCH)["Candidates"][0]["Name"], "Found")
        queries = [r[2] for r in self.server.requests[2:]]
        self.assertNotIn("languages", queries[2])
        self.assertEqual(queries[3]["query"], ["Movie"])

    def test_download_failures(self):
        self.login()
        for status, message in ((403, "authorization failed"), (200, "does not contain download link")):
            self.server.replies.extend([(200, {"token": "test"}), (status, {})])
            self.command(*DOWNLOAD, "--file-id", "123", error=message)
        self.server.replies.extend([(200, {"token": "test"}), (200, {"data": [{"attributes": {}}]}), (200, {})])
        self.command(*DOWNLOAD, "--candidate-rank", "2", error="rank 2 is out of range")
        self.assertFalse((self.root / "subs/test.srt").exists())

    def test_mcp_search_and_download(self):
        self.login()
        self.server.replies.extend([
            (200, {"token": "test"}),
            (200, {"data": [{"attributes": {"files": [{"file_id": "123"}], "url": self.endpoint + "/ignored"}}]}),
            (200, {}), (200, {"token": "test"}), (200, {"link": self.endpoint + "/file"}), (200, b"downloaded"),
            (403, {}),
        ])
        asyncio.run(asyncio.wait_for(self.mcp_session(), timeout=15))

    async def mcp_session(self):
        proc = await asyncio.create_subprocess_exec(EXE, "--mode", "mcp", env=self.environment(
            SUBTITLEEXTRACTSLATOR_MCP_LOG="false"), cwd=self.root,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)

        async def rpc(method, params, request_id=None):
            request = dict(jsonrpc="2.0", method=method, params=params)
            if request_id is not None:
                request["id"] = request_id
            proc.stdin.write(json.dumps(request).encode() + b"\n")
            await proc.stdin.drain()
            while request_id is not None:
                response = json.loads(await proc.stdout.readline())
                if "id" in response:
                    self.assertEqual(response["id"], request_id)
                    return response["result"]

        async def call(i, name, **arguments):
            response = await rpc("tools/call", dict(name=name, arguments=arguments), i)
            return response.get("structuredContent") or json.loads(response["content"][0]["text"])

        try:
            await rpc("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                      clientInfo=dict(name="subtitle-contract", version="1.0")), 1)
            await rpc("notifications/initialized", {})
            result = await call(2, "opensubtitles_search", input="movie.mkv", lang="en",
                                searchQueryPrimary="Film", searchQueryNormalized="Movie")
            candidate = result["data"]["candidates"][0]
            self.assertEqual(candidate["fileId"], "123")
            self.assertIsNone(candidate.get("downloadUrl"))
            result = await call(3, "opensubtitles_download", fileId="123", output="movie.srt")
            self.assertEqual(result["data"]["targetLanguage"], "unknown")
            self.assertEqual(result["data"]["input"], "")
            self.assertEqual((self.root / "movie.srt").read_bytes(), b"downloaded")
            result = await call(4, "opensubtitles_download", fileId="124", output="failure.srt")
            self.assertEqual(result["error"]["code"], "auth_relogin_required")
            self.assertIn("Run subtitle auth login", result["error"]["guidance"])
            proc.stdin.close()
            self.assertEqual(await proc.wait(), 0)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()

    def test_cli_validation(self):
        self.command(*DOWNLOAD, "--candidate-rank", "0", error="--candidate-rank must be greater than 0")
        self.command(*SEARCH, "--opensubtitles-api-key", "fake", error="is no longer supported")
        self.command("subtitle", "auth", "acquire", error="Unsupported subtitle auth action")


if __name__ == "__main__":
    # On Windows the .NET reference can ignore child environment overrides
    # for known folders. Never point this harness at a live Windows profile.
    if len(sys.argv) > 1 and Path(sys.argv[1]).is_file():
        EXE = Path(sys.argv.pop(1)).resolve()
    unittest.main()
