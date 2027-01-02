# MCP Reference

For new installations, check the [Rust subtitle package requirements](binary-missing.md) before startup.

## Select the correct server

Follow [Rust setup](rust-stable.md) first. Use the absolute `loom` path with `skill mcp stdio` for Loom SO 0.5.28. Use `cli` with `--mode mcp` for the separate subtitle server. Run `--guide` before configuration and verify MCP initialization and tool discovery before dispatching work.

Compare the Rust executable’s `--capabilities` with `tools/list` after initialization. The client must advertise `capabilities.sampling` for translation and bitmap OCR. A working Loom server alone does not verify subtitle MCP. Do not retry a dispatched operation through a different transport.

## MCP-First Policy

NO SCRIPTS IN MCP.

1. Prefer MCP mode first; CLI is fallback.
2. MCP translation uses host sampling. It reads the model hint, system prompt, token limit and retry settings. It ignores CLI HTTP endpoint, API, authentication and reasoning settings.
3. If sampling fails (including missing server injection), return error directly.
4. External/custom endpoint access (for example `LLM_ENDPOINT`) is CLI route only.
5. MCP tools must be invoked by the AI agent manually one-by-one in strict sequence (not human hand-operated steps).
6. For all MCP steps, do not execute tool calls through scripts/batch wrappers.
7. Subagent fanout is allowed if it runs through the agent path and preserves MCP sampling context.
8. Subagent fanout does not remove tool-level serial constraints (for example OpenSubtitles `search -> download`).
9. For multi-file jobs, queue state must be written to centralized temp storage, not media target folders.
10. Use `<temp-root>/agent-runs/<run-id>/` for queue tracking files (`queue.txt`, `completed.txt`, `failed.txt`, `in-progress.txt`, `run-notes.md`).
11. Temp root is `SUBTITLEEXTRACTSLATOR_TEMPDIR` when set, otherwise OS temp root + `SubtitleExtractslator`.

## MCP Setup Contract

1. Ask user whether to set up MCP in current workspace.
2. If agreed, create or update the MCP config file for the active agent client.
3. Use the absolute `cli` field returned by `node assets/bootstrap/restore_runtime.cjs` as `servers.subtitle-extractslator.command` and pass `--mode mcp` in `args`.
4. If config exists, merge/add server entry instead of overwriting unrelated servers.
5. Always use the Rust executable restored from the RID-specific `SubtitleExtractslator.Cli.<rid>` NuGet package for the skill's selected channel.
6. Keep skill-side local FFmpeg path memory in `references/localpaths.md`.
7. After FFmpeg is installed/downloaded locally, call `ffmpeg_set_bin_dir` and then update `references/localpaths.md` so next run can reuse the same path.
8. The skill package intentionally ships no `assets/bin/` runtime directory.

## MCP decision tree

```mermaid
flowchart TD
    A([Need subtitle operation]) --> B{MCP configured?}
    B -- No --> C[Create or update MCP config]
    C --> D[Start subtitle-extractslator MCP server]
    B -- Yes --> D
    D --> E{Requested tool}
    E -- translate --> F[Sampling-only translation]
    F --> G{Sampling success?}
    G -- No --> H[Return error, no external fallback]
    G -- Yes --> R([Return ok result])
    E -- opensubtitles_download --> I[Require fileId from prior search]
    I --> J[Run auth aquire preflight]
    J --> K{Auth valid?}
    K -- No --> L[Return auth_relogin_required]
    K -- Yes --> R
    E -- probe / opensubtitles_search / extract --> M[Execute tool]
    M --> R
```

## MCP Tools

1. `probe`
2. `subtitle_timing_check`
3. `opensubtitles_search`
4. `opensubtitles_download`
5. `extract`
6. `ffmpeg_set_bin_dir`
7. `translate`

`ffmpeg_set_bin_dir` behavior:

1. Applies `FFMPEG_BIN_DIR` to the current running MCP process immediately.
2. Validates target directory contains both `ffmpeg` and `ffprobe` executables.
3. By default, persists `FFMPEG_BIN_DIR` to `servers.<server>.env` in `mcp.json` so next MCP start keeps same value.
4. Default config path is `<workspace>/.vscode/mcp.json`; custom path/server name can be provided.

`subtitle_timing_check` behavior:

1. Compares media duration and subtitle last cue end time.
2. Returns whether `abs(video_duration - subtitle_last_cue_end) < 600 seconds`.
3. Uses ffprobe from FFmpeg toolchain internally.

