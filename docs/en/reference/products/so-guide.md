# SO guide for Subtitle Extractslator

This historical lookup path points to the current instructions. For a new beta session, the [SO lock](../../../../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) selects the public `Techne.Loom.Runtime.Rust.<rid>` package at `0.5.17-beta` for all eight supported RIDs. The Rust subtitle CLI has its own version. Startup requires a published Rust CLI package with a verified `runtime.json` manifest.

From the skill root, run `node assets/bootstrap/restore_runtime.cjs` with Node.js 20+. Use the returned absolute `loom` path below. First read the guide returned by `--guide`. Prepare the external output directory and context file as described in [Rust setup and handoff](../../../../.github/skills/subtitle-extractslator/references/rust-beta.md).

```bash
loom --guide
loom skill start --skill-root /absolute/skill/subtitle-extractslator --workflow-file /absolute/out/subtitle-extractslator--new.json --context-file /absolute/out/context.json --operation-id start-001
```

Use `loom skill resume` on the same external file. Keep existing sessions on their original host, binding and version. The [historical lock](../../../../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.released.json) records .NET 0.5.13.

- [Loom beta packages](https://github.com/waynebaby/Techne-Loom/blob/development/packages.beta.md)
- [Upstream Rust guide](https://github.com/waynebaby/Techne-Loom/blob/development/docs/en/guides/rust-native-runtime-guide.md)
- [中文](../../../zh-cn/reference/products/so-guide.md)
