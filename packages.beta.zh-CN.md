# SubtitleExtractslator Beta NativeAOT 包索引

预发布运行时集来自 `development` 分支。Skill 从该分支安装；Beta Release 不发布 skill ZIP。

## 版本规则

<!-- package-version-block:start -->
- 当前最新已发布的 Beta NativeAOT runtime 版本是 `0.2.7-beta`。
- Beta 使用全部 stable/Beta RID 包中的最高数值版本递增 patch，并且只追加精确后缀 `-beta`；不使用 alpha、preview 或 RC。
<!-- package-version-block:end -->

## 恢复本机运行时

Skill 每次启动都会检查此通道最新的预发布版本；仅当本机 RID 包缺失或缓存过期时才下载：

```bash
python3 assets/bootstrap/restore_runtime.py --channel beta
```

Windows 如没有 `python3`，请使用 `py -3`。Bootstrap 需要 Python 3 和访问 NuGet 的 HTTPS 网络，会验证 SHA-512 sidecar，并输出绝对可执行文件路径。

## 运行时包

每个 NuGet 包只包含 `tools/<rid>/` 下对应平台的 NativeAOT 可执行文件：

- `SubtitleExtractslator.Cli.win-x64`
- `SubtitleExtractslator.Cli.win-arm64`
- `SubtitleExtractslator.Cli.linux-x64`
- `SubtitleExtractslator.Cli.linux-arm64`
- `SubtitleExtractslator.Cli.linux-musl-x64`
- `SubtitleExtractslator.Cli.linux-musl-arm64`
- `SubtitleExtractslator.Cli.osx-x64`
- `SubtitleExtractslator.Cli.osx-arm64`

同一个 Beta 发布集中的 RID 包使用相同预发布版本。`linux-arm`（32 位）尚未通过 NativeAOT 支持验证，因此不包含在发布集中。

## 安装 Skill

```bash
git clone --branch development https://github.com/waynebaby/SubtitleExtractslator.git
npx skills add ./SubtitleExtractslator/.github/skills/subtitle-extractslator
```

## SO 增强后的 Skill 约定

1. 真正的执行依据：`.github/skills/subtitle-extractslator/assets/so-workflow/subtitle-extractslator--so-template.json`
2. 每次运行的计划：保存在 skill 目录外的维护上下文，不是 compile 输入。
3. 审计产物目录：skill 目录外的审计根目录。

Loom SO 运行时与字幕 Beta 运行时是不同的包。请遵循 [SO 锁文件](.github/skills/subtitle-extractslator/assets/so-workflow/so-package-lock.json)及 [Loom 正式版包索引](https://github.com/waynebaby/Techne-Loom/blob/main/packages.released.md)：对应 RID 的正式版 `Techne.Loom.Runtime.<rid>` `0.5.13`。 新建 Linux x64 会话时可显式选择 [Loom Rust 0.5.16-beta CI 候选版](.github/skills/subtitle-extractslator/references/rust-beta.md)，使用独立的离线锁文件。

## GitHub 回退

仅在 NuGet 不可用时使用 Beta 通道移动回退 Release；其中包含精确版本的各 RID `.nupkg` 及对应 `.nupkg.sha512` sidecar：

<https://github.com/waynebaby/SubtitleExtractslator/releases/tag/nuget-beta-latest>
