"""Exercise the installed Node bootstrap with in-memory NuGet fixtures, never public I/O."""
import base64
import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path


SKILL = Path(__file__).resolve().parents[1] / ".github/skills/subtitle-extractslator"
BOOTSTRAP = SKILL / "assets/bootstrap"
NODE = shutil.which("node")
API = "https://api.nuget.org/"
FLAT = API + "v3-flatcontainer/"
LOOM = "0.5.28"
CLI = "0.2.7-beta"
MOCK = """
const fs = require('node:fs');
const fixtures = JSON.parse(fs.readFileSync('fixtures.json'));
global.fetch = async (url, options) => {
  fs.appendFileSync('requests.log', url + '\\n');
  if (options.redirect !== 'error') throw Error('Redirects are not permitted');
  const fixture = fixtures[url];
  const item = Array.isArray(fixture) ? fixture.shift() : fixture;
  if (!item) throw Error('Unexpected request: ' + url);
  if (item.fault) {
    const cause = Object.assign(Error('private-fixture'), {code: item.fault});
    const error = new TypeError('fetch failed', item.fault === 'unknown' ? {} : {cause});
    if (!item.stream) throw error;
    return { status: 200, headers: new Headers(), body: (async function* () {
      yield Buffer.from('partial');
      throw error;
    })() };
  }
  if (typeof item === 'number') return new Response('', {status: item});
  const data = typeof item === 'string' ? Buffer.from(item, 'base64') : JSON.stringify(item);
  return new Response(data, {status: 200});
};
"""


def node_eval(expression):
    command = "const { detectRid, latest } = require('./restore_runtime.cjs'); console.log(JSON.stringify(" + expression + "))"
    return json.loads(subprocess.check_output([NODE, "-e", command], cwd=BOOTSTRAP, text=True))


def encoded(data):
    return base64.b64encode(data).decode("ascii")


class SelectionTests(unittest.TestCase):
    def test_all_host_rids_and_windows_arm64_under_x64_emulation(self):
        hosts = [
            ("win32", "AMD64", {}, None), ("win32", "AMD64", {"PROCESSOR_ARCHITEW6432": "ARM64"}, None),
            ("linux", "x86_64", {}, "glibc"), ("linux", "aarch64", {}, "glibc"),
            ("linux", "x64", {}, "musl"), ("linux", "arm64", {}, "musl"),
            ("darwin", "x86_64", {}, None), ("darwin", "arm64", {}, None),
        ]
        self.assertEqual(node_eval(json.dumps(hosts) + ".map(args => detectRid(...args))"),
                         ["win-x64", "win-arm64", "linux-x64", "linux-arm64",
                          "linux-musl-x64", "linux-musl-arm64", "osx-x64", "osx-arm64"])

    def test_rejects_unsupported_rids(self):
        for os_name, arch in (("linux", "armv7l"), ("win32", "x86"), ("darwin", "ppc"), ("freebsd", "x64")):
            with self.subTest(os_name=os_name, arch=arch):
                value = f"detectRid('{os_name}', '{arch}', {{}})"
                self.assertTrue(node_eval("(() => {try {" + value + ";return false} catch {return true}})()"))

    def test_exact_numeric_order_and_channel_filter(self):
        versions = ["1.2.9-beta", "1.2.10-beta", "1.2.11-rc", "1.2.11-alpha", "1.3.1", "1.3.0"]
        self.assertEqual(node_eval(f"latest({json.dumps(versions)}, 'beta')"), "1.2.10-beta")
        self.assertEqual(node_eval(f"latest({json.dumps(versions)}, 'stable')"), "1.3.1")


class RuntimeResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rid = node_eval("detectRid()")
        cls.loom_id = "Techne.Loom.Runtime.Rust." + cls.rid
        cls.cli_id = "SubtitleExtractslator.Cli." + cls.rid
        cls.index = FLAT + cls.cli_id.lower() + "/index.json"

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="subtitle pair ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.skill = self.root / "skill"
        self.cache = self.root / "cache"
        self.script = self.skill / "assets/bootstrap/restore_runtime.cjs"
        self.lock = self.skill / "assets/so-workflow/so-package-lock.json"
        shutil.copytree(BOOTSTRAP, self.script.parent)
        self.lock.parent.mkdir()
        self.write_metadata("beta", CLI)
        (self.root / "mock.cjs").write_text(MOCK, encoding="utf-8")
        self.fixtures = {}
        self.loom = self.package(self.loom_id, LOOM)
        self.cli = self.package(self.cli_id, CLI)

    def write_metadata(self, channel, version):
        source = f"---\nname: subtitle-extractslator\nmetadata:\n  version: {version}\n  channel: {channel}\n---\n"
        (self.skill / "SKILL.md").write_text(source, encoding="utf-8")

    def package(self, name, version, *, defect=None, symbol=None):
        key = name.lower()
        target = f"{key}/{version}"
        package = FLAT + target + f"/{key}.{version}.nupkg"
        leaf = API + "v3/registration5-gz-semver2/" + target + ".json"
        catalog = API + "v3/catalog0/data/" + target + ".json"
        loom = name == self.loom_id
        executable = ("loom" if loom else "SubtitleExtractslator.Cli") + (".exe" if self.rid.startswith("win-") else "")
        prefix = "tools/" + ("wrong" if defect == "rid" else self.rid) + "/"
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            if defect != "signature":
                archive.writestr(".signature.p7s", b"fixture")
            identity = "Wrong.Package" if defect == "id" else name
            value = "0.0.0" if defect == "version" else version
            archive.writestr(name + ".nuspec", f"<package><metadata><id>{identity}</id><version>{value}</version></metadata></package>")
            archive.writestr(prefix + executable, "native " + version)
            if loom:
                runtime = dict(implementation="dotnet" if defect == "implementation" else "rust", package_id=name,
                               version=version, rid=self.rid, entrypoint=executable, guide_path="loom-guide.md")
                archive.writestr(prefix + "runtime.json", json.dumps(runtime))
                if defect != "guide":
                    archive.writestr(prefix + "docs/en/loom-guide.md", "user guide")
            elif defect != "legacy":
                runtime = dict(implementation="dotnet" if defect == "implementation" else "rust", package_id=name,
                               version=version, rid=self.rid, entrypoint=executable,
                               sha512=encoded(hashlib.sha512(("native " + version).encode()).digest()))
                if defect == "entrypoint":
                    runtime["entrypoint"] = "wrong"
                if defect == "mismatch":
                    runtime["sha512"] = encoded(bytes(64))
                archive.writestr(prefix + "runtime.json", json.dumps(runtime))
            if symbol is not None:
                archive.writestr(prefix + symbol, "historical debug symbols")
            if defect in ("old.dll", "second.exe"):
                archive.writestr(prefix + defect, "unexpected")
            if defect == "foreign":
                archive.writestr("tools/foreign/old", "unexpected")
            if defect in ("../outside", "C:/drive", r"..\escape", "CON.txt"):
                archive.writestr(prefix + defect, "unsafe")
            if defect == "symlink":
                link = zipfile.ZipInfo(prefix + "redirect")
                link.create_system = 3
                link.external_attr = 0o120777 << 16
                archive.writestr(link, "outside")
        raw = output.getvalue()
        digest = encoded(hashlib.sha512(raw).digest())
        self.fixtures[package] = encoded(raw)
        self.fixtures[leaf] = dict(listed=True, catalogEntry=catalog)
        self.fixtures[catalog] = dict(id=name, version=version, listed=True, packageHashAlgorithm="SHA512",
                                      packageHash=digest, packageSize=len(raw))
        if loom:
            pin = dict(package_id=name, sha512=digest, size_bytes=len(raw))
            lock = dict(package_id="Techne.Loom.Runtime.Rust.<rid>", channel="stable", resolved_version=version,
                        runtime_implementation_selection=dict(
                            new_cli_and_mcp="rust-only", beta_new_cli_and_mcp="rust-only",
                            rust_absence_fallback="disabled", failure_is_absence=False,
                            rust_package_id_template="Techne.Loom.Runtime.Rust.{rid}",
                            new_beta_so_workflow=dict(runtime_binding="rust-so", expression_language="lua",
                                expression_language_version="5.4", contract="assets/so-workflow/contract.lua.json",
                                template="assets/so-workflow/subtitle-extractslator--so-template.lua.json")),
                        runtime_restore=dict(source="nuget", allow_fallback=False, packages={self.rid: pin}))
            self.lock.write_text(json.dumps(lock), encoding="utf-8")
        return package, leaf, catalog

    def invoke(self, *args, failure=None, cache=None):
        (self.root / "fixtures.json").write_text(json.dumps(self.fixtures), encoding="utf-8")
        log = self.root / "requests.log"
        log.write_text("", encoding="utf-8")
        result = subprocess.run([NODE, "--require", self.root / "mock.cjs", self.script,
                                 "--cache-root", cache or self.cache, *args], cwd=self.root,
                                capture_output=True, text=True, timeout=20)
        self.calls = log.read_text(encoding="utf-8").splitlines()
        self.warnings = result.stderr
        self.assertFalse(list(self.cache.rglob("*.lock")))
        self.assertFalse(list(self.cache.rglob("*.stage-*")))
        if failure:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(failure, result.stderr)
            self.assertEqual(result.stdout, "")
            return None
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(set(data), {"loom", "cli", "loom_version", "cli_version", "rid"})
        self.assertEqual((data["rid"], data["loom_version"]), (self.rid, LOOM))
        for key in ("loom", "cli"):
            path = Path(data[key])
            self.assertTrue(path.is_absolute() and path.is_file() and path.is_relative_to(self.cache))
            self.assertEqual(path.read_text(), "native " + data[key + "_version"])
        return data

    def check_release(self, candidate, *, failure=None, window=-1):
        source = Path(__file__).resolve().parent / "verify_public_beta.cjs"
        (self.root / "fixtures.json").write_text(json.dumps(self.fixtures), encoding="utf-8")
        (self.root / f"{self.cli_id}.{CLI}.nupkg").write_bytes(candidate)
        (self.root / "probe.cjs").write_text("""
let now = 10000000;
Date.now = () => now;
require("node:timers/promises").setTimeout = async ms => { now += ms; };
const { verifyRid } = require(process.argv[2]);
verifyRid(process.argv[3], process.argv[4], '.', Date.now() + Number(process.argv[5]))
  .catch(error => { console.error(error.message); process.exitCode = 1; });
""", encoding="utf-8")
        result = subprocess.run([NODE, "--require", self.root / "mock.cjs", "probe.cjs", source, self.rid, CLI, str(window)],
                                cwd=self.root, text=True, capture_output=True, timeout=20)
        if failure:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(failure, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Verified public package", result.stdout)

        return result.stderr

    def interrupted_publication(self, stage, code, stream=False):
        raw = base64.b64decode(self.fixtures[self.cli[0]])
        endpoint = self.cli[stage]
        self.fixtures[endpoint] = [dict(fault=code, stream=stream), self.fixtures[endpoint]]
        log = self.check_release(raw, window=60000)
        for value in (self.cli_id, CLI, ("package", "registration", "catalog")[stage], code):
            self.assertIn(value, log)
        self.assertNotIn("private-fixture", log)
        calls = (self.root / "requests.log").read_text().splitlines()
        self.assertEqual(calls, [url for i, url in enumerate(self.cli) for _ in range(2 if i == stage else 1)])

    def test_release_recovers_interrupted_package(self):
        self.interrupted_publication(0, "ECONNRESET")

    def test_release_recovers_interrupted_registration(self):
        self.interrupted_publication(1, "UND_ERR_SOCKET")

    def test_release_recovers_interrupted_catalog(self):
        self.interrupted_publication(2, "ETIMEDOUT")

    def test_release_restarts_interrupted_stream_without_partial_bytes(self):
        self.interrupted_publication(0, "UND_ERR_SOCKET", stream=True)

    def test_release_budgets_transport_independently_of_visibility(self):
        raw = base64.b64decode(self.fixtures[self.cli[0]])
        fault = dict(fault="ECONNRESET")
        self.fixtures[self.cli[1]] = [404, fault, 404, fault, fault, self.fixtures[self.cli[1]]]
        log = self.check_release(raw, window=90000, failure="ECONNRESET")
        self.assertIn("registration", log.strip().splitlines()[-1])
        self.assertEqual((self.root / "requests.log").read_text().splitlines(), [self.cli[0]] + [self.cli[1]] * 5)

    def test_release_does_not_retry_past_deadline(self):
        raw = base64.b64decode(self.fixtures[self.cli[0]])
        self.fixtures[self.cli[0]] = [dict(fault="ETIMEDOUT"), self.fixtures[self.cli[0]]]
        self.check_release(raw, window=1, failure="ETIMEDOUT")
        self.assertEqual((self.root / "requests.log").read_text().splitlines(), [self.cli[0]])

    def test_release_rejects_unknown_tls_and_http_errors_immediately(self):
        raw = base64.b64decode(self.fixtures[self.cli[0]])
        for fault in (dict(fault="unknown"), dict(fault="CERT_HAS_EXPIRED"), dict(fault="private-fixture"), 503):
            with self.subTest(fault=fault):
                self.fixtures[self.cli[2]] = fault
                path = self.root / "requests.log"
                path.write_text("")
                log = self.check_release(raw, window=60000, failure="HTTP 503" if fault == 503 else "catalog")
                self.assertNotIn("private-fixture", log)
                self.assertIn(self.cli_id, log)
                self.assertIn(CLI, log)
                self.assertEqual(path.read_text().splitlines(), list(self.cli))

    def test_release_reports_multiple_interrupted_workers(self):
        source = Path(__file__).resolve().parent / "verify_public_beta.cjs"
        rids = json.loads((source.parents[1] / "release-set.json").read_bytes())["packages"]["runtime"]["rids"]
        faults = {}
        for rid in rids:
            key = "subtitleextractslator.cli." + rid
            faults[f"{FLAT}{key}/{CLI}/{key}.{CLI}.nupkg"] = dict(fault="unknown")
        (self.root / "fixtures.json").write_text(json.dumps(faults), encoding="utf-8")
        result = subprocess.run([NODE, "--require", self.root / "mock.cjs", source, CLI, "."],
                                cwd=self.root, capture_output=True, text=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        for rid in rids[:4]:
            self.assertIn(f"SubtitleExtractslator.Cli.{rid} {CLI} package", result.stderr)
        self.assertNotIn("private-fixture", result.stderr)

    def test_install_ignores_ci_transport_retry_policy(self):
        package = self.cli[0]
        self.fixtures[package] = [dict(fault="ECONNRESET"), self.fixtures[package]]
        self.invoke(failure="fetch failed")
        self.assertEqual(self.calls.count(package), 1)

    @unittest.skipUnless(shutil.which("unzip"), "the CI candidate reader uses unzip")
    def test_publish_matches_executable_after_repository_signing(self):
        raw = base64.b64decode(self.fixtures[self.cli[0]])
        with zipfile.ZipFile(io.BytesIO(raw)) as signed:
            binary, = [name for name in signed.namelist() if name.startswith("tools/") and not name.endswith(".json")]
            executable = signed.read(binary)
        for changed in (False, True):
            with self.subTest(changed=changed):
                output = io.BytesIO()
                with zipfile.ZipFile(output, "w") as unsigned:
                    unsigned.writestr(binary, b"changed" if changed else executable)
                self.check_release(output.getvalue(), failure="differs from candidate" if changed else None)

    @unittest.skipUnless(shutil.which("unzip"), "the CI candidate reader uses unzip")
    def test_slow_publication_keeps_verified_steps_and_retries_only_missing_urls(self):
        raw = base64.b64decode(self.fixtures[self.cli[0]])
        for endpoint in self.cli:
            with self.subTest(endpoint=endpoint):
                original = self.fixtures[endpoint]
                # 128 intervals of 15 seconds simulate 32 minutes, without sleeping.
                self.fixtures[endpoint] = [404] * 128 + [original]
                log = self.root / "requests.log"
                log.write_text("")
                self.check_release(raw, window=3600000)
                calls = log.read_text().splitlines()
                for url in self.cli:
                    self.assertEqual(calls.count(url), 129 if url == endpoint else 1)
                self.fixtures[endpoint] = original

    def test_publish_visibility_deadline_and_catalog_integrity(self):
        raw = base64.b64decode(self.fixtures[self.cli[0]])
        for endpoint in self.cli:
            with self.subTest(endpoint=endpoint):
                original = self.fixtures[endpoint]
                self.fixtures[endpoint] = 404
                self.check_release(raw, failure="HTTP 404")
                self.fixtures[endpoint] = original
        self.fixtures[self.cli[2]]["packageHash"] = encoded(bytes(64))
        self.check_release(raw, failure="SHA-512 or size")

    def test_public_checks_precede_release_metadata_writeback(self):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/release-nuget-beta.yml"
        publish = path.read_text().split("  publish-beta:", 1)[1]
        steps = ["dotnet nuget push", "node scripts/verify_public_beta.cjs", "softprops/action-gh-release",
                 "scripts/update_package_index_version.py", "scripts/verify_loom_skill.py", "git push origin"]
        offsets = [publish.index(step) for step in steps]
        self.assertEqual(offsets, sorted(offsets))

    def test_rejects_managed_or_unbound_cli(self):
        for defect in ("legacy", "implementation", "mismatch"):
            with self.subTest(defect=defect):
                self.package(self.cli_id, CLI, defect=defect)
                self.invoke(failure="Rust subtitle")
                self.assertFalse(list(self.cache.rglob("SubtitleExtractslator.Cli*")))

    def test_legacy_cached_cli_is_not_a_fallback(self):
        self.package(self.cli_id, CLI, defect="legacy")
        legacy = self.cache / "nuget" / self.cli_id.lower() / CLI
        (legacy / "runtime").mkdir(parents=True)
        (legacy / "package.nupkg").write_bytes(base64.b64decode(self.fixtures[self.cli[0]]))
        (legacy / "runtime/SubtitleExtractslator.Cli").write_bytes(b"native " + CLI.encode())
        self.invoke(failure="Rust subtitle")
        self.assertNotIn(self.cli[0], self.calls)
        self.package(self.cli_id, CLI)
        self.assertEqual(self.invoke()["cli_version"], CLI)
        self.assertIn(self.cli[0], self.calls)

    def test_cached_legacy_dbg_is_rejected_before_manifest_lookup(self):
        symbol = "SubtitleExtractslator.Cli.dbg"
        self.package(self.cli_id, CLI, defect="legacy", symbol=symbol)
        legacy = self.cache / "nuget" / self.cli_id.lower() / CLI
        legacy.mkdir(parents=True)
        (legacy / "package.nupkg").write_bytes(base64.b64decode(self.fixtures[self.cli[0]]))
        self.invoke(failure=f"Unexpected Rust subtitle payload: tools/{self.rid}/{symbol}")
        self.assertNotIn(self.cli[0], self.calls)
        self.assertFalse((legacy / "runtime").exists())

    def test_direct_legacy_pdb_does_not_create_runtime(self):
        symbol = "SubtitleExtractslator.Cli.pdb"
        self.package(self.cli_id, CLI, defect="legacy", symbol=symbol)
        self.invoke(failure=f"Unexpected Rust subtitle payload: tools/{self.rid}/{symbol}")
        self.assertIn(self.cli[0], self.calls)
        self.assertFalse((self.cache / "nuget" / self.cli_id.lower() / CLI).exists())

    def test_nested_dsym_update_keeps_the_previous_rust_install(self):
        current = self.invoke()
        newer = "0.3.0-beta"
        symbol = "SubtitleExtractslator.Cli.dSYM/Contents/Resources/DWARF/SubtitleExtractslator.Cli"
        self.package(self.cli_id, newer, defect="legacy", symbol=symbol)
        self.fixtures[self.index] = dict(versions=[CLI, newer])
        self.invoke("--update", failure=f"Unexpected Rust subtitle payload: tools/{self.rid}/{symbol}")
        self.assertFalse((self.cache / "nuget" / self.cli_id.lower() / newer).exists())
        self.assertEqual(self.invoke(), current)

    def test_discovery_cannot_return_old_managed_channel(self):
        self.package(self.cli_id, "0.2.6", defect="legacy")
        self.fixtures[self.index] = dict(versions=["0.2.6", CLI])
        self.invoke("--channel", "stable", failure="Rust subtitle")

    def test_direct_pair_then_cache_hit_without_index_or_sidecars(self):
        result = self.invoke()
        self.assertCountEqual(self.calls[:2], [self.loom[0], self.cli[0]])
        self.assertCountEqual(self.calls, [*self.loom, *self.cli])
        self.assertEqual(result, self.invoke("--channel", "beta"))
        self.assertCountEqual(self.calls, [*self.loom[1:], *self.cli[1:]])

    def test_update_restores_known_pair_before_index_then_upgrades_or_reuses(self):
        upgrade = self.package(self.cli_id, "0.2.10-beta")
        self.fixtures[self.index] = dict(versions=["0.2.9-beta", "0.2.10-beta", "0.2.11", "1.0.0-alpha"])
        result = self.invoke("--update")
        cut = self.calls.index(self.index)
        self.assertCountEqual(self.calls[:cut], [*self.loom, *self.cli])
        self.assertEqual(self.calls[cut + 1:], list(upgrade))
        self.assertEqual(result["cli_version"], "0.2.10-beta")
        self.assertEqual(result, self.invoke("--update"))
        self.assertFalse(any(url.endswith(".nupkg") for url in self.calls))
        self.assertEqual(self.invoke()["cli_version"], CLI)

    def test_lagging_or_equal_index_never_replaces_a_verified_direct_pin(self):
        for version in ("0.1.99-beta", "0.2.6-beta", CLI):
            with self.subTest(version=version):
                self.fixtures[self.index] = dict(versions=[version, "0.3.0"])
                self.assertEqual(self.invoke("--update")["cli_version"], CLI)
                self.assertEqual(self.calls[-1], self.index)
                self.assertEqual("index is behind" in self.warnings, version != CLI)

    def test_failed_discovery_or_missing_update_is_not_reported_as_success(self):
        self.fixtures[self.index] = 404
        self.invoke("--update", failure="HTTP 404")
        self.fixtures[self.index] = dict(versions=["1.0.0", "1.1.0-rc"])
        self.invoke("--update", failure="no beta version")
        self.fixtures[self.index] = dict(versions=["0.2.9-beta"])
        self.fixtures[self.package(self.cli_id, "0.2.9-beta")[0]] = 404
        self.invoke("--update", failure="HTTP 404")
        self.assertEqual(self.invoke()["cli_version"], CLI)

    def test_stable_and_beta_caches_do_not_cross_channels(self):
        stable = self.package(self.cli_id, "0.2.6")
        self.fixtures[self.index] = dict(versions=["0.2.6", CLI, "0.2.8-alpha"])
        beta = self.invoke()
        release = self.invoke("--channel", "stable")
        self.assertIn(stable[0], self.calls)
        self.assertNotEqual(release["cli"], beta["cli"])
        self.assertEqual(release["loom"], beta["loom"])
        self.assertEqual(release["cli_version"], "0.2.6")
        self.write_metadata("stable", "0.2.6")
        self.assertEqual(self.invoke(), release)
        self.assertNotIn(self.index, self.calls)
        self.assertEqual(self.invoke("--channel", "stable"), release)
        self.assertNotIn(self.index, self.calls)

    def test_repairs_corrupt_executable_missing_guide_extra_file_and_bad_archive(self):
        result = self.invoke()
        loom, cli = Path(result["loom"]), Path(result["cli"])
        guide = loom.parent / "docs/en/loom-guide.md"
        guide.unlink()
        cli.write_bytes(b"x" * cli.stat().st_size)
        self.assertEqual(result, self.invoke())
        self.assertEqual(guide.read_text(), "user guide")
        self.assertFalse(any(url.endswith(".nupkg") for url in self.calls))
        extra = loom.parent / "unexpected.dll"
        extra.write_text("unexpected")
        (cli.parent.parent / "package.nupkg").write_bytes(b"corrupt")
        self.assertEqual(result, self.invoke())
        self.assertFalse(extra.exists())
        self.assertIn(self.cli[0], self.calls)
        self.assertNotIn(self.loom[0], self.calls)

    def test_rejects_bad_catalog_digest_identity_algorithm_and_size(self):
        for field, bad in (("id", "Other"), ("version", "0.2.6"), ("packageHashAlgorithm", "SHA256"),
                           ("packageHash", encoded(bytes(64))), ("packageHash", "invalid"),
                           ("packageSize", 1), ("listed", False)):
            with self.subTest(field=field, value=bad):
                self.package(self.cli_id, CLI)
                self.fixtures[self.cli[2]][field] = bad
                self.invoke(failure="NuGet")

    def test_late_metadata_does_not_trigger_another_package_download(self):
        for i, endpoint in enumerate((*self.loom[1:], *self.cli[1:])):
            with self.subTest(endpoint=endpoint):
                original = self.fixtures[endpoint]
                self.fixtures[endpoint] = [404, original]
                self.invoke(cache=self.cache / f"lag-{i}")
                self.assertEqual(self.calls.count(endpoint), 2)
                self.assertEqual(self.calls.count(self.loom[0]), 1)
                self.assertEqual(self.calls.count(self.cli[0]), 1)
                self.assertNotIn(self.index, self.calls)
                self.fixtures[endpoint] = original

    def test_missing_registration_keeps_unverified_loom_out_of_cache(self):
        self.fixtures[self.loom[1]] = 404
        self.invoke(failure="verification pending")
        self.assertEqual(self.calls.count(self.loom[0]), 1)
        self.assertEqual(self.calls.count(self.loom[1]), 3)
        self.assertNotIn(self.loom[2], self.calls)
        self.assertFalse(list(self.cache.rglob("loom.exe" if self.rid.startswith("win-") else "loom")))

    def test_metadata_errors_other_than_404_do_not_retry(self):
        for code in (302, 403, 429):
            with self.subTest(code=code):
                self.fixtures[self.loom[2]] = code
                self.invoke(failure=f"HTTP {code}")
                self.assertEqual(self.calls.count(self.loom[2]), 1)
                self.assertNotIn(self.index, self.calls)

    def test_loom_catalog_must_match_locked_hash_size_and_identity(self):
        for field, wrong in (("package_id", "Wrong"), ("sha512", encoded(bytes(64))), ("size_bytes", 1)):
            with self.subTest(field=field):
                self.package(self.loom_id, LOOM)
                lock = json.loads(self.lock.read_text())
                lock["runtime_restore"]["packages"][self.rid][field] = wrong
                self.lock.write_text(json.dumps(lock))
                self.invoke(failure="lock")

    def test_rejects_extra_managed_payload(self):
        self.package(self.cli_id, CLI, defect="old.dll")
        self.invoke(failure="Unexpected Rust subtitle")

    def test_rejects_alternate_entrypoint(self):
        self.package(self.cli_id, CLI, defect="second.exe")
        self.invoke(failure="Unexpected Rust subtitle")

    def test_rejects_foreign_runtime_tree(self):
        self.package(self.cli_id, CLI, defect="foreign")
        self.invoke(failure="Unexpected Rust subtitle")

    def test_cross_bound_cli_identity(self):
        self.package(self.cli_id, CLI, defect="entrypoint")
        self.invoke(failure="Rust subtitle")

    def test_rejected_cli_does_not_replace_loom(self):
        initial = self.invoke()
        self.package(self.cli_id, CLI, defect="implementation")
        self.invoke(failure="Rust subtitle")
        self.assertEqual(Path(initial["loom"]).read_text(), "native " + LOOM)
        self.assertNotIn(self.loom[0], self.calls)

    def test_update_never_selects_managed_cli(self):
        self.package(self.cli_id, "0.3.0-beta", defect="legacy")
        self.fixtures[self.index] = dict(versions=[CLI, "0.3.0-beta"])
        self.invoke("--update", failure="Rust subtitle")
        self.assertEqual(self.invoke()["cli_version"], CLI)

    def test_rejects_unsigned_wrong_manifest_version_rid_runtime_or_missing_guide(self):
        for defect in ("signature", "id", "version", "rid", "implementation", "guide"):
            with self.subTest(defect=defect):
                self.package(self.loom_id, LOOM, defect=defect)
                self.invoke(failure="Runtime restore failed")
                self.assertFalse(list((self.cache / "nuget" / self.loom_id.lower()).rglob("runtime")))
                self.assertEqual(list(self.cache.rglob("runtime.json")), [
                    self.cache / "nuget" / self.cli_id.lower() / CLI / "runtime/runtime.json"])

    def test_no_loom_downgrade_even_when_policy_in_lock_drifts(self):
        for key, value in (("new_cli_and_mcp", "dotnet"),
                           ("failure_is_absence", True),
                           ("beta_new_cli_and_mcp", "dotnet"),
                           ("rust_absence_fallback", "dotnet"),
                           ("new_beta_so_workflow", {"runtime_binding": "dotnet-so"}),
                           ("allow_fallback", True)):
            with self.subTest(key=key):
                self.package(self.loom_id, LOOM)
                lock = json.loads(self.lock.read_text())
                group = "runtime_restore" if key == "allow_fallback" else "runtime_implementation_selection"
                lock[group][key] = value
                self.lock.write_text(json.dumps(lock))
                self.invoke(failure="must require Rust")
                self.assertEqual(self.calls, [])

    def test_rejects_loom_beta_even_for_beta_subtitle_install(self):
        self.package(self.loom_id, "0.5.29-beta")
        for channel in ("stable", "beta"):
            lock = json.loads(self.lock.read_text())
            lock["channel"] = channel
            self.lock.write_text(json.dumps(lock))
            self.invoke(failure="stable Rust Loom lock")
            self.assertEqual(self.calls, [])

    def test_pinned_lua_abi_is_mandatory(self):
        lock = json.loads(self.lock.read_text())
        lock["runtime_implementation_selection"]["new_beta_so_workflow"]["expression_language_version"] = "5.3"
        self.lock.write_text(json.dumps(lock))
        self.invoke(failure="must require Rust")
        self.assertEqual(self.calls, [])

    def test_missing_rust_never_requests_managed_loom(self):
        for url in self.loom:
            with self.subTest(url=url):
                self.package(self.loom_id, LOOM)
                self.fixtures[url] = 404
                self.invoke(failure="HTTP 404")
                self.assertLessEqual(set(self.calls), set(self.loom + self.cli))

    def test_rejects_unsafe_archive_entries_and_in_skill_cache(self):
        self.invoke(cache=self.skill / "cache", failure="outside the installed skill")
        self.assertFalse((self.skill / "cache").exists())
        for defect in ("../outside", "C:/drive", r"..\escape", "CON.txt", "symlink"):
            with self.subTest(defect=defect):
                self.package(self.cli_id, CLI, defect=defect)
                self.invoke(failure="ZIP")
                self.assertFalse(list(self.root.rglob("outside")))

    def test_missing_or_redirected_packages_never_fall_back_to_other_sources(self):
        for url, status in ((self.cli[0], 404), (self.cli[1], 404), (self.cli[2], 404), (self.cli[0], 302)):
            with self.subTest(url=url, status=status):
                self.package(self.cli_id, CLI)
                self.fixtures[url] = status
                self.invoke(failure=f"HTTP {status}")
                self.assertLessEqual(set(self.calls), set(self.loom + self.cli))
        self.package(self.cli_id, CLI)
        self.fixtures[self.cli[1]]["catalogEntry"] = "https://api.nuget.org.invalid/v3/catalog0/data/x"
        self.invoke(failure="Untrusted NuGet")
        self.assertNotIn(self.cli[2], self.calls)


if __name__ == "__main__":
    unittest.main()
