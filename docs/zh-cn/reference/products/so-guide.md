# SO Guide（本地指引）

这个历史本地路径只是指引，并非与运行时版本匹配的指南。请运行锁定的 Loom apphost 的 `loom --guide`，并阅读返回的指南。

新建 Linux x64 会话时，可显式选择 [Loom SO 0.5.16-beta 的 Rust 验证流程](../../../../.github/skills/subtitle-extractslator/references/rust-beta.md)，使用单独的 CI 离线包、Lua 模板和锁文件。已有会话继续使用原有的运行时和版本。

正式版参考：
- packages index: https://github.com/waynebaby/Techne-Loom/blob/main/packages.released.md
- guide (zh-CN): https://github.com/waynebaby/Techne-Loom/blob/main/docs/zh-cn/guides/so-guide.md
- guide (en): https://github.com/waynebaby/Techne-Loom/blob/main/docs/en/guides/so-guide.md

当前运行时锁定：
- package: Techne.Loom.Runtime.<rid>
- channel: released
- resolved version: 0.5.13
- lock file: .github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json

执行权提醒：
- 官方技能运行只承认 `loom skill run` 和 `loom skill resume`（Windows 使用 `loom.exe`）。
- 直接 CLI 与直接 MCP 只是运行时原语，不计入官方技能执行历史。
