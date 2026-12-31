# Missing executable or failed verification

## Recover a new installation

Require a published `SubtitleExtractslator.Cli.<rid>` package with `tools/<rid>/runtime.json`. Its `implementation` must be `rust`, its ID, version, RID and entry point must agree with the selected package, and its Base64 SHA-512 must match the executable. The NuGet catalog hash covers the entire archive separately. Downloads, cached copies and explicit updates must pass both checks.

Older NativeAOT packages use the same name. When only these are available, report the missing Rust release and stop. A development build or candidate package is for standalone or isolated testing only.

1. In the installed skill directory, check `node --version` (20 or newer) and HTTPS access to `api.nuget.org`. Run `node assets/bootstrap/restore_runtime.cjs`. For proxy support prefer Node.js 22.21+ or 24.5+.
2. Match the returned `rid` against the [main lock](../assets/so-workflow/so-package-lock.json). The lock pins `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta`. The separate `SubtitleExtractslator.Cli.<rid>` version comes from `SKILL.md`. Check both `loom_version` and `cli_version`.
3. If a cache appears damaged, retry with `--cache-root` pointing to a fresh external directory. Keep any active run's original files intact. Do not place executables inside the skill or install a .NET runtime for the Rust CLI.
4. Use the absolute `loom` and `cli` paths from the JSON output. Run each with `--guide`. If media tools are missing, follow [local paths](localpaths.md) and set `FFMPEG_BIN_DIR`.
5. On a failed download or checksum, stop and identify the failed package, RID and exact version. Do not change the channel, substitute .NET or accept an unverified archive. Resume existing sessions only with their original apphost.

## Check NuGet manually

Use the exact flat-container URL for a known version. Lowercase the package ID and normalized version in `https://api.nuget.org/v3-flatcontainer/<id>/<version>/<id>.<version>.nupkg`. For example, the [Linux x64 Loom package](https://api.nuget.org/v3-flatcontainer/techne.loom.runtime.rust.linux-x64/0.5.17-beta/techne.loom.runtime.rust.linux-x64.0.5.17-beta.nupkg) is specific to glibc x64. Do not pick the newest entry from a version list to repair a pinned download.

Verify the archive bytes against the matching NuGet catalog entry's Base64 SHA-512 (`packageHashAlgorithm` and `packageHash`). The Loom lock records the expected hash and size for each RID. Do not append a checksum suffix to the package URL. If the required integrity information is missing or differs, stop before extraction.

If NuGet serves the archive before its registration or catalog entry, the bootstrap keeps the bytes and retries the missing metadata after one and two seconds. A “verification pending” error means the bytes could not be authenticated yet. Retry the same version later. The skill does not install those bytes or switch Loom hosts.

<!-- release-links:start -->
- [Subtitle stable packages](https://github.com/waynebaby/SubtitleExtractslator/blob/main/packages.released.md)
- [Subtitle beta packages](https://github.com/waynebaby/SubtitleExtractslator/blob/development/packages.beta.md)
- [Loom beta packages](https://github.com/waynebaby/Techne-Loom/blob/development/packages.beta.md)
<!-- release-links:end -->

Return to [Rust setup and handoff](rust-beta.md) after both guides pass.
