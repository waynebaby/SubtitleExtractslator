# CLI Reference

For new installations, check the [Rust subtitle package requirements](binary-missing.md) before startup.

## Runtime Package Source

1. From the installed skill directory run `node assets/bootstrap/restore_runtime.cjs` with Node.js 20+. Read `cli` and `cli_version` from its JSON output. The command also returns `loom`, `loom_version` and `rid` for [workflow execution](rust-stable.md).
2. The subtitle executable comes from `SubtitleExtractslator.Cli.<rid>` at the version and channel recorded in `SKILL.md`. The [Loom lock](../assets/so-workflow/so-package-lock.json) selects `Techne.Loom.Runtime.Rust.<rid>` `0.5.28` independently. Use `--update` only when intentionally checking for a newer subtitle CLI.
3. Keep the verified cache outside the binary-free skill. No .NET installation is needed to run the native CLI. On a download or catalog SHA-512 failure, follow [recovery checks](binary-missing.md) and keep the current run's original host.

## Runtime Entry

Execution path rules:

1. Use the absolute Rust executable path from `cli` as `<cli_entry>`.
2. Do not scan the skill folder for runtime binaries.
3. Quote paths with spaces.

Quick check:

1. Resolve `<cli_entry>` by running the bootstrap before other CLI work.
2. Run `<cli_entry> --guide` first and confirm it identifies a Rust executable. Check `--version` against `cli_version` and inspect `--capabilities` for the commands and MCP tools. Use `--help` for syntax.

Endpoint readiness rule:

1. If CLI translation or bitmap OCR depends on a local HTTP endpoint, do not trust process startup text such as `READY` by itself.
2. Verify the endpoint is actually listening and returns a valid HTTP response before routing translation or OCR traffic to it.

## Global Options

1. `--env "KEY=VALUE;KEY2=VALUE2"`: temporary environment overrides for current command.
2. `--help`: print complete CLI command help.

## Output Path Notes

1. `translate` requires explicit `--output`.
2. Keep normal default output paths for non-subtitle artifacts.
3. For media-file requests, after the final subtitle is produced, copy that subtitle beside the source video and name the copied subtitle `<original_video_basename>.<lang>.srt` unless the user explicitly requests another subtitle destination or name.
4. For governed multi-file media runs, prefer file-by-file orchestration around CLI primitives so each copied subtitle lands beside its source video with deterministic naming.
5. `translate-batch` requires explicit `--output-dir` when that CLI primitive is invoked directly.
6. `translate-batch` defaults `--output-suffix` to `.<lang>.srt` when omitted.
7. If you need deterministic paths, set explicit output/output-dir values in commands.

## CLI Commands

Platform command rule:

1. Replace all examples below with your selected `<cli_entry>`.

1. Probe:

- `<cli_entry> --mode cli probe --input "movie.mkv" --lang zh`

1. Subtitle timing check:

- `<cli_entry> --mode cli subtitle-timing-check --input "movie.mkv" --subtitle "movie.zh.srt"`
- Returns whether `abs(video_duration - subtitle_last_cue_end) < 600 seconds`.

1. OpenSubtitles search:

- `<cli_entry> --mode cli opensubtitles-search --input "movie.mkv" --lang zh --search-query-primary "movie" --search-query-normalized "movie s00e00" [--opensubtitles-endpoint "<url>"] [--opensubtitles-user-agent "<ua>"]`

1. OpenSubtitles download:

- By ranked search candidate (default rank 1): `<cli_entry> --mode cli opensubtitles-download --input "movie.mkv" --lang zh --output "movie.zh.opensub.srt"`
- By rank override: `<cli_entry> --mode cli opensubtitles-download --input "movie.mkv" --lang zh --output "movie.zh.opensub.srt" --candidate-rank 2`
- By direct file id: `<cli_entry> --mode cli opensubtitles-download --input "movie.mkv" --lang zh --output "movie.zh.opensub.srt" --file-id 1234567`

1. Download notes:

- Ranked download reuses mandatory OpenSubtitles fallback search strategy (base filename first, then `<series_or_title> s00e00` from normalized full path).
- Direct file-id download skips search.
- Real API access uses `subtitle auth login` cache and sends `Api-Key` and `User-Agent` headers.

1. Auth commands:

- `<cli_entry> --mode cli subtitle auth login --api-key "<key>" --username "<user>" --password "<pass>" [--opensubtitles-endpoint "<url>"] [--opensubtitles-user-agent "<ua>"]`
- `<cli_entry> --mode cli subtitle auth aquire`
- `<cli_entry> --mode cli subtitle auth status`
- `<cli_entry> --mode cli subtitle auth clear`

1. Auth notes:

- `login` saves new credentials. `status` reads only the primary file.
- `aquire`, search and download can copy a legacy cache from the current directory when the primary file is absent. `clear` deletes both files. See [OpenSubtitles](opensubtitles.md).
- Password prompt hides keystrokes when interactive input is used.

