# Skill Runtime Maintainer Notes

Last updated: 2026-03-28

## Scope

This file keeps maintainer-facing runtime details that should not be embedded into skill prompt contract files under `.github/skills/subtitle-extractslator/references/`.

## Detailed MCP Setup Notes

Runtime acquisition rule:

1. The skill package is binary-free and does not ship `assets/bin/`.
2. Acquire `SubtitleExtractslator.Cli` from this repository's package index pages:

- `https://github.com/waynebaby/SubtitleExtractslator/blob/main/packages.released.md`
- `https://github.com/waynebaby/SubtitleExtractslator/blob/main/packages.beta.md`

1. Use an absolute DLL path outside the skill folder.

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

1. Run the channel-aware runtime bootstrap first, then use its absolute NativeAOT executable path as the MCP command.
2. Do not assume `.github/skills` or `.claude/skills` contains runtime binaries.
3. Package pages are the canonical runtime source; the skill folder only carries contracts and SO artifacts.

## Detailed Governed Runtime Entry

Canonical execution basis for the SO-enhanced skill:

1. Released .NET workflow authority: `.github/skills/subtitle-extractslator/assets/so-workflow/subtitle-extractslator--so-template.json`
2. Supporting planning source: the per-run plan outside the skill folder, not a compile input.
3. Runtime compile/run audit evidence should stay outside the skill folder.

New Linux x64 sessions can explicitly select the [Rust beta profile](../.github/skills/subtitle-extractslator/references/rust-beta.md) for Loom SO 0.5.16-beta. It uses a separate offline CI package, Lua template and lock. Keep existing sessions on their original apphost and version.

Official SO guide refresh for governed maintenance:

1. Acquire the released `Techne.Loom.Runtime.<rid>` version `0.5.13` specified in `.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json` using the [Loom package index](https://github.com/waynebaby/Techne-Loom/blob/main/packages.released.md).
2. Run the extracted `loom --guide` (`loom.exe --guide` on Windows) and read its version-matched guide.

Component primitive guide for direct CLI runtime diagnostics:

1. Resolve the current channel's host RID executable with `assets/bootstrap/restore_runtime.py`.
2. Run `<absolute-path>/SubtitleExtractslator.Cli --guide`.

## Bitmap Subtitle Branch Internals (CLI)

When the selected subtitle codec is bitmap, the extract path is codec-specific:

### `hdmv_pgs_subtitle` (PGS)

1. SUP export (`ffmpeg -c:s copy` to `.sup`)
2. built-in SUP decode to PNG + timeline
3. OCR (endpoint health check first, CLI mode only)
4. SRT emit (cue cap applies: `SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES`)

### `dvd_subtitle` (VOBSub)

The old "VOBSub -> sup muxer" route is gone: ffmpeg's `sup` muxer only accepts `hdmv_pgs_subtitle`, and ffmpeg's `subtitles` (libass) filter rejects bitmap subtitle streams outright ("Only text based subtitles are currently supported"), so no render-based route works for VOBSub. The current pipeline:

1. ffprobe packet timeline: `-select_streams s:<n> -show_entries packet=pts_time,duration_time,size`
2. Raw subunit dump: `ffmpeg -map 0:s:<n> -c copy -f data subunits.bin` (packets concatenated; total size verified against ffprobe)
3. Native subunit decode (`VobSubDecoder.cs`, a faithful port of ffmpeg `libavcodec/dvdsubdec.c` semantics: BE16 size prefix, command chain, 2-bit/8-bit RLE, guess_palette) -> one PNG per packet. The bitmap is field-based: offset1 carries even rows, offset2 odd rows, recombined row-interleaved.
4. Identical frames are SHA-256-deduped for OCR only; cue count stays packet-accurate
5. OCR (endpoint health check first, CLI mode only): batched multi-image chat-completions requests with strict "output blocks == input images" validation and `LLM_RETRY_COUNT` retries; MCP mode uses per-image sampling with retry
6. SRT emit: start = packet `pts_time`, end = `pts_time + duration_time` (or next packet start); monotonic, never merged/split/re-timed

Any decode failure, empty OCR text, or persistent count mismatch is a hard failure with evidence artifacts (`timeline.json`, `manifest.json`, PNG frames) under the vobsub artifact directory; no misaligned or partial SRT is ever written.

Runtime details:

1. Render-overlay screenshot path is disabled; PNG frames come from SUP conversion (PGS) or native subunit decode (VOBSub).
2. Temp artifacts path default: `Path.GetTempPath()/SubtitleExtractslator` (`pgs` and `vobsub` subdirectories).
3. Temp root override env: `SUBTITLEEXTRACTSLATOR_TEMPDIR`.
4. SUP-to-PNG decode and VOBSub subunit decode are built-in C# (no external converter command).
5. OCR is built-in C# and calls a local OpenAI-compatible chat completion endpoint.
6. Before OCR/translation traffic (CLI mode), the runtime health-checks the endpoint via its models URL (see skill `references/cli.md`, Endpoint health check).

OCR environment defaults (full list ships with the skill in `references/cli.md`):

1. `LLM_ENDPOINT`: `http://localhost:1234/v1/chat/completions` (OCR) / `http://localhost:1234/api/v1/chat` (translation)
2. `LLM_MODEL`: `qwen3.5-9b-uncensored-hauhaucs-aggressive`
3. `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_TIMEOUT_SECONDS` (legacy `SUBTITLEEXTRACTSLATOR_PGS_OCR_TIMEOUT_SECONDS`): default `120`, clamp `5..600`
4. `SUBTITLEEXTRACTSLATOR_BITMAP_OCR_BATCH_SIZE` (legacy `SUBTITLEEXTRACTSLATOR_PGS_OCR_BATCH_SIZE`): default `8`, clamp `1..20`
5. `SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES`: default `160`, clamp `1..2000` (PGS branch only)

Reasoning behavior for OCR:

1. ignores `LLM_REASONING`
2. fallback order: `off` -> `low` -> unset
