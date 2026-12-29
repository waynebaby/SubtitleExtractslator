# Rust beta for Subtitle Extractslator

Use this profile only for new Linux x64 sessions that explicitly select the Rust beta. Read the [candidate lock](../assets/so-workflow/so-package-lock.rust-beta.json) before acquisition. Keep all downloads, runtime files, workflow copies and audits outside the installed skill. The [released lock](../assets/so-workflow/so-package-lock.json) continues to govern the released .NET path.

## Resolve the pinned candidate

1. Use the verified offline feed from [Loom CI run 52446480559](https://github.com/waynebaby/Techne-Loom/actions/runs/52446480559). If preparing that feed, download [artifact 18113067615](https://github.com/waynebaby/Techne-Loom/actions/runs/52446480559/artifacts/18113067615) with an authorized GitHub account. Check the archive SHA-256 against `runtime_restore.artifact_sha256` before extracting anything.
2. In a fresh external feed, keep only the locked `Techne.Loom.Runtime.Rust.linux-x64.0.5.16-beta.nupkg` and its `.sha512` sidecar. Verify the file size and Base64 SHA-512 against the lock, including when reusing a cache. Stop on a missing or expired artifact, an unsupported RID, or a failed check. This candidate has no public NuGet or .NET fallback.
3. From the matching [Techne-Loom checkout](https://github.com/waynebaby/Techne-Loom/tree/9f5d7bc5c1b1103e9dc86d473dfd5fbe76d21805), run its resolver with the absolute feed directory. The resolver and packages are external dependencies.

```bash
python3 scripts/ResolveLoomRuntime.py --version 0.5.16-beta --rid linux-x64 --implementation rust --feed "$FEED" --offline
```

Run the returned absolute apphost with `--guide` first. Confirm version `0.5.16-beta`, implementation `rust`, and readable guide and builder paths beneath the returned documentation root. The Loom MCP command is `loom skill mcp stdio`. The separate subtitle MCP server failed to initialize in this Linux test, so use the subtitle CLI for these scenarios.

## Subtitle CLI for this profile

Use the exact NuGet package SubtitleExtractslator.Cli.linux-x64 0.2.6 and the tools/linux-x64/SubtitleExtractslator.Cli executable. Package SHA-512 in Base64 is IR0fBS4JsZYzoRxff40hdW1Hid3MDQ3LrELj3vntseIPIn29tC3SbJM9iLKwJpa1t5hw2cQjSOJqbsqZLRJriw==. The channel bootstrap can select a later version, so avoid that path for this exact candidate. Run the native executable with --guide before its business operations.

When probing Chinese subtitle tracks, check reported language tags. This CLI can report no match for zh even if zho is present. Confirm the track before searching or translating. Check two-speaker lines after translation because group translation may join them.

## Execution and handoff

Use the exact apphost and its Lua builder to create an external copy of [the Lua template](../assets/so-workflow/subtitle-extractslator--so-template.lua.json). Set `contractBinding.assetRootPath` to the absolute skill root and retain `rust-so` and `0.5.16-beta`. Give the copy a fresh instance ID and a name matching `subtitle-extractslator--<purpose>.json`. Keep the same file and identifiers through every resume.

Run new Rust workflow operations through the exact apphost (`loom skill compile`, `loom skill run`, and `loom skill resume`, according to its validated guide). Run a copied workflow outside the skill root and preserve its exact runtime binding/version on every resume. Existing `dotnet-so` sessions stay on the exact .NET apphost/version that created them. Subtitle CLI 0.2.6 commands remain direct primitive operations; they do not replace Loom workflow authority.

For every external result, resolve the live transition and wait identifiers, then read the current required inputs. The first normalization result includes run_id matching the active runId, input_extension including its dot and a Boolean mux_requested. The result key on an object output carries an evidence path, e.g. {"result":{"evidence":"/absolute/run/step.json"}}. The producer writes that JSON outside the skill. Final subtitle and summary results are absolute path strings. Verify file existence, cue IDs, timings, line counts and dialogue turns before delivery. Do not reuse test translations for user files.

Run `loom skill status` on the persisted file after any rejected submission. Correct the payload for the current wait. Stop at prompts for missing credentials or user choices. A blocked submission is not completion. A successful subtitle run does not certify the separate Loom skill-enhancement workflow.
