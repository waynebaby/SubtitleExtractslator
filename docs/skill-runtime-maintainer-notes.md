# Skill Runtime Maintainer Notes

The bootstrap checks the NuGet catalog SHA-512 and verifies the Rust executable against `tools/<rid>/runtime.json`. A missing or incompatible subtitle package stops startup. For standalone development, run `cargo run --locked -- --guide` from the repository root.

## Scope

This file keeps maintainer-facing runtime details that should not be embedded into skill prompt contract files under `.github/skills/subtitle-extractslator/references/`.

## Detailed MCP Setup Notes

From a binary-free installation, run `node assets/bootstrap/restore_runtime.cjs` with Node.js 20+. Use the absolute `cli` field in the JSON result for the subtitle MCP process. Confirm that the native executable's `--guide` is readable. Check the selected package in the [stable](../packages.released.md) or [beta](../packages.beta.md) CLI index. Verify server initialization and tool discovery before dispatch, as described in the [MCP reference](../.github/skills/subtitle-extractslator/references/mcp.md).

Agent MCP config target guidance:

1. GitHub Copilot commonly uses `./.vscode/mcp.json`.
2. Claude Code/OpenClaw/Codex use client-specific MCP config locations.
3. If the client path is unknown, ask user for the exact config file before writing.

Windows snippet example:

```json
{
  "servers": {
    "subtitle-extractslator": {
      "type": "stdio",
      "command": "C:\\runtime\\SubtitleExtractslator.Cli.exe",
      "args": ["--mode", "mcp"]
    }
  }
}
```

Cross-platform command path rule:

1. The bootstrap returns separate `cli` and `loom` executables. Configure Loom with the `loom` path and `["skill","mcp","stdio"]` arguments.
2. Keep the verified package cache outside the skill folder. Never substitute an executable from another run.

## Detailed Governed Runtime Entry

1. The [SO lock](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) selects `Techne.Loom.Runtime.Rust.<rid>` `0.5.28` for new workflows. Check `loom_version` and `rid` against the lock. Check `cli_version` against the skill metadata separately.
2. Run `loom --guide` and `SubtitleExtractslator.Cli --guide` using the two absolute paths. Use the matching guide and [Lua template](../.github/skills/subtitle-extractslator/assets/so-workflow/subtitle-extractslator--so-template.lua.json).
3. For new sessions follow [Rust setup and handoff](../.github/skills/subtitle-extractslator/references/rust-stable.md). Use `loom skill start` with the absolute skill root, new external workflow path, context file and operation ID. Keep plans and audit outputs external. A maintainer plan is outside the `compile` input contract.
4. For resumes preserve the same workflow file, apphost, binding and version. The [historical lock](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.released.json) records released .NET 0.5.13. Never switch runtime implementations to bypass a failure.

## Bitmap Subtitle Branch Internals (CLI)

When the selected subtitle codec is bitmap, the extract path is codec-specific:

### `hdmv_pgs_subtitle` (PGS)

1. SUP export (`ffmpeg -c:s copy` to `.sup`)
2. built-in SUP decode to PNG + timeline
3. OCR (endpoint health check first, CLI mode only)
4. Apply `SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES` before OCR. Skip empty results and fail if no cues remain.

### `dvd_subtitle` (VOBSub)

The old "VOBSub -> sup muxer" route is gone: ffmpeg's `sup` muxer only accepts `hdmv_pgs_subtitle`, and ffmpeg's `subtitles` (libass) filter rejects bitmap subtitle streams outright ("Only text based subtitles are currently supported"), so no render-based route works for VOBSub. The current pipeline:

1. ffprobe packet timeline: `-select_streams s:<n> -show_entries packet=pts_time,duration_time,size`
2. Raw subunit dump: `ffmpeg -map 0:s:<n> -c copy -f data subunits.bin` (packets concatenated; total size verified against ffprobe)
3. Native subunit decode (`src/media/vobsub.rs`, a faithful port of ffmpeg `libavcodec/dvdsubdec.c` semantics: BE16 size prefix, command chain, 2-bit/8-bit RLE, guess_palette) -> one PNG per complete subpicture. The bitmap is field-based: offset1 carries even rows, offset2 odd rows, recombined row-interleaved.
4. Identical frames are SHA-256-deduped for OCR only; cue count matches complete subpictures
5. OCR (endpoint health check first, CLI mode only): batched multi-image chat-completions requests with strict "output blocks == input images" validation and `LLM_RETRY_COUNT` retries; MCP mode uses per-image sampling with retry
6. Emit cues in presentation order. For ordinary units use packet timestamps and duration. If a DVD subpicture spans packets, reconstruct it in demux order and require exact byte boundaries, decoded frame counts and matching presentation timestamps. See [media regressions](rust-media.md).

Any decode failure, empty OCR text, or persistent count mismatch is a hard failure with evidence artifacts (`timeline.json`, `manifest.json`, PNG frames) under the vobsub artifact directory; no misaligned or partial SRT is ever written.

Runtime details:

1. Render-overlay screenshot path is disabled; PNG frames come from SUP conversion (PGS) or native subunit decode (VOBSub).
2. Temp artifacts path default: `<OS temp>/SubtitleExtractslator` (`pgs` and `vobsub` subdirectories).
3. Temp root override env: `SUBTITLEEXTRACTSLATOR_TEMPDIR`.
4. SUP-to-PNG decode and VOBSub subunit decode are built-in Rust (no external converter command).
5. Rust sends OCR requests to the configured OpenAI-compatible vision endpoint in CLI mode. MCP delegates sampling to the host.
6. Before OCR/translation traffic (CLI mode), the runtime health-checks the endpoint via its models URL (see skill `references/cli.md`, Endpoint health check).

OCR environment defaults (full list ships with the skill in `references/cli.md`):

1. `LLM_ENDPOINT`: `http://localhost:1234/v1/chat/completions` (OCR) / `http://localhost:1234/api/v1/chat` (translation)
2. `LLM_MODEL`: `qwen3.5-9b-uncensored-hauhaucs-aggressive`
3. `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_TIMEOUT_SECONDS` (legacy `SUBTITLEEXTRACTSLATOR_PGS_OCR_TIMEOUT_SECONDS`): default `120`, clamp `5..600`
4. `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_BATCH_SIZE` (legacy `SUBTITLEEXTRACTSLATOR_PGS_OCR_BATCH_SIZE`): default `8`, clamp `1..20`
5. `SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES`: default `60000`, clamp positive values to `1..60000` for PGS only. Check [coverage](../.github/skills/subtitle-extractslator/SKILL.md#pgs-ocr-coverage) before accepting a result.

Bitmap OCR ignores `LLM_REASONING`. PGS uses individual HTTP requests with reasoning set to `off`, then `low`, then omitted. DVD HTTP batches omit reasoning. MCP uses one sample per selected PGS image and retries missing text for each distinct DVD image.
