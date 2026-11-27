# Jianying Headless

面向 macOS 与 Windows 剪映专业版的本地自动化工具。通过结构化剪辑计划生成草稿，
在独立副本中修改 macOS 多轨工程，并按平台使用剪映引擎或 FFmpeg 生成成片。

**macOS：11.5.0 主版本、11.4.2 兼容版本；Windows：11.6.0.14552 固定适配版本，含原生多轨与 headless 导出**

**macOS 首次使用请从 [从零生成第一个剪映草稿](docs/GETTING-STARTED.md) 开始。**
教程包含安装前提、环境检查、拖入自己的视频、首页登记、保存重开和常见报错处理。
11.5.0 仍需匹配具体安装身份与工具链，尚不保证任意电脑安装即用。

项目适用于 AI 视频工作流的工程交接、批量草稿生成和 Agent 辅助剪辑。
提供 Python 命令行入口及配套 Agent Skill。它不是剪映官方 SDK，运行时需要安装匹配版本的剪映。

## 核心功能

| 功能 | 支持范围 |
| --- | --- |
| 生成剪映草稿 | macOS 保留多轨视频、音频、字幕和标题；Windows 可选单段扁平化或原生视频/音频/文字多轨 |
| 导入本地素材 | 视频、PNG、JPEG、GIF、配音、音乐和音效 |
| 本地字体 | 新建文字或在副本中换字体，静态 OTF/TTF 随草稿保存；Windows 另支持 TTC/OTC 集合第 0 面；详见[字体说明](docs/LOCAL-FONTS.md) |
| 基础动画 | macOS 原生草稿与 Windows 原生多轨 / FFmpeg 渲染均支持已覆盖的线性变换、透明度和音量关键帧 |
| 原生效果 | macOS 支持六类几何蒙版、叠化转场和原生轻微抖动；Windows 11.6 支持六类蒙版、叠化、捕获的 `摇摆`、`超清自然` 和 `综艺-裂缝花字`。Windows 尚无 macOS 轻微抖动的原生资源绑定 |
| 编辑已有工程 | macOS 与 Windows 11.6 均可检查源草稿，并在带源哈希前置条件的独立副本中执行受限操作集 |
| Windows 工程检查 | 只读解密并检查本机草稿的轨道、片段、引用与素材文件清单 |
| 视频导出 | macOS 使用已配置版本的剪映引擎；Windows 11.6.0.14552 可使用剪映 native headless、剪映 UI 或 FFmpeg 导出并校验 |
| 环境与工程检查 | 核对运行版本、组件身份、素材完整性和草稿保存结果 |
| Windows 原生草稿 | 适配剪映 11.6.0.14552，默认生成原生视频/音频/文字多轨草稿；单段扁平草稿为显式兼容后端 |

macOS 核心流程为：**素材与剪辑计划 → 可编辑多轨草稿 → 原生引擎导出**；
Windows 流程为：**素材与剪辑计划 → 原生多轨草稿或 FFmpeg 渲染快照 → 剪映 headless / UI / FFmpeg MP4**。
剪映中后续手工修改的内容不会自动同步回原计划或旧导出快照。

## Windows 原生草稿与 MP4 导出

Windows 原生草稿适配剪映专业版 **11.6.0.14552**。Windows `build/create` 默认构造独立原生视频/音频/文字轨；`--backend flattened` 保留 FFmpeg 单段兼容路径。原生多轨可绑定六种捕获蒙版、叠化、`摇摆`、`超清自然` 和 `综艺-裂缝花字`，这些均受本机捕获资源和参数范围限制。
扁平化流程可在剪映中打开和继续编辑，
但原计划中的多轨、字幕和效果已经合成为该片视频，不会保留为独立轨道。原生多轨会把输入素材和文字保留为独立时间线对象；本机 11.6.0.14552 视频/音频/文字与单效果样例已完成播放、保存和冷重开验收。在线保存后，
剪映会自行重写加密文件和目录，`verify-live` 校验时间线、唯一片段、素材哈希及首页登记。

依赖精确版本剪映、Python 3.9+、FFmpeg/ffprobe，以及 MSVC x64 C++ 工具；首次 `doctor` 会按
固定源码构建元数据桥并校验应用和 `videoeditor.dll` 哈希。构建命令见
[Windows 原生草稿](docs/windows-native.md)。

Windows FFmpeg 渲染快照仍可独立使用，命令前缀为 `render-`，例如 `render-build` 和
`render-verify-build`。它不需要剪映，也不生成剪映草稿。

Windows `export` 默认使用剪映原生 headless exporter；FFmpeg 是显式 fallback（`--backend windows-ffmpeg`），渲染快照可用 `render-export`。Windows 扁平草稿、原生多轨构建及非复合既有草稿编辑副本可通过 `ui-export plan/verify` 使用剪映自身的导出窗口完成 MP4
交付，并检查运行时身份、容器、分辨率、帧率、帧数、音视频编码与完整解码。该路径会让剪映
打开并保存草稿，证据与 headless / FFmpeg 导出分开记录。已验证 native headless exporter 只绑定 Windows 剪映 11.6.0.14552 的精确组件指纹。

