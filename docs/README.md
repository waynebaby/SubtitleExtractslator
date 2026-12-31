# SubtitleExtractslator Documentation Index

This folder contains maintainer-facing project design and implementation documentation.

## Rust subtitle CLI and MCP

- [Run or test from source](development-and-operations.md#1-local-development-workflow)
- [Verify a local Rust candidate without publishing](skill-installation-and-build.md#local-rust-candidate)
- [Migration baseline and CLI contracts](rust-migration.md)
- [Media, decoding and OCR](rust-media.md)
- [Translation, sampling and Azure credentials](rust-translation.md)
- [OpenSubtitles authentication and HTTP](rust-opensub.md)

## Documentation boundaries

- `docs/`: design decisions, architecture, implementation mapping, maintenance guidance.
- `.github/skills/subtitle-extractslator/references/`: runtime-facing skill contract and execution references used by agent workflows.
- `.github/skills/subtitle-extractslator/assets/so-workflow/` holds the templates, contracts and locks. Per-run plans, instances and audits remain external.
- `README.md` and `README.zh-CN.md`: repository overview and quick-start usage.

This separation keeps runtime contract docs stable while allowing implementation notes to evolve.

## Terminology Glossary

Use the canonical terms below across `README*.md`, `docs/*.md`, and `.github/skills/subtitle-extractslator/references/*.md`.

| Canonical term | Definition / usage rule | Avoid variants |
| --- | --- | --- |
| supervisor/worker contract | Mandatory batch-processing model. Applies to every batch-processing scenario. | optional topology, ad-hoc batch roles |
| subagent | Delegated agent unit for bounded worker batches. | worker thread, helper bot |
| If platform supports subagents | Mandatory condition phrase for delegation behavior. | if client supports subagents, if subagents are available |
| bounded batch | Small isolated execution unit for stability and retries. | micro batch, chunk (when used as contract term) |
| single-agent loop | Fallback execution path when subagents are unavailable. | single agent loop, one agent loop |
| centralized queue state | Queue tracking state stored under temp root, not beside media files. | local queue folder beside media |
| temp root (`<temp-root>`) | `SUBTITLEEXTRACTSLATOR_TEMPDIR` when set; otherwise OS temp + `SubtitleExtractslator`. | working folder temp, media-folder temp |
| run-id (`<run-id>`) | Deterministic identifier for one queue run scope. | random session id (for queue contract) |
| queue state files | `queue.txt`, `completed.txt`, `failed.txt`, `in-progress.txt`, `run-notes.md`. | custom filename set |
| run-to-completion | Continue processing until queue is empty or only hard blockers remain. | per-batch permission loop |
| hard blocker | Real unresolved item-level blocker recorded in `failed.txt`. | transient error treated as blocker |
| planning source | Per-run maintainer-facing orchestration intent outside the skill folder, reviewed alongside the workflow template but not a public `compile` CLI input. | compile input, canonical runtime contract |
| [Rust beta workflow](../.github/skills/subtitle-extractslator/references/rust-beta.md) | New sessions use `subtitle-extractslator--so-template.lua.json`, `contract.lua.json` and `so-package-lock.json` for `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta` across eight RIDs. | switching hosts during a run |
| historical .NET workflow | `subtitle-extractslator--so-template.json` and `so-package-lock.released.json` preserve prior workflow information. Keep each active instance on its original exact host. | automatic downgrade |

## Suggested reading order

1. [System Architecture](./system-architecture.md)
2. [Implementation Map](./implementation-map.md)
3. [Development and Operations](./development-and-operations.md)
4. [Loom Rust workflow and evidence](./so-enhancement-guide.md)

## Existing deep-dive documents in this folder

- [OpenSubtitles Auth and Interface Design](./opensubtitles-auth-and-interface-design.md)
- [Skill Runtime Maintainer Notes](./skill-runtime-maintainer-notes.md)
- [Skill Installation and Build](./skill-installation-and-build.md)

## Source code landmarks

- `src/` contains the Rust CLI and MCP runtime. Refer to the [migration inventory](rust-migration.md) for comparison with the retained .NET sources.
- `tests/` contains contract tests. Unit tests are colocated with their Rust modules.
- `scripts/`: helper scripts, including external CLI runtime staging outside the skill folder.
- `.github/workflows/`: CI and release automation.
