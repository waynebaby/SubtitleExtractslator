# SubtitleExtractslator Beta CLI 包索引

**Rust 安装条件**　引导程序会核对 NuGet 目录中的整包 SHA-512，并检查 `tools/<rid>/runtime.json` 中的 Rust 标识、包 ID、版本、平台、入口和程序 SHA-512。若下方版本仍标为历史版本，请先[验收本地候选包](docs/skill-installation-and-build.md#local-rust-candidate)。只有发布 Rust 包并更新技能元数据后，才能执行本页的安装和恢复步骤。

预发布运行时集来自 `development` 分支。从 `nuget-beta-latest` 安装对应的 Skill 源码，或从 `development` 获取尚未发布的变更；Beta Release 不发布 skill ZIP。

## 版本规则

<!-- package-version-block:start -->
- 历史版本 `0.2.9-beta` 使用 NativeAOT，无法用于 Rust 字幕技能。
- Beta 使用全部 stable/Beta RID 包中的最高数值版本递增 patch，并且只追加精确后缀 `-beta`；不使用 alpha、preview 或 RC。
<!-- package-version-block:end -->

## 恢复本机运行时

上方版本号只适用于字幕 CLI。在包含 [Node.js 引导程序](.github/skills/subtitle-extractslator/assets/bootstrap/restore_runtime.cjs) 的技能目录中运行以下命令，需要 Node.js 20+ 和 NuGet HTTPS 访问。

```bash
node assets/bootstrap/restore_runtime.cjs --channel beta
```

通道与技能元数据相同时，默认恢复 `SKILL.md` 中的明确版本。显式切换字幕通道或加 `--update` 才查询对应通道的新版本。已知版本直接使用 NuGet flat container 的精确地址，依据 NuGet 目录的 SHA-512 校验。解析返回的 JSON，读取 `loom` 和 `cli` 两个绝对路径，以及 `loom_version`、`cli_version` 和 `rid`。分别运行两个程序的 `--guide`。

## 运行时包

各平台的可执行文件位于 `tools/<rid>/`，Rust 包还在同一目录提供 `runtime.json`。

- `SubtitleExtractslator.Cli.win-x64`
- `SubtitleExtractslator.Cli.win-arm64`
- `SubtitleExtractslator.Cli.linux-x64`
- `SubtitleExtractslator.Cli.linux-arm64`
- `SubtitleExtractslator.Cli.linux-musl-x64`
- `SubtitleExtractslator.Cli.linux-musl-arm64`
- `SubtitleExtractslator.Cli.osx-x64`
- `SubtitleExtractslator.Cli.osx-arm64`

同一个 Beta 发布集中的 RID 包使用相同预发布版本。`linux-arm`（32 位）未列入发布矩阵。

## 安装 Skill

```bash
git clone --branch development https://github.com/waynebaby/SubtitleExtractslator.git
npx skills add ./SubtitleExtractslator/.github/skills/subtitle-extractslator
```

## 工作流与旧会话

Loom 与字幕 CLI 分开锁定版本。新建 beta 会话使用 [SO 主锁](.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json) 中的 `Techne.Loom.Runtime.Rust.<rid>` `0.5.17-beta`。从 [Loom beta 包索引](https://github.com/waynebaby/Techne-Loom/blob/development/packages.beta.md) 选择同平台的包。先运行 `loom --guide`，按 [Rust 启动和交接步骤](.github/skills/subtitle-extractslator/references/rust-beta.md) 用 `loom skill start` 从 `subtitle-extractslator--so-template.lua.json` 创建外部实例。

已有会话保留原可执行文件、绑定、版本和实例。旧版 .NET `0.5.13` 的记录见 [历史锁](.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.released.json)。校验失败时停止并查看 [恢复指南](.github/skills/subtitle-extractslator/references/binary-missing.md)，不自动切换渠道、主机或版本。

[字幕 CLI 的 GitHub 发布资产](https://github.com/waynebaby/SubtitleExtractslator/releases/tag/nuget-beta-latest) 可用于核对发布记录。引导程序只从 NuGet 恢复包。
