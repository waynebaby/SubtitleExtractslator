# Development and Operations

## 1. Local development workflow

Use the Rust toolchain and committed Cargo lock from the repository root.

```bash
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
python3 -B scripts/verify_build_version.py
cargo test --locked
cargo build --locked
cargo run --locked -- --guide
cargo run --locked -- --mode cli probe --input samples/demo.en.srt --lang zh
cargo run --locked -- --mode mcp
```

The final command starts a stdio server that waits for an MCP client. For CLI translation, configure the HTTP provider and create the destination directory before running the command.

```bash
mkdir -p artifacts/test-output
cargo run --locked -- translate --input samples/demo.en.srt --lang zh --output artifacts/test-output/demo.zh.srt
```

The .NET solution is retained for comparison with the [development baseline](rust-migration.md). Its tests can run separately with `dotnet test SubtitleExtractslator.sln`. No subtitle operation launches the .NET CLI.

## 2. Running and validating SO

### New sessions

The [SO lock](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) selects `Techne.Loom.Runtime.Rust.<rid>` `0.5.28` from the [Loom stable index](https://github.com/waynebaby/Techne-Loom/blob/main/packages.released.md). The independently versioned Rust subtitle executable performs individual operations. Installation requires a published Rust subtitle package with a verified `runtime.json`.

1. From the installed skill root, run `node assets/bootstrap/restore_runtime.cjs` using Node.js 20+. Read the JSON paths `loom` and `cli`, the two versions and `rid`. Run each executable's `--guide`. Read the version-matched guide and check `loom --version` for `implementation` equal to `rust`.
2. Use the exact executable paths in the examples. Prepare a fresh external directory and a context file, for example `{"request_kind":"single","mode":"cli","target_language":"zh"}` for a single Chinese translation. Select the real input during normalization.

```bash
loom --guide
loom skill start --skill-root /absolute/skill/subtitle-extractslator --workflow-file /absolute/out/subtitle-extractslator--new.json --context-file /absolute/out/context.json --operation-id start-001
```

3. Follow [the handoff contract](../.github/skills/subtitle-extractslator/references/rust-stable.md#execution-and-handoff). Keep the persisted workflow, binding, run ID and host version unchanged. Provide a new operation ID for each new result.

```bash
loom skill status --workflow-file /absolute/out/subtitle-extractslator--new.json
loom skill resume --workflow-file /absolute/out/subtitle-extractslator--new.json --result-file /absolute/out/result.json --operation-id resume-001
```

### Maintenance and inspection

Use the locked builder and [Lua template](../.github/skills/subtitle-extractslator/assets/so-workflow/subtitle-extractslator--so-template.lua.json) with its `contract.lua.json` binding. Validate a separate external copy with the owning skill root resolved. Never compile over a waiting instance.

```bash
loom skill compile --workflow-file /absolute/out/subtitle-extractslator--check.json --audit-output /absolute/out/audit
loom skill inspect-workflow --workflow-file /absolute/out/subtitle-extractslator--check.json
loom skill inspect-events --workflow-file /absolute/out/subtitle-extractslator--new.json
```

Inspect the analysis, diagrams, workflow snapshot and events. `loom skill run` is available for an explicitly prepared fresh instance. A successful `compile` alone provides no execution history. On failure consult the [recovery guide](../.github/skills/subtitle-extractslator/references/binary-missing.md) and [SO guide](so-enhancement-guide.md). Do not substitute a different host on error.

## 3. Rust CLI runtime package

Follow [the local candidate steps](skill-installation-and-build.md#local-rust-candidate) to validate a package without publishing it. Use a matching runner for each RID. The wrapper calls `scripts/pack_rust.py` to compile and verify the Rust executable. The .NET SDK is used only to package it via `scripts/RustRuntime.csproj`. The version below is for local testing.

```powershell
./scripts/pack-rid-runtime.ps1 -Rid win-x64 -PackageVersion 0.1.0 -OutputRoot artifacts
```

```bash
pwsh ./scripts/pack-rid-runtime.ps1 -Rid linux-arm64 -PackageVersion 0.1.0 -OutputRoot artifacts
```

Default output root:

- `artifacts/publish/<rid>/`
- `artifacts/nuget/<rid>/`

Skill packaging rule:

1. `subtitle-extractslator/` is source-only and binary-free.
2. Final skill package must not contain `subtitle-extractslator/assets/bin/`.
3. The [beta](../packages.beta.md) and [stable](../packages.released.md) indexes describe the subtitle CLI package set. Restore through NuGet and verify the catalog SHA-512.

The [beta workflow](../.github/workflows/release-nuget-beta.yml) and [stable workflow](../.github/workflows/release-nuget-stable.yml) test and package the supported RIDs, publish one CLI version per set, then refresh the selected channel's package pages and skill metadata. A CLI release does not change the Loom lock.

### Independent review before release

Run A → B → C in sequence. Use separate subagents for A and B. Record the base revision, candidate tree ID from `git write-tree`, scope and test evidence outside the installed skill. Exclude user data and credentials.

1. **A inspects and proposes.** Independently inspect the whole candidate on every round, including behavior, compatibility, maintainability, tests, documentation and release packaging. For each problem, give its location, observed and expected behavior, evidence, impact, likely cause, smallest useful repair and regression checks. Include nonblocking improvements within scope. If none remain, say so explicitly and record what was checked. Freeze the report.
2. **B challenges.** Start only after A finishes. Test A's evidence and proposed remedies against counterexamples, alternative explanations, compatibility constraints and possible gaps in the tests. If A found nothing, challenge the evidence for stopping. Record the results and unresolved objections.
3. **C decides, repairs and verifies.** The lead or designated verifier resolves each item using evidence. For every distinct unexpected failure in implemented behavior, document reproduction and cause, then add three meaningful regression cases before fixing it. Address all substantiated improvements. Run focused tests, the full suite and affected integration checks. Record the results and reasons for any dismissals.
4. **Return to A.** Repeat from step 1 whenever A raised an item, B uncovered an outstanding issue, a check failed or the tree changed. A must inspect the entire revised candidate, including interactions beyond the previous fixes. Continue until a full round on one tree ends with an explicit empty report from A, a challenge from B and confirmation from C that the checks passed and nothing remains open.
5. **Submit.** Check the staged tree against the reviewed ID before committing. Compare `git rev-parse HEAD^{tree}` with that ID after committing and before pushing. Restart at A on any difference.

For a release to both channels, verify the development beta on all eight RIDs before promoting that revision to main. Check the public NuGet payloads, channel metadata, source tag and a fresh skill restore on each channel. Verify that the automated version commit changed only the skill metadata and the two channel indexes. Run A → B → C on the resulting tree before promotion. If a repair changes the released code, repeat the beta checks on the new revision before promotion.

## 4. Runtime configuration matrix

The following variables are read by the runtime implementation.

### Logging and workflow controls

| Variable | Default | Purpose |
| --- | --- | --- |
| `SUBTITLEEXTRACTSLATOR_CLI_LOG` | `true` (effective unless `--quiet`) | Enable/disable CLI runtime logs. |
| `SUBTITLEEXTRACTSLATOR_MCP_LOG` | `true` | Enable/disable MCP runtime logs. |
| `SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM` | `4` | Translation/OCR parallelism (`1..32`). |
| `SUBTITLEEXTRACTSLATOR_CUES_PER_GROUP` | `5` | Default cue count per subtitle group (`1..500`). |
| `SUBTITLEEXTRACTSLATOR_TRANSLATION_BODY_SIZE` | `20` | Default number of groups per translation unit (`1..32`). |
| `SUBTITLEEXTRACTSLATOR_TEMPDIR` | OS temp + `SubtitleExtractslator` | Overrides temp root for snapshots/intermediate files. |

Set the CLI and MCP log switches in the process environment before launch. The CLI reads its switch before processing `--env`. HTTP translation writes diagnostic Markdown under `<temp-root>/translatehistory`. The historical `SUBTITLEEXTRACTSLATOR_DUMP_PROMPT` switch has no effect.

### LLM provider configuration

See [supported Rust Azure Identity providers](rust-translation.md#azure-identity-and-platform-coverage) before migrating an Azure deployment.

| Variable | Default | Purpose |
| --- | --- | --- |
| `LLM_ENDPOINT` | `http://localhost:1234/api/v1/chat` (translation provider) | Translation endpoint. |
| `LLM_MODEL` | `qwen3.5-9b-uncensored-hauhaucs-aggressive` | Target model name hint. |
| `LLM_API_TYPE` | `openai` | Payload mode: `openai` or `claude`. |
| `LLM_AUTH_TYPE` | auto | Auth strategy: `none`, `key`, `azure-rbac`. |
| `LLM_API_KEY` | none | Generic API key source. |
| `OPENAI_API_KEY` | none | Fallback API key source for OpenAI-like mode. |
| `ANTHROPIC_API_KEY` | none | Fallback API key source for Claude mode. |
| `LLM_AZURE_SCOPE` | `https://cognitiveservices.azure.com/.default` | Scope for Azure RBAC token acquisition. |
| `LLM_ANTHROPIC_VERSION` | `2023-06-01` | Anthropic API version header. |
| `LLM_SYSTEM_PROMPT` | built-in default | Optional system prompt override. |
| `LLM_MAX_TOKENS` | `2048` | Max token request field for supported providers. |
| `LLM_REASONING` | unset | Reasoning mode (`off/low/medium/high/on`) where supported. |
| `LLM_RETRY_COUNT` | `3` | Translation retry count (`1..20`) if not overridden by command arg. |

### Bitmap OCR branch configuration

For each row, read the first nonblank setting from left to right. Missing, invalid or nonpositive numeric values use the default. Positive values are clamped to the listed range.

| Settings in priority order | Default | Use |
| --- | --- | --- |
| `LLM_ENDPOINT`, `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_ENDPOINT`, `SUBTITLEEXTRACTSLATOR_PGS_OCR_ENDPOINT` | `http://localhost:1234/v1/chat/completions` | CLI vision endpoint |
| `LLM_MODEL`, `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_MODEL`, `SUBTITLEEXTRACTSLATOR_PGS_OCR_MODEL` | `qwen3.5-9b-uncensored-hauhaucs-aggressive` | Vision model |
| `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_TIMEOUT_SECONDS`, `SUBTITLEEXTRACTSLATOR_PGS_OCR_TIMEOUT_SECONDS` | `120` | HTTP timeout in seconds (5–600) |
| `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_BATCH_SIZE`, `SUBTITLEEXTRACTSLATOR_PGS_OCR_BATCH_SIZE` | `8` | DVD VobSub images per CLI request (1–20) |
| `SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES` | `60000` | PGS images sent to OCR per track, CLI and MCP (1–60000) |

Only an explicit `LLM_ENDPOINT` enables use of the configured LLM credentials for OCR. Fallback OCR endpoints use anonymous requests. Bitmap OCR ignores `LLM_REASONING`. The PGS CLI tries `off`, then `low`, then omits reasoning. DVD CLI batches omit reasoning. MCP uses sampling for both formats.

### OpenSubtitles and FFmpeg

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPENSUBTITLES_MOCK` | unset | Enables mock search candidate behavior for offline testing. |
| `FFMPEG_BIN_DIR` | auto-detect | Explicit FFmpeg/ffprobe binary directory override. |

Runtime detection notes:

1. On Windows, known FFmpeg lookup includes WinGet links under user profile directories.
2. On Linux/macOS, known FFmpeg lookup uses common system bin directories.

## 5. Runtime paths and persisted data

Important paths:

1. OpenSubtitles auth cache:
   - Windows: `%LOCALAPPDATA%/SubtitleExtractslator/opensubtitles.auth.json`
   - Linux: `$XDG_DATA_HOME/SubtitleExtractslator/opensubtitles.auth.json` (or `~/.local/share/SubtitleExtractslator/opensubtitles.auth.json`)
   - macOS: `~/Library/Application Support/SubtitleExtractslator/opensubtitles.auth.json`
   - Use an absolute user data path. Login creates missing directories. Without an absolute base, the path is relative to the working directory.
   - `status` checks the primary file without writing. Run `subtitle auth aquire` in the old working directory to copy a legacy file when the primary is absent. Search and download can also migrate it. `clear` removes the primary and the legacy file in the current directory.
2. Temp root:
   - `<system-temp>/SubtitleExtractslator` (or `SUBTITLEEXTRACTSLATOR_TEMPDIR`)
3. Snapshot logs:
   - `<temp-root>/snapshots`
4. Translation history markdown dumps:
   - `<temp-root>/translatehistory`
5. Bitmap extraction artifacts:
   - `<temp-root>/pgs`
6. Multi-file queue tracking state:
   - `<temp-root>/agent-runs/<run-id>/`
   - required files: `queue.txt`, `completed.txt`, `failed.txt`, `in-progress.txt`, `run-notes.md`
   - keep queue state centralized under temp root (do not place in media target folders)

## 6. Test and verification strategy

After the debug build, use Linux x64 to run the mock service and bootstrap tests.

```bash
python3 tests/opensub_contract.py target/debug/subtitle-extractslator
python3 tests/translation_contract.py
python3 tests/media_contract.py
python3 tests/mcp_contract.py
python3 -B -m unittest discover -s scripts -p 'test_*.py'
```

Set `SUBTITLE_TEST_CLI` to the absolute executable path for tests against a packaged apphost. The OpenSubtitles script also accepts that path as a positional argument. Use `python3 scripts/compare_cli.py /absolute/path/to/reference /absolute/path/to/candidate` for the offline CLI comparison. All service fixtures use synthetic data.

Verify the actual executable and manifest in each package. A local build alone cannot establish that NuGet publication, skill restore or another platform works. Record real-service and platform coverage separately.

### Diagnose publication downloads

A dropped connection during a package, registration or catalog GET previously surfaced only as `fetch failed` during parallel verification. The release log could not identify the affected RID or stage. Reproduce each case independently with the mock transport in `scripts/test_restore_runtime.py`. Check the package ID, version, stage and a bounded error classification. Avoid logging proxy details or raw exceptions.

For release verification, retry only the interrupted GET, up to twice for `ECONNRESET`, `UND_ERR_SOCKET` or `ETIMEDOUT` within the shared publication deadline. HTTP 404 continues to use the publication wait. Never accept an unverified download or retry a failed identity or digest check. A failure in any RID blocks metadata updates. The installed skill retains its own download and cache behavior.

### Test a collection of subtitle files

Use the packaged CLI on Linux with FFmpeg, FFprobe and a selection of SRT files, DVD VobSub pairs and PGS streams. Pass each `.idx` once and keep its matching `.sub` beside it. The verifier starts an isolated loopback service, checks the port, Bearer header, request paths and PNG payloads, and compares cue boundaries against FFprobe. Translation uses deterministic markers. This verifies the protocol and timing without measuring language or OCR quality.

```bash
python3 -B scripts/verify_media_samples.py --cli artifacts/publish/linux-x64/SubtitleExtractslator.Cli samples/*.srt /path/to/dvd/*.idx /path/to/pgs/*.sup
```

## 7. Common maintenance tasks

1. Update command surface:
   - keep `src/help.txt`, CLI handlers, and skill reference docs aligned.
2. Update MCP tools:
   - keep `src/tools.json` descriptions and return contract stable.
3. Tune translation reliability:
   - adjust retry, health-guard, and parsing logic together.
4. Tune OpenSubtitles behavior:
   - preserve auth error guidance and fallback ordering guarantees.
5. Package updates:
   - stage CLI runtime outside the skill folder and verify the final skill package remains binary-free.

## 8. Related documents

1. [System Architecture](./system-architecture.md)
2. [Implementation Map](./implementation-map.md)
3. [OpenSubtitles Auth and Interface Design](./opensubtitles-auth-and-interface-design.md)
4. [Skill Runtime Maintainer Notes](./skill-runtime-maintainer-notes.md)
5. [Skill Installation and Build](./skill-installation-and-build.md)
