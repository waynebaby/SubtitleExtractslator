# SubtitleExtractslator Skill Build and Installation

The subtitle CLI package must include `tools/<rid>/runtime.json` identifying the Rust executable and its SHA-512. The bootstrap checks the package against the NuGet catalog and rejects legacy NativeAOT archives and caches. Until a matching Rust package is published and selected in skill metadata, stop startup. Standalone development tests can use `cargo run --locked -- --guide` from the repository root.

This document follows the repository skill layout and runtime packaging contract.

The skill is installed from the GitHub repository. The release workflows target RID-specific Rust NuGet runtime packages. The skill directory remains binary-free.

## Skill Folder

Skill root:

- `.github/skills/subtitle-extractslator/` in this repository

Required file:

- `.github/skills/subtitle-extractslator/SKILL.md`

Keep the installed skill tree intact. New beta sessions need these assets under the skill root.

- [Bootstrap and supporting modules](../.github/skills/subtitle-extractslator/assets/bootstrap/)
- [Runtime references](../.github/skills/subtitle-extractslator/references/)
- [Lua template](../.github/skills/subtitle-extractslator/assets/so-workflow/subtitle-extractslator--so-template.lua.json) and [contract](../.github/skills/subtitle-extractslator/assets/so-workflow/contract.lua.json)
- [SO lock](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) for the public NuGet package `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta`

The [Loom beta index](https://github.com/waynebaby/Techne-Loom/blob/development/packages.beta.md) and [Rust setup and handoff](../.github/skills/subtitle-extractslator/references/rust-beta.md) describe the host. Preserve the [historical .NET lock](../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.released.json) and legacy template. Continue existing sessions with their original apphost and files.

No README is placed inside the skill folder.

Binary-free rule:

1. Do not ship `.github/skills/subtitle-extractslator/assets/bin/` in the final skill package.
2. Do not publish a skill ZIP. Install the skill source from the repository:
   - Stable: `npx skills add waynebaby/SubtitleExtractslator --skill subtitle-extractslator`
   - Beta: install from the `development` branch of this repository.
3. From the installed skill root run `node assets/bootstrap/restore_runtime.cjs` with Node.js 20+ and NuGet HTTPS access. The default subtitle CLI version comes from `SKILL.md`. `--update` explicitly requests a newer CLI. Loom stays locked independently.
4. The bootstrap verifies the exact NuGet archives against catalog SHA-512. Read `loom`, `cli`, `loom_version`, `cli_version` and `rid` from its JSON. Run both absolute executables with `--guide` before starting. On failure see [recovery steps](../.github/skills/subtitle-extractslator/references/binary-missing.md).

The runtime package IDs follow `SubtitleExtractslator.Cli.<rid>` and are published at one shared version per channel release set. Supported RIDs are:

`win-x64`, `win-arm64`, `linux-x64`, `linux-arm64`, `linux-musl-x64`, `linux-musl-arm64`, `osx-x64`, and `osx-arm64`.

`linux-arm` (32-bit) is not included in Rust releases.

## NuGet Trusted Publishing

The stable and Beta workflows use GitHub OIDC through `NuGet/login@v1`; they do not read a long-lived `NUGET_API_KEY` secret. Before enabling package pushes, register trusted publishers on NuGet.org for `waynebaby/SubtitleExtractslator`:

- Stable workflow: `.github/workflows/release-nuget-stable.yml`, GitHub environment `release-main`.
- Beta workflow: `.github/workflows/release-nuget-beta.yml`, GitHub environment `release-development`.

Both publish jobs request `id-token: write`. GitHub Release fallback assets remain available, but a missing or invalid OIDC trust configuration fails the publish job before fallback assets are replaced.

Package indexes:

   - `https://github.com/waynebaby/SubtitleExtractslator/blob/main/packages.released.md`
   - `https://github.com/waynebaby/SubtitleExtractslator/blob/development/packages.beta.md`

## Build Locally (Contributor Path)

From repository root, stage the source-only skill folder:

```powershell
New-Item -ItemType Directory -Path ".\tmp\skill\subtitle-extractslator\references" -Force | Out-Null
New-Item -ItemType Directory -Path ".\tmp\skill\subtitle-extractslator\assets\so-workflow" -Force | Out-Null
New-Item -ItemType Directory -Path ".\tmp\skill\subtitle-extractslator\assets\bootstrap" -Force | Out-Null
Copy-Item ".\.github\skills\subtitle-extractslator\SKILL.md" ".\tmp\skill\subtitle-extractslator\SKILL.md" -Force
Copy-Item ".\.github\skills\subtitle-extractslator\references\*" ".\tmp\skill\subtitle-extractslator\references" -Recurse -Force
Copy-Item ".\.github\skills\subtitle-extractslator\assets\so-workflow\*" ".\tmp\skill\subtitle-extractslator\assets\so-workflow" -Recurse -Force
Copy-Item ".\.github\skills\subtitle-extractslator\assets\bootstrap\*" ".\tmp\skill\subtitle-extractslator\assets\bootstrap" -Recurse -Force
```

```bash
mkdir -p ./tmp/skill/subtitle-extractslator/references
mkdir -p ./tmp/skill/subtitle-extractslator/assets/so-workflow
mkdir -p ./tmp/skill/subtitle-extractslator/assets/bootstrap
cp ./.github/skills/subtitle-extractslator/SKILL.md ./tmp/skill/subtitle-extractslator/SKILL.md
cp -R ./.github/skills/subtitle-extractslator/references/* ./tmp/skill/subtitle-extractslator/references/
cp -R ./.github/skills/subtitle-extractslator/assets/so-workflow/* ./tmp/skill/subtitle-extractslator/assets/so-workflow/
cp -R ./.github/skills/subtitle-extractslator/assets/bootstrap/* ./tmp/skill/subtitle-extractslator/assets/bootstrap/
```

## Runtime Package Build Examples

Use a runner matching the RID, Cargo, Python 3, PowerShell and the .NET SDK for packaging. The helper builds the Rust executable via `scripts/pack_rust.py` and uses `scripts/RustRuntime.csproj` only for NuGet packaging. The example version is for local testing.

```powershell
./scripts/pack-rid-runtime.ps1 -Rid win-x64 -PackageVersion 0.1.0 -OutputRoot artifacts
```

```bash
pwsh -NoProfile -File ./scripts/pack-rid-runtime.ps1 -Rid linux-arm64 -PackageVersion 0.1.0 -OutputRoot artifacts
```

For a Linux x64 candidate, verify the bootstrap against a disposable local CLI feed and the real locked Loom package. This checks binary identity and session handling. Public NuGet verification remains a separate release step.

```bash
python3 scripts/pack_rust.py linux-x64 0.1.0
python3 scripts/verify_candidate.py artifacts/nuget/linux-x64/SubtitleExtractslator.Cli.linux-x64.0.1.0.nupkg 0.1.0
```

## Validation Checklist

1. `SKILL.md` exists with valid YAML frontmatter.
2. Skill folder name is kebab-case.
3. No skill ZIP or `subtitle-extractslator/assets/bin/` is published.
4. The main lock, Lua template and contract agree on the new runtime. The old .NET files remain available.
5. Verify both package identities and read the matching guides. Use `loom skill start` with the absolute skill root and a new external instance. Verify real result handoffs and `loom skill resume` before stating compatibility.
