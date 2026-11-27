---
name: juxing-jianying-edit
description: 配合 Agent 大模型，根据漫剧剧本和本地素材自动规划镜头、字幕与音轨，在匹配版本的 macOS 或 Windows 剪映上无界面生成草稿并导出；支持既有草稿独立副本编辑及 Windows 剪映原生离线字幕识别。安装完整的平台发布包即可使用，无需另行检出 Jianying Headless 核心项目。
---

# 剪映无界面剪辑

漫剧自动剪辑任务默认交付可继续编辑的原生草稿和 MP4。其它任务按用户要求选择是否导出。
无界面不等于无需安装剪映；独立发布包包含项目后端和预编译辅助程序，但不包含剪映应用。
macOS 主版本为 11.5.0，兼容 11.4.2；macOS 11.6.0 可新建和编辑副本，但复合片段登记与 native headless export 仍关闭。Windows 另有固定的 Jianying 11.6.0.14552 profile，支持原生多轨、已采集资源、复合保存/登记与 native headless export。各入口按精确版本和组件指纹选择配置，不混用导出快照。
高清黑白滤镜与橙色描边花字已移除，不再列为待验功能；旧计划或快照含这两项时明确拒绝，不静默去掉效果。

## 先确认依赖和本次范围

1. 使用完整的 `juxing-jianying-edit` 发布目录。包内包含 Python 后端源码、数据文件和
   与目标系统匹配的预编译 C++ 辅助程序；不需要单独检出核心项目或安装 C++ 编译器。
   剪映应用与 FFmpeg/ffprobe 仍需在本机安装。
2. 从 Skill 根目录运行 `python scripts/headless_draft.py doctor`。入口会校验包内模块、
   运行时清单和预编译程序哈希；不匹配时先重新安装正确的平台包。
3. 从请求确定素材、新建或修改、速度、音效/BGM及剪辑力度。漫剧自动剪辑时，
   Agent 应自行检查用户给出的剧本和素材、生成内部镜头表与剪辑计划；不要求用户
   手写 JSON。沿用本次明确参数，不沿用历史项目的速度和删减偏好；只对影响成片的
   缺失信息提问。
4. Windows 11.6.0.14552 可用剪映自带 SDK/本地模型全程无界面识别字幕，读
   [原生离线字幕](references/native-captions-windows.md)。先运行 `captions discover`，选择并在
   本次命令环境中设置 `recommended_app_root`；再使用 `captions recognize` 和
   `captions add-to-plan`。若预选目录缺模型，检查其它已登记同版本完整安装，不是让用户
   进剪映手动识别一次。没有完整匹配安装时报告各目录的缺失项，不启动 UI 或切换识别后端。
   素材导入、识别、单行断句与字号/位置由 Agent 串联执行，
   用户只需给素材和自然语言指令，不需要填写计划 JSON。对“字号13、居中、X=0/Y=-900、
   单行不换行”的请求，使用该参考里的 `--single-line` 流程；先按停顿/标点生成断句，
   再复核语义并用 `--phrases` 表达必要的断句调整。超宽应拆成多条定时字幕，保持用户字号，
   不删字、不靠缩小字号凑行。位置按实际画布中心像素换算，出画时先报告参数冲突。
   这是本地 SDK 链路，不等同于桌面按钮的云端识别质量。
   已提供逐词稿时直接使用；其它转写仍为独立可选依赖。需要付费转写必须有本次授权，
   不自动充值、切换服务商或重复提交。

## 选择入口

- Windows：读 [Windows 原生草稿](../../docs/windows-native.md)。`build/create` 默认创建原生视频/音频/文字轨，`--backend flattened` 是显式兼容路径；`edit inspect/build/verify-build/publish` 面向既有草稿副本；精确 11.6.0.14552 profile 开放已验收的复合登记，`export` 默认使用 native headless exporter；`--backend windows-ffmpeg` 和 `render-export` 显式选择 FFmpeg。`ui-export` 走剪映界面导出。`doctor` 固定检查 11.6.0.14552，逐项验收状态见 [平台矩阵](../../docs/PLATFORM-PARITY.md)。

- 新建：读 [无界面计划与命令](references/headless-macos.md)。直接创建独立草稿，
  不要求先在 UI 里准备模板；在线模板不在此发行范围。
