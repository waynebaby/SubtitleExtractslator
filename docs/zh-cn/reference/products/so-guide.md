# Subtitle Extractslator 的 SO 使用指南

这里是旧版查找路径，实际操作请阅读可执行程序返回的同版本指南。新建 beta 会话时，[SO 主锁](../../../../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) 选择公开的 `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta`，覆盖八个 RID。Rust 字幕 CLI 的版本单独管理。启动前必须有已发布的 Rust 字幕包，并通过 `runtime.json` 校验。

在技能目录下用 Node.js 20+ 运行 `node assets/bootstrap/restore_runtime.cjs`。将示例中的 `loom` 替换为返回的绝对路径，先阅读 `--guide` 返回的指南，再按[启动和交接步骤](../../../../.github/skills/subtitle-extractslator/references/rust-beta.md)准备外部输出目录和上下文文件。

```bash
loom --guide
loom skill start --skill-root /absolute/skill/subtitle-extractslator --workflow-file /absolute/out/subtitle-extractslator--new.json --context-file /absolute/out/context.json --operation-id start-001
```

使用 `loom skill resume` 恢复同一个外部实例。已有会话沿用原主机、绑定和版本。[历史锁](../../../../.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.released.json) 记录 .NET 0.5.13。

- [Loom beta 包索引](https://github.com/waynebaby/Techne-Loom/blob/development/packages.beta.md)
- [上游 Rust 指南](https://github.com/waynebaby/Techne-Loom/blob/development/docs/zh-cn/guides/rust-native-runtime-guide.md)
- [English](../../../en/reference/products/so-guide.md)
