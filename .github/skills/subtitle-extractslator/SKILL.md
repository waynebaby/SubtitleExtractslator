---
name: subtitle-extractslator
description: Use the Rust subtitle CLI or its MCP server to probe media subtitle tracks, search OpenSubtitles candidates, extract fallback subtitles, and run grouped context-aware translation while preserving SRT timing and structure. Use when user asks to find subtitle language, reuse existing subtitle tracks, check OpenSubtitles, or produce translated subtitle files with stable rhythm and timeline.
compatibility: Requires a verified Rust subtitle package, Node.js 20+ for bootstrap, NuGet HTTPS access for restore, permission to launch native executables and FFmpeg for media operations. Supports Windows, macOS and Linux (glibc or musl) on x64 and arm64.
license: MIT
metadata:
  author: waynebaby
  version: 0.2.9-beta
  channel: beta
  mcp-server: subtitle-extractslator
  category: subtitle-translation
  language: zh-CN
---

# Subtitle Extractslator Skill

## Purpose

Use one verified Rust subtitle executable for CLI commands and subtitle MCP. Loom SO manages the workflow separately. Keep the installed skill binary-free.

## Select the Rust subtitle executable

1. Use [the bootstrap](assets/bootstrap/restore_runtime.cjs) from the installed skill. Its `cli` field supplies the absolute executable path for both transports. Use `--mode cli` for commands and `--mode mcp` for the subtitle server.
2. Require the catalog SHA-512 and `tools/<rid>/runtime.json`. The bootstrap verifies `implementation=rust`, package ID, version, RID, entry point and executable SHA-512 on downloads and cache hits. Legacy packages share the filename. The term `NativeAOT` in older workflow descriptions is historical and never authorizes a legacy subtitle binary. Never reuse a binary based on its name or version alone.
3. If verification fails or the selected version has no Rust package, stop and report the package, RID and version. Follow [recovery checks](references/binary-missing.md). Do not switch channels, launch a .NET subtitle program or use a local Cargo build as a skill fallback.

## Select the Loom SO runtime