- 漫剧自动剪辑：读 [漫剧 Agent 工作流](references/comic-drama-workflow.md)。由
  Agent 检查剧本和素材、匹配镜头并生成内部剪辑计划，再调用引擎构建、校验并默认导出；
  用户不需要手写时间线 JSON。
- Hypit 工程交接：读 [素材与字体交接](references/hypit-handoff.md)，将选定成片的素材、时间线和
  实际字体文件写入新建计划；文字片段可用 `font_path` 直接指定字体。
- 修改已有草稿：读 [独立副本编辑](references/edit-existing-macos.md)，保留原项目。
- 明确要求成片：Windows 11.6.0.14552 的已验证原生草稿/编辑副本使用默认 `export`；
  如需 FFmpeg，Windows 原生草稿用 `export --backend windows-ffmpeg`，渲染快照用 `render-export`。macOS 11.5.0 / 11.4.2 走无界面 `export`；
  macOS 11.6.0 使用 `ui-export`（剪映界面渲染 + 脚本校验）。
- 口播语义剪辑：读 [语义与音频质检](references/editing-and-qc.md) 和
  [口播计划格式](references/plan-format.md)，由 `scripts/edit_plan.py` 统一编译时间映射。
- 口播自动音效：用户要音效、又没有提供本地音频时，在口播计划里写英文关键词的
  `openverse` 事件；`from-compiled` 之后用 `scripts/openverse_sfx.py add` 挑选并写入
  独立音轨，步骤见 [无界面计划与命令](references/headless-macos.md)。

## 执行与验收

- 源片保持不动；使用已授权的本地素材。字幕默认需要，样式按本次画面调整。
  BGM 未提出则不加。不要删除难以确认的数字、产品名或核心判断。
- `build` 只写本次隔离工作目录。`publish` / `resume-publish` 是本机剪映首页登记，
  不是线上发布；执行前让用户保存工作并完全退出剪映，不强制结束进程。
- 所有输出使用本次 `work/` 下的新目录。素材副本、hash、一致性和目录锁由工具核对；
  不把 `--expect-*` 等一致性参数误当成需要用户逐项填写的审批问题。
- 特效资源只能来自本机已合法取得的匹配缓存，保持原有许可字段与字节校验。
  不下载、解锁、伪造授权，不能把缓存存在或技术渲染成功当作会员/商用许可。
- `openverse_sfx.py` 会联网，只访问 Openverse API 与 Freesound 预览地址；
  草稿 build/publish 仍不联网。音效保留各自的 CC 许可：默认 CC0、CC BY、CC BY-NC
  都可用，CC BY-NC 只在没有合适的 CC0 / CC BY 时选中。请求表明是商单、广告、带货、
  引流或开通收益的视频时加 `--commercial`，只用 CC0 / CC BY。
- 某个关键词找不到合格音效或遇到限流时，整步失败、不写新计划。改口播计划里的关键词
  后重新编译，或稍后用新的 `--work` 重跑；不换未审查的来源、不绕过限流，也不为了
  成功去掉用户要的音效。
- 用了 Openverse 音效时，交付说明须转述本次 `credits.md`：是否含 CC BY-NC（只能
  用于非商业视频）、哪些音效需要署名，并附可直接粘贴的署名文字。挑选只依据标题、
  标签、时长和许可，没有试听；原生验收时一并听音效。
- 复合片段：Windows 11.6.0.14552 有一个保存/冷重开验收 profile，可在该 profile 上构建并登记；
  这不覆盖所有嵌套操作和工程形状。macOS 复合片段仍限离线构建与检查，首页登记保持关闭。
- 用户要求全程无界面时，识别/build/publish/export 均走原生无界面入口，子进程隐藏启动；
  不启动编辑器或切到 `ui-export`。字幕检查可用 native headless export 抽帧与排版报告，
  与“编辑器保存、冷重开”验收区分记录。其它允许 UI 的任务可在剪映里检查并冷重开回读。
- 导出后检查实际画面和声音。`encoded-and-decoded` 不代表全部内容正确；
  漫剧成片任务默认生成 MP4。失败保留现场，不自动重试、去掉效果或替换成旧快照。
- 保留原始素材和现有草稿；清理仅按本次明确授权执行，不自动永久删除文件。

## 安装范围与许可

发布包将 Skill 和对应平台后端作为一个目录安装；剪映应用本身需由用户安装。
代码许可、剪映协议、素材许可和账号权益分别适用。相关声明见
[运行依赖与来源](references/dependencies-and-notices.md)。
