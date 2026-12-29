# SubtitleExtractslator Beta NativeAOT Packages

The prerelease runtime set is published from `development`. Install the skill source from that branch; Beta releases do not publish skill ZIPs.

## Version

<!-- package-version-block:start -->
- Current latest published Beta NativeAOT runtime version: `0.2.7-beta`.
- Beta selects the next patch after the highest numeric version across stable/Beta RID packages and appends exactly `-beta`; alpha, preview, and RC suffixes are not used.
<!-- package-version-block:end -->

## Restore the Host Runtime

The skill checks the latest prerelease version on every run and downloads only the host RID package when its versioned cache is missing:

```bash
python3 assets/bootstrap/restore_runtime.py --channel beta
```

On Windows, use `py -3` if `python3` is not available. The bootstrap requires Python 3 and HTTPS access to NuGet. It verifies the package's SHA-512 sidecar and prints the absolute executable path.

## Runtime Packages

Each package contains one NativeAOT executable under `tools/<rid>/`:

- `SubtitleExtractslator.Cli.win-x64`
- `SubtitleExtractslator.Cli.win-arm64`
- `SubtitleExtractslator.Cli.linux-x64`
- `SubtitleExtractslator.Cli.linux-arm64`
- `SubtitleExtractslator.Cli.linux-musl-x64`
- `SubtitleExtractslator.Cli.linux-musl-arm64`
- `SubtitleExtractslator.Cli.osx-x64`
- `SubtitleExtractslator.Cli.osx-arm64`

All RID package IDs in a Beta release set share one prerelease version. `linux-arm` (32-bit) is not included because it has not passed the NativeAOT support gate.

## Install the Skill

```bash
git clone --branch development https://github.com/waynebaby/SubtitleExtractslator.git
npx skills add ./SubtitleExtractslator/.github/skills/subtitle-extractslator
```

## SO-Enhanced Skill Contract

1. Execution basis: `.github/skills/subtitle-extractslator/assets/so-workflow/subtitle-extractslator--so-template.json`
2. Per-run plan: maintainer context outside the skill folder, not a compile input.
3. Audit artifacts: an external audit root outside the skill folder.

The Loom SO runtime is separate from the subtitle Beta runtime. Follow the [SO lock](.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) and the [Loom released package index](https://github.com/waynebaby/Techne-Loom/blob/main/packages.released.md): released `Techne.Loom.Runtime.<rid>` version `0.5.13`. New Linux x64 sessions can explicitly use the [Loom Rust 0.5.16-beta CI candidate](.github/skills/subtitle-extractslator/references/rust-beta.md) with its own offline lock.

## GitHub Fallback

Use the moving Beta fallback release only when NuGet is unavailable. It contains exact-version RID `.nupkg` files and matching `.nupkg.sha512` sidecars:

<https://github.com/waynebaby/SubtitleExtractslator/releases/tag/nuget-beta-latest>
