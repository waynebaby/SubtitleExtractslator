# Subtitle Extractslator workflow guide

The subtitle CLI package must include `tools/<rid>/runtime.json` identifying the Rust executable and its SHA-512. The bootstrap checks the package against the NuGet catalog and rejects legacy NativeAOT archives and caches. Until a matching Rust package is published and selected in skill metadata, stop startup. Standalone development tests can use `cargo run --locked -- --guide` from the repository root.

## Runtime ownership

For a new beta session, [Loom Rust](https://github.com/waynebaby/Techne-Loom/blob/development/packages.beta.md) owns the workflow and event history. The [SO lock](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) selects `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta` from NuGet for eight RIDs. The separate Rust subtitle CLI and its MCP server perform the requested subtitle operations. The CLI version and channel come from [SKILL.md](../.github/skills/subtitle-extractslator/SKILL.md).

The [historical lock](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.released.json) records .NET `0.5.13`. Existing sessions always use the apphost, version, workflow file and binding they started with. Never convert an active session or downgrade on failure.

## Starting a beta session

From the installed skill root, run `node assets/bootstrap/restore_runtime.cjs` with Node.js 20+. Read the returned JSON and substitute the absolute `loom` and `cli` paths below. Confirm both guides, then follow the [version-matched Rust guide](https://github.com/waynebaby/Techne-Loom/blob/development/docs/en/guides/rust-native-runtime-guide.md). Keep outputs, audit files and per-run plans outside the skill folder.

```bash
loom --guide
SubtitleExtractslator.Cli --guide
```

For a single Chinese translation in CLI mode, write `{"request_kind":"single","mode":"cli","target_language":"zh"}` to an external `context.json` file. Replace the paths with real ones and use a fresh destination for each new operation.

```bash
loom skill start --skill-root /absolute/skill/subtitle-extractslator --workflow-file /absolute/out/subtitle-extractslator--new.json --context-file /absolute/out/context.json --operation-id start-001
```

`start` binds the [Lua contract](../.github/skills/subtitle-extractslator/assets/so-workflow/contract.lua.json) to the skill root, starts the external instance and supplies the live run ID. On a wait, submit evidence to that instance. Do not invoke another start or run.

## Key Files

### 1. Per-run Plan

- **Purpose**: High-level maintainer-facing orchestration plan used to review and evolve the workflow template
- **Content**:
  - Package channel and SO authority references
  - Goal and deterministic node design
  - External seam classifications (AskUser, McpCall, SubagentCall, WaitResume)
  - Guardrails and success criteria
- **Maintenance**: Keep this outside the skill folder when adding new deterministic flows or changing external seam behavior; `compile` does not read it as a CLI input

### 2. [Lua workflow template](../.github/skills/subtitle-extractslator/assets/so-workflow/subtitle-extractslator--so-template.lua.json)

The template identifies the owner and `rust-so` runtime binding. Its state groups select transitions. Lua guards determine eligibility and outputs are projected to the declared context fields. Check the [node map](../.github/skills/subtitle-extractslator/assets/so-workflow/node-to-file-map.md) against the template and contract together.

### 3. External audit output

For maintainer validation, prepare a separate external copy with the correct owning skill root. `compile` validates this instance. For manual execution, `loom skill run` accepts an independently prepared fresh workflow. Never compile over an active run.

```bash
loom skill compile --workflow-file /absolute/out/subtitle-extractslator--check.json --audit-output /absolute/out/audit
```

Review workflow analysis, backup, diagrams and events. Compilation alone cannot establish successful handoffs or final output.

## How the workflow routes requests

| Stage | Workflow behavior |
| --- | --- |
| Intake | `normalize_request` records the real input and run details. `ensure_cli_runtime` verifies the CLI, then `read_localpaths` retrieves local settings. Missing request kind, mode or target language leads to `ask_execution_profile`. |
| Dispatch | `route_request_kind` chooses batch or single work. A single MCP request runs preflight and requests setup permission when needed. |
| SRT input | `single_check_input_kind` sends an SRT directly to `group_translation_input`. |
| Media input | Check FFmpeg, probe tracks and check for an existing target. Include local subtitle discovery in the probe handoff before any online search. Record real findings in the evidence. |
| Online sources | Validate OpenSubtitles authentication, search, request adoption of a candidate and download in order. Where required, validate timing before accepting a match. Retain the selected candidate and advance its rank only as the current transition directs. |
| Extraction | If a candidate is absent or declined, select the source subtitle track. Bitmap tracks need export, decoding and OCR. Text tracks use CLI or MCP extraction. |
| Translation | Group cues, update rolling memory, then route to `mcp_translate` or `model_translate`. Merge, optionally mux and write the single-run summary. |
| Batch | Initialize the queue and select a bounded worker. Apply each result, handle cooldown through `batch_wait_resume` and recheck the queue before emitting the batch summary. |

## Responding to an external wait

Read the last `<so_property>` frame. For a resumable boundary, match `payload.run_id` against the persisted `runId` and read `payload.required_inputs`. Resolve the corresponding unfinished wait in `activeWaitGroups`. A waiting instance can return exit code 3. This means more work is required.

| Kind | What the caller must do |
| --- | --- |
| `subagentCall` | Perform the declared work, such as CLI discovery, probe, search, extraction, merging or batch execution. Follow the [worker contract](../.github/skills/subtitle-extractslator/references/worker.md). |
| `waitResume` with `hostStepKind` set to `askUser` | Collect the actual decision or missing input. The answer key varies, for example `mcp_setup_choice` or `ffmpeg_path`. |
| `waitResume` for a batch | Wait for the appropriate cooldown or external signal. |
| `mcpCall` | Dispatch the requested subtitle download, extraction or translation through the configured subtitle MCP server. |
| `modelThink` | Produce the requested translation while preserving timestamps and cue boundaries. |

Follow the [normalization result example](../.github/skills/subtitle-extractslator/references/rust-beta.md#execution-and-handoff). The `transition_id` and `wait_id` are specific to the active wait. The normalization payload requires a real evidence object, `run_id`, `input_extension` with a leading dot, and a Boolean `mux_requested`. Later results must satisfy their own field types. The final subtitle and summary results are absolute path strings.

```bash
loom skill status --workflow-file /absolute/out/subtitle-extractslator--new.json
loom skill resume --workflow-file /absolute/out/subtitle-extractslator--new.json --result-file /absolute/out/result.json --operation-id resume-001
```

For each new result use a distinct operation ID. Replays of the identical request retain their original ID. If rejected, inspect the persisted status, correct the current result and resume the same file. At success check `final_subtitle_path` and `run_summary_path` and compare cue IDs, timing and dialogue against the source.

## CLI and MCP

Use the [CLI reference](../.github/skills/subtitle-extractslator/references/cli.md) for subtitle commands. Configure `loom skill mcp stdio` for Loom and `SubtitleExtractslator.Cli --mode mcp` for [subtitle tools](../.github/skills/subtitle-extractslator/references/mcp.md). Verify server initialization and tool discovery before dispatch. Direct subtitle calls only perform the requested step. The matching resume records the result.

## Guardrails

The workflow and caller jointly enforce these rules.

1. ✅ Preserve timestamps and cue ordering
2. ✅ Do not merge/split cues (unless explicitly requested)
3. ✅ Stop on structural validation failure
4. ✅ Preserve deterministic source selection order
5. ✅ Attempt local discovery before OpenSubtitles
6. ✅ Keep OpenSubtitles search → download serial
7. ✅ Require both `searchQueryPrimary` and `searchQueryNormalized`
8. ✅ Keep OpenSubtitles fallback order inside runtime (not skill-side fanout)
9. ✅ Use OpenSubtitles auth cache flow
10. ✅ Switch to rate-limit cooldown mode after 429
11. ✅ Keep queue state in centralized temp storage
12. ✅ Keep MCP orchestration agent-driven
13. ✅ Keep skill binary-free

## Troubleshooting

- **Restore or guide failure** — Check the exact version, host RID, SHA-512 and cache location using [binary recovery](../.github/skills/subtitle-extractslator/references/binary-missing.md).
- **Startup failure** — Confirm the absolute owning skill root, Lua contract, new external destination and context field types. Check that the workflow filename starts with `subtitle-extractslator--`.
- **Unexpected wait** — Read the live frame and wait identifiers. A rejected submission leaves the current action unresolved.
- **Missing evidence** — Use a writable external audit directory. Keep the plan, real input, results and generated files available for verification.

See [development and operations](development-and-operations.md) for commands and [installation and build](skill-installation-and-build.md) for package checks.