**Upgrade an installed skill directly from .NET Loom to Rust Loom.** Update the complete skill from `development`, including its bootstrap, lock, Lua template and contract. Follow [Restore and start](#restore-and-start) with a fresh workflow file. The first new session uses Rust even when a .NET package is cached. The old host belongs only to its own unfinished runs. The bootstrap's `--update` flag checks for a newer subtitle CLI and cannot upgrade the installed skill itself.

Use Rust Loom throughout beta skill enhancement, Lua authoring, compilation, execution, resume and SO MCP. Check the restored `loom --version` JSON for `implementation: "rust"` and the locked version. Launch `skill mcp stdio` from that same absolute executable. A missing Rust package blocks a new session. Never switch to .NET Loom. The Rust subtitle utility handles media operations and its own MCP tools separately.

For a **new beta session**, use the [SO lock](assets/so-workflow/so-package-lock.json), [Lua template](assets/so-workflow/subtitle-extractslator--so-template.lua.json) and [Lua contract](assets/so-workflow/contract.lua.json). The lock pins `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta` from public NuGet for eight RIDs. Loom governs execution. The Rust subtitle CLI and its MCP server supply individual operations. Their package `SubtitleExtractslator.Cli.<rid>` uses this skill's `metadata.version` and `metadata.channel` independently.

For an **existing session**, preserve its exact apphost, binding, version, workflow file and run ID. The [released lock](assets/so-workflow/so-package-lock.released.json) records .NET `Techne.Loom.Runtime.<rid>` `0.5.13` for the [legacy template](assets/so-workflow/subtitle-extractslator--so-template.json). Retain each session's original host even if older. Never reinterpret a template ID as a runtime version, replace a live instance or switch hosts on failure.

### Restore and start

From the installed skill root, run the [bootstrap](assets/bootstrap/restore_runtime.cjs) before starting a new session. It verifies NuGet packages against the catalog SHA-512. Keep the cache, workflow, inputs, results, plans and audits outside the skill folder.

```bash
node assets/bootstrap/restore_runtime.cjs
```

Read the single JSON object `{loom, cli, loom_version, cli_version, rid}`. Use its absolute `loom` and `cli` paths in place of the command names below, including the Windows `.exe` suffix. Run each executable's `--guide` separately. Confirm the subtitle guide says `Rust executable`, `--version` matches `cli_version` and `--capabilities` lists the expected [subtitle tools](references/mcp.md#mcp-tools). Read the version-matched Loom guide, then follow [Rust setup and handoff](references/rust-beta.md). A verification error stops startup.

```bash
loom --guide
SubtitleExtractslator.Cli --guide
SubtitleExtractslator.Cli --version
SubtitleExtractslator.Cli --capabilities
loom skill start --skill-root /absolute/skill/subtitle-extractslator --workflow-file /absolute/out/subtitle-extractslator--new.json --context-file /absolute/out/context.json --operation-id start-001
```

Replace sample paths with real absolute paths. Use a fresh output filename and an operation ID unique to this start. For a single Chinese translation in CLI mode, the initial context can be `{"request_kind":"single","mode":"cli","target_language":"zh"}`. Supply the real input and evidence at the requested wait. `loom skill start` creates the external instance and invokes execution. Do not issue a second start or run for a waiting instance.

## Installation and Release Links

For beta installs, select the complete skill from `development` once its metadata identifies a published Rust subtitle package. The source is binary-free.

- Project URL: [waynebaby/SubtitleExtractslator](https://github.com/waynebaby/SubtitleExtractslator)
- Stable package index: [packages.released.md](https://github.com/waynebaby/SubtitleExtractslator/blob/main/packages.released.md)
- Stable package index (zh-CN): [packages.released.zh-CN.md](https://github.com/waynebaby/SubtitleExtractslator/blob/main/packages.released.zh-CN.md)
- Beta package index: [packages.beta.md](https://github.com/waynebaby/SubtitleExtractslator/blob/development/packages.beta.md)
- Beta package index (zh-CN): [packages.beta.zh-CN.md](https://github.com/waynebaby/SubtitleExtractslator/blob/development/packages.beta.zh-CN.md)
- [Loom beta packages](https://github.com/waynebaby/Techne-Loom/blob/development/packages.beta.md) and [Rust runtime guide](https://github.com/waynebaby/Techne-Loom/blob/development/docs/en/guides/rust-native-runtime-guide.md)
- [Missing binary or failed verification](references/binary-missing.md)

### Maintainer validation

1. Write the plan outside the skill folder. Review the [node map](assets/so-workflow/node-to-file-map.md), Lua template and contract together.
2. Use the locked guide and builder. Run `loom skill compile` against an external copy with the correct skill binding. Keep the audit root outside the installed skill.
3. Inspect workflow analysis, diagrams and backup. Revise and revalidate any changed routes or external handoffs before accepting a template or updating this skill.
4. Keep template changes on the governed path. A minimal direct workaround requires a complete blocker and explicit user permission, followed immediately by recompilation.

Primary goals:
1. Keep timeline and subtitle structure stable.
2. Prioritize existing subtitle resources before extraction.
3. Use grouped rolling context for better semantic consistency.
4. Keep skill behavior consistent across agent (MCP) and script (CLI) execution paths.

## Trigger Guidance

Use this skill when user asks to:
1. Check whether a media file already has a specific subtitle language.
2. Search online subtitle candidates before local extraction.
3. Translate subtitles while preserving SRT timing and segmentation rhythm.
4. Produce a final SRT file from a media file or existing subtitle file.

## Reference Map

Read these reference files for operational details:
1. `references/cli.md`:
- runtime package acquisition and CLI primitive command surface
- CLI command and auth-contract examples
- output path policy
2. `references/mcp.md`:
- MCP primitive policy and setup contract
- exposed tools and return contract
- MCP runtime notes and constraints
3. `references/opensubtitles.md`:
- OpenSubtitles auth-command credential contract (CLI + MCP)
- search/download fallback strategy, rate-limit handling, and parameter matrix
4. `references/troubleshooting.md`:
- failure patterns and diagnostics checklist
5. `references/binary-missing.md`:
- exact NuGet acquisition and integrity checks
- binary missing diagnosis, validation checklist, and recovery flow
6. `references/localpaths.md`:
- local machine path memory (for example FFmpeg bin path)
- persisted records for next skill run
7. `references/batching.md`:
- long-run queue batching and resume policy
- centralized temp tracking file contract for multi-file jobs
8. `references/supervisor.md`:
- persistent coordinator playbook for multi-file runs
- queue ownership, batch selection, and resume behavior
9. `references/worker.md`:
- bounded batch execution playbook
- per-item completion/failure handoff contract

## Workflow Contract

Loom owns deterministic execution and official history. For new instances prefer `loom skill start` above. For maintainer validation, `loom skill compile` only checks an external workflow JSON copy. Explicit `loom skill run` starts an already prepared, fresh copy. Neither command consumes the maintainer plan.

```bash
loom skill compile --workflow-file /absolute/out/subtitle-extractslator--check.json --audit-output /absolute/out/audit
```

For a waiting run, read the [handoff rules](references/rust-beta.md#execution-and-handoff). Verify the live transition, wait ID, required fields and context/output policy before submitting real evidence. Keep the same file and apphost. Give each new submission its own operation ID.

```bash
loom skill status --workflow-file /absolute/out/subtitle-extractslator--new.json
loom skill resume --workflow-file /absolute/out/subtitle-extractslator--new.json --result-file /absolute/out/result.json --operation-id resume-001
```

Use `loom skill mcp stdio` for Loom tools and `SubtitleExtractslator.Cli --mode mcp` for subtitle tools. Direct subtitle calls do not advance SO history. Never repeat a dispatched operation through another transport.

**High-level flow**:
1. Normalize input (media/SRT, target language, output path).
2. Route execution mode (MCP vs CLI).
3. Probe embedded tracks → check local files → OpenSubtitles search/download.
4. Translate via grouped context-aware processing.
5. Merge and emit final SRT.
6. Update batch queue state (if applicable).

**External seams (weave out)**:
- `AskUser`: MCP setup, FFmpeg path, candidate selection, explicit policies
- `McpCall`: probe, extract, search, download, translate tools
- `WaitResume`: batch cooldown, external async triggers
- `SubagentCall`: worker batch delegation

**Named subagent fallback** (`SubagentCall` worker seam):
1. Invoke the worker subagent by its exact name first.
2. If the host reports that the exact name is not registered, do not substitute a similar role. Invoke an available registered generic subagent as the driver, passing the exact file path `references/worker.md`, its full contents, every batch input, and the reference context. The driver must perform the worker contract and return its handoff.
3. A read-only or exploration-only role is not valid for the worker, because the worker writes subtitle outputs and centralized queue state.
4. If no capable driver can run, stop with a concrete blocker and keep the failed evidence. A main-agent fallback requires explicit user approval.
5. Only a platform with no subagent support at all runs the bounded worker inline, as described in [worker playbook](references/worker.md).

## Guardrails

1. Preserve timestamps and cue ordering.
2. Do not merge/split cues unless user explicitly requests it.
3. Stop on structural validation failure; never emit broken SRT.
4. Preserve deterministic source selection order.
5. Attempt local subtitle discovery before OpenSubtitles when embedded tracks are absent.
6. Keep OpenSubtitles `search -> download` strict serial.
7. Require both `searchQueryPrimary` and `searchQueryNormalized` for OpenSubtitles search.
8. Keep OpenSubtitles fallback order inside the Rust CLI, not skill-side parallel fanout.
9. Keep OpenSubtitles auth in `login/aquire/status/clear` cache flow.
10. Switch OpenSubtitles lane to delayed serial mode after any rate-limit signal.
11. Keep queue state in centralized temp storage, never beside media files.
12. If probe or extract finds no usable embedded subtitle track, do not stop the batch. Continue deterministic fallback in order: local subtitle discovery, then OpenSubtitles search/download, then translation if needed.
13. For embedded Chinese subtitle discovery, treat `zh` and `chi` as equivalent fallback preferences before declaring Chinese subtitles unavailable.
14. Keep normal default output paths for non-subtitle artifacts. For media-file requests, additionally copy the final subtitle beside the source video and name that copied subtitle `<original_video_basename>.<lang>.srt`. Only change that copied subtitle destination or name when the user explicitly requests it.
15. Keep MCP orchestration agent-driven and avoid script-driven tool loops.
16. Keep `subtitle-extractslator/` binary-free. Restore verified packages to an external cache.
17. Never use workflow nodes or steps equivalent to `run a multistep plan`; this pattern is prohibited because it weakens SO governance boundaries and can expose execution-leak paths.
18. Preserve both workflow templates. Follow the maintainer validation procedure for any change.
19. When a named worker subagent is not registered, use the generic driver fallback in `references/worker.md`. Never substitute a similar role or run the batch inline without explicit user approval.

## Operational Notes

1. Prefer deterministic behavior over creative rewriting.
2. Keep translation natural and context-aware while preserving subtitle pacing.
3. For commands and troubleshooting, use `references/cli.md` and `references/troubleshooting.md`.
4. For long-running folder jobs, use `references/batching.md`, `references/supervisor.md`, and `references/worker.md`.
5. Platform-specific agent files are optional adapters; runtime behavior is defined by this skill and `references/` contracts.
6. Local translation or bitmap-OCR HTTP endpoints must pass a real health check before use; startup logs such as `READY` are not sufficient evidence that the endpoint is actually listening and usable.
