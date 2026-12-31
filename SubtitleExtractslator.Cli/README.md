# SubtitleExtractslator.Cli

The Rust executable in `src/` provides the CLI and MCP modes for all RID packages. The C# project in this directory is retained for behavior comparisons.

The subtitle CLI package must include `tools/<rid>/runtime.json` identifying the Rust executable and its SHA-512. The bootstrap checks the package against the NuGet catalog and rejects legacy NativeAOT archives and caches. Until a matching Rust package is published and selected in skill metadata, stop startup. Standalone development tests can use `cargo run --locked -- --guide` from the repository root.

It provides deterministic subtitle probing, extraction, OpenSubtitles candidate lookup/download, and context-aware translation while preserving SRT timing and structure.

## Channel And Installation

Stable and beta package indexes:

- Stable index: <https://github.com/waynebaby/SubtitleExtractslator/blob/main/packages.released.md>
- Stable index (zh-CN): <https://github.com/waynebaby/SubtitleExtractslator/blob/main/packages.released.zh-CN.md>
- Beta index: <https://github.com/waynebaby/SubtitleExtractslator/blob/development/packages.beta.md>
- Beta index (zh-CN): <https://github.com/waynebaby/SubtitleExtractslator/blob/development/packages.beta.zh-CN.md>

Each `SubtitleExtractslator.Cli.<rid>` package contains a native executable in `tools/<rid>/`. All eight RIDs in a release set share one CLI version. Run the bootstrap from the repository root with Node.js 20+ and NuGet HTTPS access.

```bash
node .github/skills/subtitle-extractslator/assets/bootstrap/restore_runtime.cjs
```

The JSON result includes `cli`, `cli_version`, `loom`, `loom_version` and `rid`. Use the absolute `cli` path for subtitle work. The default CLI version and channel come from [SKILL.md](../.github/skills/subtitle-extractslator/SKILL.md). Only request `--update` for an intentional CLI update. The independent [SO lock](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) selects `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta` for new beta sessions. See [Rust workflow setup](../.github/skills/subtitle-extractslator/references/rust-beta.md) for `loom --guide` and `loom skill start`.

The bootstrap verifies NuGet archives using catalog SHA-512. If verification fails, follow [recovery guidance](../.github/skills/subtitle-extractslator/references/binary-missing.md). Running the native CLI requires no .NET runtime. Media processing requires FFmpeg.

## Guide-First Entry

Run the subtitle executable's own guide before CLI or MCP work.

```bash
<absolute-path>/SubtitleExtractslator.Cli --guide
```

Current builds also support `--version` for the package version and `--capabilities` for the JSON command and MCP tool list. Check MCP initialization and tool discovery separately. Earlier versions may lack these diagnostics.

## Typical Command Entry

```bash
<absolute-path>/SubtitleExtractslator.Cli --mode cli probe --input "movie.mkv" --lang zh
```

```bash
<absolute-path>/SubtitleExtractslator.Cli --mode mcp
```

## Relationship To Skill

The skill source remains discoverable via repository installation and acts as a routing layer. It stays binary-free and does not ship runtime DLLs, platform bins, or a ZIP release. Native runtime packages are published separately for each supported RID.
