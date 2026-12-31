# SubtitleExtractslator Beta CLI Packages

**Rust installation requirements**

The bootstrap checks the archive SHA-512 against the NuGet catalog. It also checks the Rust identity, package ID, version, RID, entry point and executable SHA-512 in `tools/<rid>/runtime.json`. If the version below is marked historical, use [local candidate verification](docs/skill-installation-and-build.md#local-rust-candidate) until the channel publishes a Rust package and the skill metadata selects it.

The prerelease runtime set is published from `development`. Install the matching skill source from `nuget-beta-latest`, or use `development` for unreleased changes; Beta releases do not publish skill ZIPs.

## Version

<!-- package-version-block:start -->
- Historical version `0.2.9-beta` uses NativeAOT and is incompatible with the Rust subtitle skill.
- Beta selects the next patch after the highest numeric version across stable/Beta RID packages and appends exactly `-beta`; alpha, preview, and RC suffixes are not used.
<!-- package-version-block:end -->

## Restore the Host Runtime

The version above applies to the subtitle CLI. From a skill installation containing the [Node.js bootstrap](.github/skills/subtitle-extractslator/assets/bootstrap/restore_runtime.cjs), use Node.js 20+ with HTTPS access to NuGet.

```bash
node assets/bootstrap/restore_runtime.cjs --channel beta
```

The matching channel restores the exact CLI version in `SKILL.md`. An explicit channel change or `--update` queries the requested CLI channel. Known versions use exact NuGet flat-container URLs with catalog SHA-512 verification. Read the absolute `loom` and `cli` paths plus `loom_version`, `cli_version` and `rid` from the returned JSON. Run each executable with `--guide`.

## Runtime Packages

Each package places the executable under `tools/<rid>/`. Rust packages also carry `runtime.json` in this directory.

- `SubtitleExtractslator.Cli.win-x64`
- `SubtitleExtractslator.Cli.win-arm64`
- `SubtitleExtractslator.Cli.linux-x64`
- `SubtitleExtractslator.Cli.linux-arm64`
- `SubtitleExtractslator.Cli.linux-musl-x64`
- `SubtitleExtractslator.Cli.linux-musl-arm64`
- `SubtitleExtractslator.Cli.osx-x64`
- `SubtitleExtractslator.Cli.osx-arm64`

All RID package IDs in a Beta release set share one prerelease version. `linux-arm` (32-bit) is not included.

## Install the Skill

```bash
git clone --branch development https://github.com/waynebaby/SubtitleExtractslator.git
npx skills add ./SubtitleExtractslator/.github/skills/subtitle-extractslator
```

## Workflow and existing sessions

Loom and the subtitle CLI are versioned independently. New beta sessions use the [SO lock](.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) for `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta` from the [Loom beta index](https://github.com/waynebaby/Techne-Loom/blob/development/packages.beta.md). Run `loom --guide` first. Follow the [Rust handoff procedure](.github/skills/subtitle-extractslator/references/rust-beta.md) to create an external instance from `subtitle-extractslator--so-template.lua.json` with `loom skill start`.

Keep each active session's original executable, binding, version and instance. The [historical lock](.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.released.json) records .NET `0.5.13`. On verification failure stop and use the [recovery guide](.github/skills/subtitle-extractslator/references/binary-missing.md). Never switch channels, hosts or versions automatically.

[GitHub release assets](https://github.com/waynebaby/SubtitleExtractslator/releases/tag/nuget-beta-latest) are available for release inspection. The bootstrap restores from NuGet only.
