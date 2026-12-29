# Subtitle Extractslator SO Enhancement Documentation

## Overview

This document explains how the subtitle-extractslator skill has been enhanced with SkillOrchestrator (SO) deterministic orchestration.

## Enhancement Status

- **Status**: SO-Exclusive Governed Implementation
- **Default SO channel**: released
- **SO Runtime Version**: 0.5.13, pinned in [so-package-lock.json](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json)
- **SO Runtime Package**: `Techne.Loom.Runtime.<rid>` for the host, separate from the subtitle CLI package
- **SO Package Index**: [Techne Loom packages.released.md](https://github.com/waynebaby/Techne-Loom/blob/main/packages.released.md)
- **SO Guide**: Run the locked `loom --guide` and read the returned version-matched guide; see also the [upstream SO guide](https://github.com/waynebaby/Techne-Loom/blob/main/docs/en/guides/so-guide.md).

New Linux x64 sessions can explicitly select the [Rust beta profile](../.github/skills/subtitle-extractslator/references/rust-beta.md) for Loom SO 0.5.16-beta. It uses a separate offline CI package, Lua template and lock. Keep existing sessions on their original apphost and version. The commands below describe the released workflow.

## What Changed

### Before Enhancement

- Skill was prose-defined with reference contracts in `references/` folder
- Runtime behavior was implicitly coordinated by agents using tool sequences
- No explicit execution model or deterministic state tracking
- Harder to diagnose execution flow or replay failures

### After Enhancement

- Explicit **deterministic workflow JSON** (`assets/so-workflow/subtitle-extractslator--so-template.json`) defines all states, transitions, and decision points
- **Per-run plan** outside the skill folder documents the orchestration intent
- SO runtime **validates** the existing workflow JSON via `compile` before execution
- SO runtime **executes** deterministically with explicit weave-out points for external actions
- **Audit artifacts** (Mermaid visualizations, event logs) provide execution transparency

## Key Files

### 1. Per-run Plan

- **Purpose**: High-level maintainer-facing orchestration plan used to review and evolve the workflow template
- **Content**:
  - Package channel and SO authority references
  - Goal and deterministic node design
  - External seam classifications (AskUser, McpCall, SubagentCall, WaitResume)
  - Guardrails and success criteria
- **Maintenance**: Keep this outside the skill folder when adding new deterministic flows or changing external seam behavior; `compile` does not read it as a CLI input

### 2. Workflow Template (`assets/so-workflow/subtitle-extractslator--so-template.json`)

- **Purpose**: Deterministic workflow JSON execution model validated by SO `compile` (execution authority)
- **Structure**:
  - **Nodes**: 80+ state nodes representing decision points, subagent seams, ask prompts, memory operations
  - **Transitions**: 150+ explicit transitions with branch conditions
  - **Start/Current**: Initial node and execution position
  - **Status**: `template` (not yet run) → `active` (running) → `completed` (done)
  - **Context**: Metadata including skill version, SO version, package indices
- **Key Node Types**:
  - `state` (State): Owning workflow node that hosts the outgoing transition group for each decision point
  - `condition`: Branch on deterministic evaluation
  - `subagent` (SubagentCall): Delegate CLI-side runtime work and deterministic helper steps to an outer skill-runner agent, then resume with structured payload
  - `tool` (ToolCall): Reserved for true SO built-in tool surfaces; the governed template should not depend on unresolved custom tool names here
  - `ask` (AskUser): Request user input for unresolved decisions
  - `wait` (WaitResume): Pause for external signal
  - Current validated template mix: `modelThink`, `mcpCall`, `subagentCall`, `askUser`, `conditionBranch`, `waitResume`

### 3. Audit Output (external to the skill folder)

- **Mermaid Markdown** (`*.mermaid.md`): Visual flowchart of workflow
- **HTML** (`*.html`): Interactive HTML visualization
- **JSON Backup** (`workflow.backup.json`): Workflow state at each compilation
- **Event Log** (`*.events.jsonl`): Append-only execution event stream

## Deterministic Flow Breakdown

### Phase 1: Normalization & Mode Detection

```text
start → normalize_request → validate_input → check_mode
                                               ├→ [MCP] mcp_preflight
                                               └→ [CLI] read_local_paths
```

- Parse input parameters
- Determine media vs SRT
- Route MCP or CLI based on configuration

### Phase 2: Preflight Setup

```text
[MCP] → mcp_setup_check ─┬→ [NeedsSetup] ask_mcp_setup → apply_mcp_setup
                         └→ [Ready] read_local_paths
                           
read_local_paths → check_ffmpeg ─┬→ [Missing] ask_ffmpeg
                                 └→ [Found] route_request_kind
```

- Verify MCP readiness
- Load FFmpeg path from persistent storage
- Request user setup if needed

### Phase 3: Request Routing

```text
route_request_kind ─┬→ [Single] single_check_input_kind
                    └→ [Batch] batch_init
```

Determines single-run vs batch processing path.

### Phase 4: Source Selection (Single Run)

```text
single_check_input_kind ─┬→ [Media] probe_media → target_track_check
                         └→ [SRT] check_local_subtitle

target_track_check ─┬→ [Exists] emit_existing_target → done
                    └→ [Missing] check_local_subtitle

check_local_subtitle → route_source_selection ─┬→ [Found] group_translation_input
                                               └→ [NotFound] opensubtitles_search
                                               
opensubtitles_search → opensubtitles_candidate_check ─┬→ [Found] ask_candidate_adoption
                                                      └→ [NotFound] local_extract_route
```

Deterministic priority: embedded → local file → OpenSubtitles → extract fallback

### Phase 5: Translation Pipeline

```text
group_translation_input → update_translation_memory 
                       → route_translation_engine ─┬→ [MCP] mcp_translate
                                                    └→ [Model] model_translate
                       → merge_translation 
                       → mux_check ─┬→ [Yes] mux_output
                                    └→ [No] emit_single_summary → done
```

- Parse SRT into groups (preserving timing)
- Translate each group with rolling context memory
- Merge translated groups back into SRT
- Optional muxing into media file

### Phase 6: Batch Processing

```text
batch_init → batch_build_queue → batch_dispatch_check ─┬→ [Pending] batch_route_worker
                                                        └→ [Empty] emit_batch_summary → done

batch_route_worker ─┬→ [Inline] batch_inline_worker
                    └→ [Subagent] batch_subagent_worker
                    
[Worker] → batch_apply_deltas → batch_cooldown_check ─┬→ [CooldownNeeded] batch_wait_resume
                                                       └→ [Continue] batch_dispatch_check
```

- Queue management
- Per-item worker execution (inline or delegated)
- Rate-limit handling with cooldown

## External Seams (Weave-Out Points)

When SO encounters a weave-out, it returns a `<so_property>` JSON payload with:

- `status: blocked`
- `current_step_kind`: Type of blocking step (AskUser, McpCall, WaitResume, SubagentCall)
- `skill_hint`: Literal instruction for next action
- `required_inputs`: Schema for structured response (if needed)

### AskUser Points

1. **MCP Setup**: `ask_mcp_setup` — Permission to configure MCP for this workspace
2. **FFmpeg Path**: `ask_ffmpeg` — Directory containing ffmpeg and ffprobe
3. **Candidate Selection**: `ask_candidate_adoption` — Confirm OpenSubtitles candidate

### McpCall Points

- `probe`: Check embedded subtitle tracks
- `extract`: Extract subtitle from media
- `opensubtitles_search`: Search OpenSubtitles
- `opensubtitles_download` / `cli_download_candidate`: Download candidate
- `subtitle_timing_check`: Validate timing accuracy
- `mcp_translate`: Translate subtitle groups

### WaitResume Points

- `batch_wait_resume`: Pause for rate-limit cooldown or external signal

### SubagentCall Points

- `normalize_request`: Populate the initial routing payload instead of relying on implicit in-engine mutation
- `ensure_cli_runtime`: Resolve the channel's latest host-RID NativeAOT NuGet package, verify its SHA-512, and bootstrap it before runtime operations
- `read_localpaths`: Load remembered local runtime paths before probing or extraction
- `batch_subagent_worker`: Delegate bounded batch work to worker subagent
- Other CLI-side runtime helpers such as FFmpeg readiness, OpenSubtitles auth/search/download, local extraction, bitmap OCR reconstruction, translation grouping, rolling-memory updates, summary emission, merge, mux, and queue reconciliation

## Compilation & Validation

Acquire the exact host-RID runtime following the released package index's NuGet-first verification and explicit-approval fallback rules. Run `loom --guide` first; use `loom.exe` on Windows. Copy the checked-in template outside the skill folder before validating it:

```bash
loom skill compile --workflow-file <external-workflow-copy>.json --audit-output <external-audit-root>
```

**Compilation outputs**:

- Mermaid Markdown visualization
- Interactive HTML diagram
- Workflow JSON backup for comparison
- Workflow analysis report for gate/seam review

## Execution & Resume

### Single Run

```bash
loom skill run --workflow-file <runtime-workflow-copy>.json --audit-output <external-audit-root>
```

### Resume from Weave-Out

When SO blocks, create a resume result JSON:

```json
{
  "transition_id": "transition.ask-mcp-setup",
  "correlation_key": null,
  "payload": {
    "user_choice": "yes"
  }
}
```

Then resume:

```bash
loom skill resume --workflow-file <runtime-workflow-copy>.json --result-file <resume-result>.json
```

## Integration with Existing Runtime

### CLI Reference (`references/cli.md`)

- Unchanged: All CLI commands documented in `references/cli.md` remain the same
- Integration: SO delegates CLI-side runtime work through `SubagentCall` seams; the outer skill-runner agent executes the documented CLI command or equivalent deterministic local step, then resumes the workflow with the declared outputs
- Example: `cli_download_candidate` seam runs `<runtime_executable_path> opensubtitles-download`, captures `downloaded_subtitle_path` / `timing_check_required`, and resumes the workflow

### MCP Reference (`references/mcp.md`)

- Unchanged: MCP tools and policy remain documented
- Integration: SO calls MCP tools via `McpCall` weave-out when MCP mode is active
- Example: `mcp_translate` node weaves out to MCP translate tool

### Other References

- `references/opensubtitles.md`: Deterministic search/download strategy preserved
- `references/localpaths.md`: FFmpeg path persistence unchanged
- `references/batching.md`: Batch queue contract unchanged
- `references/supervisor.md`: Supervisor/worker coordination unchanged
- `references/worker.md`: Per-item worker contract unchanged

## Guardrails Preserved

All existing guardrails are now explicit SO transition conditions:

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

### Compile Fails

**Error**: "Unable to locate repository root"

**Solution**: Ensure SO runtime is run from git repository root:

```bash
cd e:\code\g\SubtitleExtractslator  # Must be repo root
```

### Workflow Won't Start

**Check**:

1. The external workflow copy passes compilation with the locked runtime.
2. Initial context contains required parameters (inputFile, targetLanguage, etc.).

### Execution Blocks Unexpectedly

**Check**: Examine `current_step_kind` in SO return payload. If `AskUser` or `McpCall`, provide required response via `resume`.

### Audit Artifacts Missing

**Check**: Ensure `--audit-output` path is writable:

```bash
New-Item -ItemType Directory artifacts/so-audit -Force
```

## Future Enhancements

1. **Context File Support**: Add `--context-file` support to pre-populate parameters
2. **Parallel Translation Groups**: Investigate parallelization of non-serial translation groups
3. **Advanced Scheduling**: Enhanced cooldown and retry strategies for rate-limiting
4. **Cross-Platform Testing**: Validate on macOS and Linux with different SO runtimes
5. **Memory Optimization**: Reduce workflow JSON size for very large batch queues

## References

- [Techne Loom SO Guide](https://github.com/waynebaby/Techne-Loom/blob/main/docs/en/guides/so-guide.md)
- [Workflow Terminology](https://github.com/waynebaby/Techne-Loom/blob/main/docs/en/architecture/workflow-terminology.md)
- [Skill Enhancement Guide](https://github.com/waynebaby/SubtitleExtractslator/blob/main/docs/skill-installation-and-build.md)

---

**Default SO channel**: released (`0.5.13`; see the lock file)