`opensubtitles_download` behavior:

1. Requires `fileId` from a previous `opensubtitles_search` candidate.
2. Does not run search internally and does not support `candidateRank`.
3. Runs per-call auth acquire before each request.

OpenSubtitles parameter contract:

1. `opensubtitles_search` required parameters:

- `input`
- `lang`
- `searchQueryPrimary`
- `searchQueryNormalized`

1. `opensubtitles_download` required parameters:

- `fileId`
- `output`

1. Optional for both tools: `opensubtitlesEndpoint`, `opensubtitlesUserAgent`.
2. `translate` is translation-only and does not accept OpenSubtitles parameters.

Timing-check parameter contract:

1. `subtitle_timing_check` required parameters:

- `input`
- `subtitle`

`translate` behavior:

1. Translation-only path: no probe/search/download/extract/mux orchestration.
2. Required inputs: subtitle file input, target language, output path.
3. Optional translation controls: `cuesPerGroup`, `bodySize`, `llmRetryCount`.

`extract` behavior in MCP mode:

1. Non-bitmap subtitle extraction follows the same FFmpeg flow as CLI.
2. Bitmap subtitle branch is codec-specific and shared with CLI (same Rust code path):
   - `hdmv_pgs_subtitle` (PGS): SUP export -> built-in SUP decode to PNG+timeline -> OCR.
   - `dvd_subtitle` (VOBSub): native subunit decode (ffmpeg `dvdsubdec` semantics ported to Rust; libass cannot render bitmap subtitles) -> one PNG per complete subpicture -> OCR. Each complete subpicture produces one cue. Check fragment joins against decoded frame timing. Deduplicate images only for OCR.
3. Set `SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES` in the subtitle MCP server environment before launch. Its default and maximum are 60000. Restart that server after changes. CLI `--env` has no effect on a running server. Apply the [PGS coverage check](../SKILL.md#pgs-ocr-coverage). PGS sends one sample per selected image. The CLI uses individual HTTP requests and can retry with different reasoning settings. Both routes apply the PGS cue cap, skip empty results and fail if no cues remain.
4. DVD uses one MCP sample per distinct image with retries. The CLI sends numbered batches. Both routes require visible text for each image and restore the original subpicture timeline. On exhaustion the runtime keeps diagnostic artifacts and leaves the output untouched.
5. Endpoint health checking (`/v1/models`) applies to CLI bitmap OCR and CLI translation; MCP sampling goes through the host client and is not health-checked by the runtime.

`translate-batch` is intentionally not exposed in MCP mode due to timeout risk in common MCP clients.

Long-running queue policy:

1. For full-folder or full-library requests, use `references/batching.md`.
2. Use `references/supervisor.md` and `references/worker.md` for every batch-processing scenario.
3. Progress reports are status-only and must not repeatedly ask whether to continue.
4. Continue until queue is empty or only hard blockers remain.
5. If platform supports subagents, supervisor must delegate bounded batches to worker subagents.
6. If subagents are unavailable, keep the same supervisor/worker contract in a single-agent loop.

## Tool Return Contract

1. For `tools/call`, handle a JSON-RPC `error` first. If `result.isError` is true, the invocation failed and the text describes the error. Otherwise parse `result.content[0].text` as a JSON object.
2. Success: `ok=true`, `data` contains payload.
3. Failure: `ok=false`, `error` contains `code`, `message`, optional `snapshotPath`, optional `guidance`, and `timeUtc`.
4. Auth failures must return:

- `code = auth_relogin_required`
- stable `guidance = Run subtitle auth login and retry.`
- `message` with explicit reason text for the current failure.

## Runtime Notes

1. MCP server is stdio and can appear idle while waiting for frames.
2. Logging must not break stdio protocol.
3. Use MCP client tool responses for status and errors.
4. OpenSubtitles credentials are resolved from `subtitle auth login` cache via per-call `subtitle auth aquire` semantics.
5. In MCP mode, do not commit secrets into repository files.
6. In MCP mode, keep orchestration agent-driven; allow subagent fanout but avoid script-driven tool loops.
7. In MCP mode, keep queue state in centralized temp storage, not beside media files.
8. In MCP mode, platform-specific agent files are optional adapters; runtime behavior must come from skill references.
9. Use the same verified Rust executable from the [bootstrap](cli.md) for both transports.
