# juxing-jianying-edit

这是独立的 Agent Skill 发布包，供宿主大模型编排漫剧剪辑、素材匹配、草稿构建与成片验收。
包内包含 Jianying Headless Python 后端源码和对应平台的预编译原生辅助程序；Python 代码以
`.py` 运行，不编译进二进制。

使用者安装生成的 `juxing-jianying-edit` 目录即可，不需单独检出 `jianying-headless` 或安装
C++ 编译器。剪映应用不随 Skill 包分发。

## 用户安装

1. 解压与系统匹配的 `juxing-jianying-edit-<platform>-<architecture>.zip`。
2. 将解压出的完整 `juxing-jianying-edit` 目录安装到 Codex 支持的 Skills 目录；不要只复制
   `SKILL.md`。
3. 安装对应版本的剪映、Python 3.9+、FFmpeg 和 ffprobe。
4. 打开 Skill 目录，在 Windows PowerShell 或 macOS 终端运行：

```text
python scripts/headless_draft.py doctor
```

Windows 会自动读取剪映的自定义草稿目录，`doctor` 的 `draft_root` 显示实际目标；
也可用环境变量 `JIANYING_DRAFT_ROOT` 显式指定已初始化的草稿目录。
H.264 `yuvj420p` 原片可直接构建，无需预先转码。
字幕的 `font_path` 优先于 `--font`，未指定字体时自动选择本机可用默认字体；
字体复制进草稿，原片和字体源文件保持原样。

Windows 适配剪映专业版 11.6.0.14552。macOS 包按构建时固定的 arm64 剪映 profile 适配，
其版本和组件哈希记录在包内 `runtime-binaries.json`。

## 源码仓库发布打包

以下命令仅在 `jianying-headless` 源码仓库根目录执行。Windows x64 构建机需安装 MSVC x64
Build Tools；Apple Silicon macOS 构建机需安装项目要求的 Xcode/Command Line Tools。脚本会自动
编译原生 helper、组装 Skill 后端与文档、生成哈希清单，并在压缩前执行包自检。已安装的客户
发布包不包含这些维护者打包脚本；客户机不需要 C++ 编译工具。

```powershell
python tools\package_skill_windows.py
```

```bash
python3 tools/package_skill_macos.py
```

## 运行前提

macOS 客户机: Apple Silicon、Python 3.9+、FFmpeg / ffprobe，以及匹配版本的
原版剪映。11.5.0 为主版本，11.4.2 为兼容版本，两者支持草稿和原生导出；
11.4.0 仅保留历史草稿配置。导出快照必须与当前运行版本一致。
Windows 客户机: Windows x64、Python 3.9+、FFmpeg / ffprobe 和剪映
11.6.0.14552；MSVC 只需在构建发布包的机器上安装。支持只读检查、默认原生多轨构建（视频/音频/文字）、六类捕获蒙版、叠化、`摇摆`、
`超清自然`、`综艺-裂缝花字`、既有草稿独立副本编辑、复合片段离线构建与回读及固定 profile
原生保存/登记、精确版本 native headless exporter，也提供 FFmpeg 和剪映 UI 导出路径。
剪映 UI 导出计划与结果校验单独进行。每类真实应用验收均限已测 fixture；
额外特效资源、所有编辑操作组合、项目形状和其它 Windows 剪映版本仍未覆盖。
详见[平台功能矩阵](../../docs/PLATFORM-PARITY.md)和[Windows 原生草稿](../../docs/windows-native.md)。
精确工具链和哈希限制见核心项目说明；版本范围以各自文档列出的验证配置为准。

Windows 固定版本还支持[剪映原生离线字幕识别](references/native-captions-windows.md)：
`captions discover` 检查系统登记和常见安装位置，区分缺模型的二进制副本与完整安装；
`captions recognize` 全程无界面读取安装目录里的 SDK/本地模型，输出 SRT、逐词时间戳与文字轨，
`captions add-to-plan` 处理源片裁剪和常速变速；`--single-line` 支持固定字号、水平居中、
画布像素坐标位置、真实字体测宽和按词时间戳拆条。用户可直接说“导入素材、识别字幕，
字号13，X=0/Y=-900，每条单行且合理断句”，Agent 负责全部中间计划与断句复核。
单行测宽需要 `requirements-fonts.txt` 的 fontTools；模型与 DLL 不随 Skill 打包。
非默认应用安装位置可设置 `JIANYING_APP_ROOT`，覆盖 Windows 识别/build/publish/export。

剪辑计划可以直接由用户或 Agent 提供，不强制使用付费 ASR。`asr_once.py` 仅是可选
去重包装器，需要另行提供兼容的转写执行器；`YICHEN_ASR_EXECUTOR` 可以指定它的
本机路径，默认检查当前用户的 `scripts/transcribe.py`。该执行器及任何凭据不随包分发。

自动音效同样是可选步骤：`openverse_sfx.py` 联网访问 Openverse 与 Freesound，挑选的
音效保留各自的 CC 许可，其中 CC BY-NC 禁止商用。不需要时不运行它；草稿 build/publish
不联网。

要从剧本和素材自动制作漫剧，按[漫剧 Agent 工作流](references/comic-drama-workflow.md)
向 Agent 描述目标即可。Agent 负责素材盘点、镜头匹配、时间线规划和成片质检；用户无需
编写剪辑计划 JSON。Headless 引擎负责生成、校验并导出可编辑草稿和 MP4。

详细操作见 [SKILL.md](SKILL.md)。本 Skill 不授权自动上传视频、公开草稿、购买资源
或将剪映官方文件重新分发。来源和许可边界见
[dependencies-and-notices.md](references/dependencies-and-notices.md)。

## 许可

原创部分采用[个人学习和非商业使用条款](LICENSE)，商业用途须取得作者明确书面授权。
第三方内容保留各自原许可证；本 Skill 不授予剪映程序库、账号、素材或服务的使用权。