1. Extract:

- `<cli_entry> --mode cli extract --input "movie.mkv" --out "movie.en.srt" --prefer en`

1. Extract notes:

- If a Chinese embedded track is expected, try `prefer=zh` first and then `prefer=chi` before declaring embedded Chinese unavailable.
- If no usable embedded track exists, continue with local subtitle discovery and then OpenSubtitles fallback instead of treating extraction failure as a batch-stopping error.

1. Translate with the CLI. The MCP `translate` tool uses sampling.

- `<cli_entry> --mode cli translate --input "movie.en.srt" --lang zh --output "movie.zh.srt" [--cues-per-group <n>] [--body-size <n>] [--llm-retry-count <n>]`

1. Translate batch (CLI only):

- `<cli_entry> --mode cli translate-batch --input-list ".\\inputs.txt" --lang zh --output-dir ".\\out" --output-suffix ".zh.srt"`

## Environment Variables

Use `--env "KEY=VALUE;..."` for per-command CLI overrides. Set `SUBTITLEEXTRACTSLATOR_CLI_LOG` and `SUBTITLEEXTRACTSLATOR_MCP_LOG` before launching the process. Log selection precedes CLI overrides and MCP has its own startup path.

### LLM / OCR endpoint

1. `LLM_ENDPOINT`: OpenAI-compatible endpoint used for translation and bitmap OCR. Set the full POST URL with the correct port, for example `http://127.0.0.1:8080/v1/chat/completions`. The CLI uses this URL as given and preserves the query when deriving the health URL. Bitmap OCR requires a vision-capable model. The health check derives the models URL by stripping known chat suffixes (`/chat/completions`, `/completions`, `/responses`, `/messages`, `/api/v1/chat`, `/v1/chat`, `/api/chat`, `/chat`, `/generate`) and appending `/models`.
2. `LLM_MODEL`: model id. Default `qwen3.5-9b-uncensored-hauhaucs-aggressive`. Bitmap OCR requires a vision-capable model.
3. `LLM_API_TYPE`: `openai` (default) or `claude`.
4. `LLM_AUTH_TYPE`: `none`, `key`, or `azure-rbac`. Inferred from endpoint and key when unset.
5. `LLM_API_KEY`: API key. Falls back to `OPENAI_API_KEY`, then `ANTHROPIC_API_KEY`.
6. `LLM_ANTHROPIC_VERSION`: Anthropic API version header (claude API type).
7. `LLM_AZURE_SCOPE`: Azure scope. Default `https://cognitiveservices.azure.com/.default`.
8. `LLM_MAX_TOKENS`: default 2048.
9. `LLM_REASONING`: `off|low|medium|high|on`. Bitmap OCR ignores it. PGS HTTP requests try `off`, then `low`, then omit reasoning. DVD HTTP batches omit reasoning. MCP uses sampling.
10. `LLM_SYSTEM_PROMPT`: custom translation system prompt.
11. `LLM_RETRY_COUNT`: per-request retry count. Default 3, clamp 1..20. Also drives bitmap OCR batch count-validation retries.

For `azure-rbac`, the Rust SDK supports service principals using a client secret or certificate, workload identity, managed identity, Azure CLI and Azure Developer CLI. Visual Studio, Azure PowerShell, desktop shared-cache and username/password sign-in alone are insufficient. Keep secrets out of command examples, logs and workspace configuration.

### Bitmap OCR (PGS and VOBSub)

For authenticated vision requests set `LLM_ENDPOINT` explicitly. An OpenAI-compatible key uses `Authorization: Bearer` on the configured endpoint. Azure OpenAI key authentication uses `api-key`. Azure RBAC uses an access token. Use `LLM_AUTH_TYPE=none` for anonymous requests. The default and fallback OCR endpoints receive no ambient credentials. MCP sampling stays separate.

DVD streams produce one cue per complete subpicture. Verify any multi-packet unit against decoded frame timing before OCR. Raw PGS SUP files retain their original timestamps. Deduplicate identical images for OCR only.

Choose the endpoint and model independently. Use the first nonblank value in this order for each setting, starting with the global LLM value, then the BITMAP value and finally the legacy PGS value. For numeric OCR settings, invalid or nonpositive values use the default.