Windows FFmpeg 计划渲染支持视频、音频、文字、静态 PNG/JPEG、视频/音量/文字线性关键帧、
文字旋转、位置/缩放/旋转/透明度、六种几何蒙版、蒙版羽化/圆角、叠化、片段字体和多条字幕/音频轨混合。
剪映滤镜/特效/花字及复合片段不在该渲染后端支持范围。
这些是最终 MP4 的图像合成能力，不会把 Windows 原生草稿变成多轨工程，也不代表输出与剪映原生渲染逐像素一致。

Windows `from-compiled` 可将口播编译计划转换为剪辑计划；`啵1` 默认使用项目内置的
`assets/sfx/啵1.wav`，可用 `--sound 啵1=本地音频路径` 显式覆盖。`cached-sound --name 啵1`
校验并报告该内置音频。Openverse 音效线索会在结果中保留单独的后续命令。

macOS 原有多轨草稿、编辑及原生导出流程保持不变。Windows 云端使用本仓库公开 IG 案例
验证了 FFmpeg 路径的完整解码、帧数与音量；见 [Windows FFmpeg 导出](docs/windows-ffmpeg.md)。

该独立导出后端由 [@instantgoing](https://github.com/instantgoing) 在 [PR #1](https://github.com/mcncarl/jianying-headless/pull/1) 中贡献。

## Hypit 协作案例

一个约 **50.23 秒**的 IG 滚动动画教程展示了从 Hypit 到剪映的工程交接。
转换使用原工程的独立画面、配音、图片和文字时间安排，而不是仅导入一条最终成片。

| 工程内容 | 数量 |
| --- | --- |
| 原始素材 | 39 份 |
| 视频与图片 | 8 条轨道、38 个片段 |
| 独立配音 | 1 条轨道、7 个片段 |
| 可编辑文字 | 14 条轨道、109 个片段 |
| 合计 | 23 条轨道、154 个片段 |

该案例已在剪映 11.5.0 完成构建、打开播放、保存、完全退出、冷重开和结构回读，
并通过原生导出的 **1507 / 1507 帧**检查与完整解码检查。

### 画面对照

| Hypit 原成片 | 剪映工程原生导出 |
| --- | --- |
| ![Hypit 原成片六帧](docs/media/hypit-original-frames.png) | ![剪映导出六帧](docs/media/jianying-import-frames.png) |

两组图片均取自真实案例的 1、8、17、28、37、48 秒。展示的是可编辑工程交接，
**不是视觉无损转换**：特殊字体、逐词颜色动画、部分裁切与阴影未原样保留，
第 37 秒的补充画面也存在差异。完整主观视听验收尚未完成。

详见 [Hypit 协作案例](docs/HYPIT-COLLABORATION.md) 和 [媒体说明](docs/media/README.md)。
当前转换是单向、按项目实现；不提供任意 Hypit 工程的一键无损转换或双向同步。

## 运行环境

- Apple Silicon Mac，macOS 26.0+；已验证环境为 macOS 26.5.1。Windows 原生草稿另见下文。
- macOS 剪映专业版 11.5.0，或兼容配置对应的 11.4.2；macOS 11.6.0（official build 13281）支持新建和编辑副本，但原生导出与复合片段登记仍关闭。
- Python 3.9+、FFmpeg / ffprobe、Xcode Command Line Tools。
- 已验证桥接工具链：Apple clang 21.0.0 / macOS SDK 26.5。

应用版本、build、官方库哈希、签名与开发者身份均有检查。
未知版本或不匹配组件会被拒绝，不通过放宽校验强行运行。干净机器安装验收尚未完成。
官方引擎、账号数据、原始工程素材库和效果资源不随源码分发。

构建工具选择、安装诊断、登记恢复及字体支持的进展和待验限制见
[Issue 修复进展](docs/ISSUE-REMEDIATION.md)。环境检查通过不等于任意电脑兼容。

## 快速开始

```bash
git clone https://github.com/mcncarl/jianying-headless.git
cd jianying-headless
# macOS
python3 tools/build_native_codec.py
python3 skills/juxing-jianying-edit/scripts/headless_draft.py doctor
```

Windows PowerShell（从源码运行时）：

```powershell
python tools\build_windows_codec.py
python skills\juxing-jianying-edit\scripts\headless_draft.py doctor
```

`doctor` 是**环境检查命令**：检查剪映版本、组件身份和必要工具。
检查通过表示环境符合运行条件，不代表任意草稿都已通过画面、声音或导出验收。

客户直接使用时无需检出本仓库或本地编译。维护者在匹配的构建机上运行
`tools/package_skill_windows.py` 或 `tools/package_skill_macos.py`，会自动编译对应原生辅助程序、
组装完整 Skill 后端并在生成 ZIP 前自检。客户安装 ZIP 内完整的 `juxing-jianying-edit` 目录即可；
仍需安装匹配版本的剪映、Python 和 FFmpeg/ffprobe。打包说明见
[Skill 发布包](skills/juxing-jianying-edit/README.md)。

桥接构建只编译项目源码并链接本机已安装程序库，不下载剪映、不修改官方库或账号权益。
编译结果必须匹配固定哈希，否则停止。

按 [计划格式](skills/juxing-jianying-edit/references/headless-macos.md) 准备 JSON，
或参考 [基础计划](examples/basic.plan.json) 和 [Hypit 交接格式示例](examples/hypit-handoff.plan.json)。
示例中的素材路径须替换为有权使用的本地文件。

```bash
python3 skills/juxing-jianying-edit/scripts/headless_draft.py build \
  --plan /absolute/path/to/plan.json --out "$PWD/work/new-build"
python3 skills/juxing-jianying-edit/scripts/headless_draft.py verify-build \
  --build "$PWD/work/new-build"
```

保存当前工作并完全退出剪映后，将新草稿登记到本机首页：

```bash
python3 skills/juxing-jianying-edit/scripts/headless_draft.py publish \
  --build "$PWD/work/new-build" --audit "$PWD/work/new-publish-audit"
```

`publish` 在此仅指本机首页登记，不是互联网发布。生成的草稿仍需实际打开、播放和保存检查。
需要成片时，可独立导出已验证快照：

```bash
python3 skills/juxing-jianying-edit/scripts/headless_draft.py export \
  --build "$PWD/work/new-build" --out "$PWD/work/new-export"
```

输出目录须不存在，成片为该目录下的 `render.mp4`。
导出在隔离进程中运行，默认不联网、不读取账号数据。

## Agent Skill

`skills/juxing-jianying-edit/` 是 Skill 源码目录。发布 ZIP 将所需 Python 后端、平台预编译
辅助程序、资源清单与说明整合在同一个 `juxing-jianying-edit` 目录中，不要求客户设置
`JIANYING_HEADLESS_ROOT` 或自行安装 C++ 编译器。Agent 以自然语言收到漫剧任务后负责
盘点素材、规划时间线、构建剪映草稿、导出并质检 MP4。用户安装和维护者打包步骤见
[Skill 发布包](skills/juxing-jianying-edit/README.md)。

## 当前限制

- Windows 11.6.0.14552 已提供既有草稿只读检查/独立副本编辑、原生视频/音频/文字多轨构建、已采集原生资源和复合片段保存/回读；复合登记只在该固定 profile 开放。
- Windows 新建三轨副本已在剪映 11.6.0.14552 完成打开、预览、保存、退出、冷重开及 `verify-live`；同一副本完成剪映原生 MP4 导出与 180 帧全解码校验。该本机单样例不等于所有 Windows 版本、媒体组合或机器均已验收。
- Windows 既有草稿编辑副本与一个复合片段样例已通过剪映保存/冷重开验收；覆盖范围仍限已测的单个副本和单个复合 fixture。
- Windows 11.6 原生多轨资源覆盖限于六种捕获蒙版、叠化、`摇摆`、`超清自然` 和 `综艺-裂缝花字`；其它滤镜、转场、视频/文字效果尚未采集验证。FFmpeg 的 light-shake 是画面移动近似，不是剪映原生效果对象。
- Windows headless exporter、复合持久化、私有副本编辑和 UI 导出均有 fixture 级验收，不代表所有操作组合、素材或项目形状都已覆盖。
- 图片/GIF 样本曾出现间歇少一帧；严格帧数检查会拒绝缺帧输出，根因尚未解决。
- 不支持任意剪映版本、任意效果组合、在线模板、资源下载、云端工程或账号权益获取。
- 高清黑白滤镜与橙色描边花字已退出支持范围；含这些效果的计划或旧快照会明确报错。
- 工程结构检查、原生播放、视觉一致性、主观听感与素材许可是不同的验收项目。

详细结果及已知问题见 [验证状态](docs/VERIFICATION.md)。
Windows 与 macOS 的逐项功能状态见 [平台功能矩阵](docs/PLATFORM-PARITY.md)。

## 项目结构与验证

| 目录 | 内容 |
| --- | --- |
| `engine/` | 草稿构建、独立副本编辑、资源校验与原生导出 |
| `bridge/` | 文件与管道桥接源码、保留来源声明的接口头文件 |
| `skills/` | Agent Skill 及配套参考 |
| `tools/`、`tests/` | 构建、源码包装检查与可移植测试 |
| `licenses/` | 第三方许可证 |

```bash
python3 tools/check_package.py
python3 -m unittest discover -s tests -v
```

专项原生测试的本机素材与证据不随仓库分发；源码检查不能替代实际工程验收。

## 许可与来源

原创部分采用 [个人学习和非商业使用许可](LICENSE)；商业使用需取得作者书面授权。
第三方内容继续适用原许可证，详见 [第三方声明](THIRD_PARTY_NOTICES.md)。
本项目不是 MIT / Apache-2.0 整包授权，代码许可也不包含剪映集成授权、账号权益或素材许可。
分发边界见 [分发范围](docs/DISTRIBUTION-SCOPE.md)。
