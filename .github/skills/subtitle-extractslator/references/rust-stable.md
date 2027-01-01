# Run Subtitle Extractslator with Loom Rust

For new installations, check the [Rust subtitle package requirements](binary-missing.md) before startup.

## Restore a new session

This procedure applies to upgrades as well as first installs. Update the whole skill from the chosen subtitle branch before restoring packages. A prior .NET installation or cached apphost does not affect new sessions. Select a new workflow file, then verify `runtimeBinding` is `rust-so` and `runtimeVersion` matches the current lock. Use the original binding only when resuming the original file.

1. Install the complete skill from `main` or `development` for the desired subtitle channel. From its root run `node assets/bootstrap/restore_runtime.cjs` with Node.js 20+ and HTTPS access to NuGet. Use a writable cache outside the skill. To choose a different location pass `--cache-root /absolute/cache`.
2. Read the JSON fields `loom`, `cli`, `loom_version`, `cli_version` and `rid`. Use the returned absolute paths for the commands below. On Windows they end in `.exe`. Never pick a different executable from `PATH`.
3. Check that `loom_version` is `0.5.28` and the [main lock](../assets/so-workflow/so-package-lock.json) lists `Techne.Loom.Runtime.Rust.<rid>` for the detected host. The [Loom stable index](https://github.com/waynebaby/Techne-Loom/blob/main/packages.released.md) covers `win-x64`, `win-arm64`, `osx-x64`, `osx-arm64`, `linux-x64`, `linux-arm64`, `linux-musl-x64` and `linux-musl-arm64`. Use the musl packages on musl Linux.
4. The subtitle package `SubtitleExtractslator.Cli.<rid>` uses the installed [skill metadata](../SKILL.md) version and channel. Only request `--update` for an intentional subtitle CLI update. Specifying another CLI channel never selects another Loom host.
5. Verify both guides. Read the version-matched documentation and Lua builder returned by Loom before using workflow commands. The [upstream guide](https://github.com/waynebaby/Techne-Loom/blob/main/docs/en/guides/rust-native-runtime-guide.md) explains `skill start`. See [acquisition checks](binary-missing.md) if a package or guide is missing.

```bash
loom --no-compat-hint --guide
loom --no-compat-hint --version
loom --no-compat-hint --capabilities
SubtitleExtractslator.Cli --guide
```

Use `loom skill mcp stdio` for Loom tools. For [subtitle MCP](mcp.md) use the separate `cli` executable with `--mode mcp`. Confirm initialization and tool discovery before dispatch. A failure in the subtitle server does not authorize changing the Loom host.

For scripts, place `--no-compat-hint` before the Loom subcommand. The normal compatibility message on stdout precedes the JSON or property frames. MCP stdio is already protocol-only. When resuming an older session, keep its exact host and set `LOOM_NO_COMPAT_HINT=1` on that child process.

## Execution and handoff

Prepare a fresh output directory outside the skill. For a single SRT translation to Chinese with the subtitle CLI, write `context.json` there with the following content. Use the actual request's mode and language.

```json
{"request_kind":"single","mode":"cli","target_language":"zh"}
```

Replace the absolute paths and unique operation ID in this example. `start` selects the [Lua template](../assets/so-workflow/subtitle-extractslator--so-template.lua.json) and [Lua contract](../assets/so-workflow/contract.lua.json), binds the skill root and starts an external instance. The destination must be new and named `subtitle-extractslator--<purpose>.json`.

```bash
loom skill start --skill-root /absolute/skill/subtitle-extractslator --workflow-file /absolute/out/subtitle-extractslator--new.json --context-file /absolute/out/context.json --operation-id start-001
```

1. Read the last `<so_property>` boundary frame. Match its `payload.run_id` to the persisted `runId` and inspect `required_inputs`. A resumable external wait (exit code 3) still needs work. Resolve the live `transitionId` and `waitId` from the corresponding unfinished wait in `activeWaitGroups`.
2. Complete that action with the real input. Write the evidence outside the skill, then submit the live identifiers as `transition_id` and `wait_id`. For the first normalization wait, the result file has this shape. Replace every placeholder. Include the dot in `input_extension` and use a JSON Boolean for `mux_requested`.

```json
{
  "transition_id": "transition.normalize_request",
  "wait_id": "<current waitId>",
  "payload": {
    "result": {"evidence": "/absolute/out/normalized-request.json"},
    "run_id": "<current runId>",
    "input_extension": ".srt",
    "mux_requested": false
  }
}
```

3. Check the matching transition before each resume. Follow the actual field types. For object evidence use a real JSON file. For the final subtitle and summary, `payload.result` is the absolute path string. Ask for any required user choice or missing credential. Never fabricate a result.

```bash
loom skill status --workflow-file /absolute/out/subtitle-extractslator--new.json
loom skill resume --workflow-file /absolute/out/subtitle-extractslator--new.json --result-file /absolute/out/result.json --operation-id resume-001
```

4. Keep the same workflow file, run ID, `rust-so` binding, apphost and runtime version. Give each different submission a new operation ID. Reuse an ID only to replay the identical submission. After a rejection, check `loom skill status` and correct the current input before resuming. Never replace the waiting file with a new start.
5. Confirm terminal success and verify both files. Check cue numbers, timestamps, dialogue turns and line breaks. When looking for Chinese tracks, also check `chi` and `zho` if `zh` alone misses the embedded track.

### Evidence required before delivery

- For `transition.ensure_cli_runtime`, return a nonblank `result.evidence` path to the recorded package versions, RID and verified programs.
- For `transition.merge_translation`, return the absolute final SRT path in `result` and the validation record in `single_result.evidence`. Compare each source index, timestamp and position with the translated cue. Reject missing text or extra cues.
- For `transition.write_downloaded_output`, return the validation record in `result.evidence` and the verified destination in `final_subtitle_path`. Check the language, timing policy and completeness before accepting the file.
- Return the readable summary path in `result` for either summary step. Embedded track reuse needs a summary even when it produces no new file.
- When the active group has a non-null `correlationKey`, copy it unchanged to top-level `correlation_key` alongside `transition_id`, `wait_id` and `payload`. A rejected handoff stays on the current wait. Inspect the failure and correct the evidence before resuming.

## Existing sessions

Preserve each session's original binary, binding, version and external files, including sessions started from a historical CI artifact. The [released .NET lock](../assets/so-workflow/so-package-lock.released.json) records `Techne.Loom.Runtime.<rid>` `0.5.13`. The [legacy template](../assets/so-workflow/subtitle-extractslator--so-template.json) may carry older metadata. Neither a released lock nor a new public package overrides the identity of an in-progress session.
