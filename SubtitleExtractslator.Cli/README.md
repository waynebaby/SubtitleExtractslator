# SubtitleExtractslator.Cli for Rust

The package contains one Rust executable for subtitle commands and the subtitle MCP server. It runs without a .NET runtime or a Rust toolchain. Media operations use FFmpeg and FFprobe. Set `FFMPEG_BIN_DIR` if both programs are outside your search path.

## Verify the package

Use the RID that matches the operating system, CPU architecture and Linux C library. All eight packages in a release set share one version. Use the [stable index](https://github.com/waynebaby/SubtitleExtractslator/blob/main/packages.released.md) or [beta index](https://github.com/waynebaby/SubtitleExtractslator/blob/development/packages.beta.md) for the selected channel.

For the installed skill, run the following command from its root with Node.js 20+ and NuGet HTTPS access.

```bash
node assets/bootstrap/restore_runtime.cjs
```

The bootstrap verifies the NuGet catalog SHA-512 for the archive. It checks `tools/<rid>/runtime.json` for the Rust implementation, matching package identity and executable SHA-512. A legacy package or cache entry with the same filename cannot substitute for a verified Rust release. Stop if verification fails.

Use the absolute `cli` path in the result. The independent `loom` path belongs to workflow orchestration. The skill's version and channel select the subtitle package by default. Request `--update` only for an intentional subtitle CLI update.

## Run the executable

Replace the sample path with the verified path. On Windows use the executable with the `.exe` suffix.

```bash
/absolute/path/SubtitleExtractslator.Cli --guide
/absolute/path/SubtitleExtractslator.Cli --version
/absolute/path/SubtitleExtractslator.Cli --capabilities
/absolute/path/SubtitleExtractslator.Cli --mode cli probe --input "movie.mkv" --lang zh
```

Check the guide for the Rust implementation and compare the version with `cli_version`. To run the subtitle MCP server, set the client's command to the same executable and its arguments to `["--mode", "mcp"]`. Confirm that `tools/list` agrees with `--capabilities`. Translation and bitmap OCR require client sampling in MCP mode. CLI mode uses the configured HTTP provider.

## Build from source

In the [source repository](https://github.com/waynebaby/SubtitleExtractslator), run `cargo run --locked -- --guide` from the root. The Rust source is in `src/`. The retained C# project supports behavior comparisons only.