1. `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_ENDPOINT` (fallback `SUBTITLEEXTRACTSLATOR_PGS_OCR_ENDPOINT`): OCR chat-completions URL, used only when `LLM_ENDPOINT` is unset or blank. Default `http://localhost:1234/v1/chat/completions`.
2. `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_MODEL` (fallback `SUBTITLEEXTRACTSLATOR_PGS_OCR_MODEL`): used only when `LLM_MODEL` is unset or blank.
3. `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_TIMEOUT_SECONDS` (fallback `SUBTITLEEXTRACTSLATOR_PGS_OCR_TIMEOUT_SECONDS`): per-request timeout. Default 120, clamp 5..600.
4. `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_BATCH_SIZE` (fallback `SUBTITLEEXTRACTSLATOR_PGS_OCR_BATCH_SIZE`): VOBSub CLI OCR images per request. Default 8, clamp 1..20.
5. `SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES` limits PGS images before OCR. The default and maximum are 60000. Missing, invalid or nonpositive values use the default. A lower positive value is honored. DVD VobSub keeps one cue per complete subpicture.

### PGS verification

For a deliberate per-command limit, append `--env "SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES=5000"` to CLI extraction. Omit the override and clear any inherited value for the default. Budget for one request per selected image plus possible retries. The CLI can write a shorter SRT and still exit successfully. Look for `PGS cue count capped for OCR` when logging is enabled.

Use the CLI extract result's `ArtifactManifestPath`. For MCP, use the subtitle server's matching `<temp-root>/pgs/<job>/manifest.json` when accessible. Match the input, output, track and current run. The manifest's `ImageCount` and `CueCount` describe the full decoded timeline before OCR. Follow `TimelinePath` to check the last frames with visible dialogue against the SRT. An exact count match is unnecessary when frames have no text. Follow the [coverage rule](../SKILL.md#pgs-ocr-coverage) before delivery.

### Other

1. `SUBTITLEEXTRACTSLATOR_TEMPDIR`: intermediate artifacts root. Default `<OS temp>/SubtitleExtractslator`.
2. `SUBTITLEEXTRACTSLATOR_CUES_PER_GROUP`: cues per translation group. Default 5.
3. `SUBTITLEEXTRACTSLATOR_TRANSLATION_BODY_SIZE`: default 20.
4. `SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM`: translation / OCR batch parallelism. Default 4, clamp 1..32.
5. `SUBTITLEEXTRACTSLATOR_CLI_LOG` / `SUBTITLEEXTRACTSLATOR_MCP_LOG`: set `false` to disable runtime logs.
6. HTTP translation automatically records diagnostic Markdown under `<temp-root>/translatehistory`. The historical `SUBTITLEEXTRACTSLATOR_DUMP_PROMPT` setting has no effect.
7. `FFMPEG_BIN_DIR`: directory containing both `ffmpeg` and `ffprobe`.
8. `OPENSUBTITLES_MOCK`: when set, generates mock OpenSubtitles candidates (testing only).

### Endpoint health check

Before bitmap OCR (CLI mode) and translation (CLI mode), the runtime performs a real health check against the endpoint's models URL instead of trusting startup logs:

1. Unreachable endpoint (connection refused/timeout) fails fast with a clear error; no partial output is written.
2. OCR only: the configured `LLM_MODEL` must appear in the returned model list.
3. OCR only: if the server reports a model `state`/`status` (string, or `{"value": "..."}` object), it must be one of `loaded`, `ready`, `active`, `running`, `online`.
4. OCR only: if the server reports `input_modalities` (top level or under `architecture`), it must include `image`.
5. Translation checks endpoint reachability only (any HTTP answer counts as listening); model-list validation is OCR-only to stay compatible with servers that do not expose `/models`.

For translation, the health request uses the same key headers as generation. OpenAI uses Bearer, Claude uses `x-api-key` with `anthropic-version`, and Azure OpenAI in key mode uses `api-key`. Configure the final URL for providers with custom key headers, since those requests disable redirects. Anonymous and Azure RBAC preflights send no credentials. RBAC obtains a token for generation.

## Batch Input Rules

1. UTF-8 text file.
2. One input path per line.
3. Empty lines and lines starting with `#` are ignored.
4. Output suffix defaults to `.<lang>.srt` when `--output-suffix` is omitted.
5. The CLI reserves the input list, each source path and earlier outputs. It skips symbolic link destinations and uses `.2`, `.3` and subsequent numbers before the suffix to avoid collisions. Check `Items[].OutputPath` for the actual name.
6. A file with no parsed cues fails without writing the target. Other items continue. A valid timed cue may contain empty dialogue.

## Long-Running Batch Queue State

When orchestrating folder/season/library runs around CLI commands:

1. Keep queue tracking files in centralized temp storage, not in media target folders.
2. Temp root is `SUBTITLEEXTRACTSLATOR_TEMPDIR` when set, otherwise OS temp root + `SubtitleExtractslator`.
3. State workspace path is `<temp-root>/agent-runs/<run-id>/`.
4. Required tracking files: `queue.txt`, `completed.txt`, `failed.txt`, `in-progress.txt`, `run-notes.md`.
5. Use deterministic output naming for completion checks: `<basename>.<lang>.srt`.
6. If user intent is "finish all" or equivalent, progress updates should not ask for continuation permission.
