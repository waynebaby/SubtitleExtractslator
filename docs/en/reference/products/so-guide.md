# SO Guide (Local Pointer)

This historical local lookup path is a pointer, not a version-matched runtime guide. Run the locked Loom apphost's `loom --guide` and read the returned guide.

New Linux x64 sessions can explicitly select the [Rust beta profile](../../../../.github/skills/subtitle-extractslator/references/rust-beta.md) for Loom SO 0.5.16-beta. It uses a separate offline CI package, Lua template and lock. Keep existing sessions on their original apphost and version.

Released references:
- packages index: https://github.com/waynebaby/Techne-Loom/blob/main/packages.released.md
- guide (en): https://github.com/waynebaby/Techne-Loom/blob/main/docs/en/guides/so-guide.md
- guide (zh-CN): https://github.com/waynebaby/Techne-Loom/blob/main/docs/zh-cn/guides/so-guide.md

Current runtime lock:
- package: Techne.Loom.Runtime.<rid>
- channel: released
- resolved version: 0.5.13
- lock file: .github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json

Execution authority reminder:
- Official skill runs are only `loom skill run` and `loom skill resume` (`loom.exe` on Windows).
- Direct CLI and direct MCP are runtime primitives only, not official skill execution history.
