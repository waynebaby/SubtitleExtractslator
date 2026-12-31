# Implementation Map

This document maps concrete source files to runtime behavior and ownership boundaries.

## 1. Runtime and reference projects

Cargo builds a single Rust binary from `src/main.rs`. The same executable handles CLI and MCP requests. The retained `SubtitleExtractslator.sln` and both C# projects provide a reference for behavior comparisons. See the [migration inventory](rust-migration.md).

## 2. Entry and command surface

- `src/main.rs` selects the runtime mode, configures logs, resolves the temporary root and records error snapshots.
- `src/cli.rs` parses named options and positional commands, validates required values, handles environment overrides, routes commands and runs batch translations.
- `src/help.txt` and `src/guide.txt` supply user-facing commands and runtime guidance.

## 3. Orchestration and media operations

- `src/workflow.rs` implements SRT translation and the internal probe, search, extraction, translation and mux sequence.
- `src/media.rs` locates FFmpeg, probes tracks, measures timing and handles file reuse, extraction and muxing.
- `src/media/bitmap.rs` coordinates artifact creation. `pgs.rs` and `vobsub.rs` decode the two bitmap formats and `ocr.rs` performs OCR. See the [media inventory](rust-media.md).

## 4. MCP tool surface

`src/mcp.rs` handles JSON-RPC stdio, validation, tool calls, sampling and MCP config updates. `src/tools.json` describes the seven public tools and their schemas.

## 5. OpenSubtitles

`src/opensub.rs` coordinates authentication, staged searches, selection, file downloads and user confirmation inside the internal workflow. `src/opensub/auth.rs` manages the platform cache. `query.rs` derives search variants and parses candidate metadata. `service.rs` owns HTTP, tokens, retries and diagnostics. See [OpenSubtitles behavior](rust-opensub.md).

## 6. Translation

`src/translation.rs` groups cues, creates context windows, schedules translation units, validates results and wraps lines. `src/translation/srt.rs` handles SRT input and output. `provider.rs`, `azure.rs`, `health.rs` and `rules.txt` cover the external provider, identity, endpoint checks and prompt rules. See the [translation inventory](rust-translation.md).

## 7. Tests

Run `cargo test --locked` for Rust module tests and binary-level contracts. Service and media tests under `tests/` run separately. See [Development and Operations](development-and-operations.md) for the commands.

## 8. Packaging and release automation

- `scripts/pack-rid-runtime.ps1`: calls `scripts/pack_rust.py` to build the Rust binary on a matching runner and verify it before and after packing. `scripts/RustRuntime.csproj` is only used by NuGet packaging.
- `scripts/verify_build_version.py` tests the Rust CLI version reported by both `--version` and `--capabilities`. Cargo uses `SUBTITLE_PACKAGE_VERSION` at compile time when packing and the package version in `Cargo.toml` for standalone builds.
- `scripts/prepare-rid-release-set.ps1`: validates RID package IDs, shared release version, executable payloads, and produces SHA-512 sidecars.
- Release-set version selection uses the highest published stable or beta CLI patch and the legacy high-water mark. Beta appends only `-beta`. Publishing updates the channel's two package index version blocks and skill metadata. These changes leave Loom's own lock untouched.
- `.github/workflows/release-nuget-stable.yml`, `.github/workflows/release-nuget-beta.yml`: build and publish the Rust RID package release sets through NuGet OIDC Trusted Publishing, with separate `release-main`/`release-development` environments.

## 9. Main extension points for maintainers

When adding a command or tool, update its help text or schema, capability list, dispatch code, tests and skill references together. Verify that the CLI JSON field names and MCP response envelope stay compatible. Use synthetic fixtures and a loopback server to exercise network paths.

## 10. SO workflow artifacts

- Per-run plan outside the skill folder: Supporting context for governed workflow updates and workflow authoring review.
- [SO lock](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json), `subtitle-extractslator--so-template.lua.json` and `contract.lua.json` select `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta` for a fresh `loom skill start`. See [Rust setup and handoff](../.github/skills/subtitle-extractslator/references/rust-beta.md).
- [Bootstrap](../.github/skills/subtitle-extractslator/assets/bootstrap/restore_runtime.cjs) restores the locked Loom and independently versioned Rust subtitle CLI from NuGet.
- `so-package-lock.released.json` and `subtitle-extractslator--so-template.json` preserve historical .NET details. Resume existing instances using their original runtime and external files.
- External audit output root
  - Stores compile and run/resume audit evidence including Mermaid Markdown, HTML, workflow backups, and event logs.
