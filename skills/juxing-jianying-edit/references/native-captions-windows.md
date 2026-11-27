# Windows 剪映原生离线字幕识别

仅固定的 Windows Jianying 11.6.0.14552 profile。使用安装目录原有的
`speechsdk.dll` 与 `Resources/models/media_search/asr` 模型；启动隐藏的独立
Python worker，直接调用原生 C API。整个识别过程不启动剪映、不操作窗口、
不读账号缓存、不联网，不依赖外部转写服务或 C++ 编译器。

这是剪映自带 SDK 的本地识别链路，不是桌面「识别字幕」按钮的云端任务接口。
当前验收覆盖普通话合成语音、句级/逐词时间戳及静音素材；其它语言、方言、
多人分离、翻译和云端模型质量未验收。识别可能出现同音字和专有名词错误，
Agent 应对照原音校对，不以用户剧本替换原始识别结果来伪装正确率。

## 识别及字幕文件

从 Skill 根目录执行。识别入口默认先检查系统卸载登记与常见安装位置，选择组件/模型全部
通过固定 hash 的同版本安装；非默认安装位置也可用
`--app-root` 显式指定识别入口，或设置 `JIANYING_APP_ROOT`（覆盖后续 Windows build/publish/export
与字幕入口的安装位置；版本/组件指纹检查仍保留）。草稿目录由剪映设置另行解析。

```powershell
python scripts/headless_draft.py captions discover
python scripts/headless_draft.py captions doctor --app-root "APP_DIRECTORY"
python scripts/headless_draft.py captions recognize --media "D:/media/source.mp4" --work "D:/work/asr-01" --app-root "APP_DIRECTORY"
```

- `APP_DIRECTORY` 是包含 `JianyingPro.exe`、`speechsdk.dll` 的版本目录，
  不是草稿目录。入口校验应用、DLL 和全部模型文件的固定 SHA-256；模型缺失或
  版本不匹配时保留错误，不自动下载、换模型或切换到 UI / 外部 ASR。
- `captions discover` 只读系统登记及已知目录，不扫描整盘，不执行卸载命令；返回每个目录
  的 `ready/error` 和经完整 hash 检查的 `recommended_app_root`。可用 `--app-root` 把当前
  预选目录加入诊断。当机器上有“只复制了 exe/DLL 的目录”和“完整安装目录”两份时，
  Agent 选择完整的匹配版本，并将其设置为本次命令的 `JIANYING_APP_ROOT`，再继续
  doctor/recognize/build/publish。显式参数/环境变量仍严格优先，工具不会暗中替换它们。
  检查失败可在执行识别前修正选项；真正的识别失败仍保留现场，不自动重复提交。
- 缺少 `ptl.idx` 不等于需要用户在剪映里“先识别一次”。先检查登记的完整安装；
  如果所有已知目录都缺模型，则明确列出检查结果。保持用户全程无界面的要求，不把
  手动点击字幕识别当成安装修复步骤，不借此启动编辑器、更新应用或复制官方模型。
- FFmpeg 从素材第一条音频流提取工作目录里的 16kHz 单声道 PCM；原片仅读取，成功前后校验 hash。
  `--work` 必须是新目录。一次最多两小时音频，超长素材由 Agent 分段调用并显式映射时间；
  不将截断音频报成完整结果。`--timeout` 默认 600 秒，可按素材时长调整。
- 产物：`recognition.json`（来源 hash、句/词的整数微秒时间戳、后端身份）、
  `subtitles.srt`、`caption-track.json`（可编辑文字轨）、`sdk-result.json`（原始最终结果）。
  `audio.s16le` 与两份日志也留在工作目录，按用户的素材保管要求处理。
- 静音时成功结果包含 `no_speech: true` 和空字幕；识别失败时没有成功报告。
  native worker 设有超时与进程隔离，失败留存日志，不静默重试。

## 映射到剪辑计划

Agent 已生成 `jy14-headless-plan/v1` 后，按实际源素材裁剪、常速变速及重复使用位置
自动映射字幕，再走现有 `build` → 校验 → `publish` 流程。

```powershell
python scripts/headless_draft.py captions add-to-plan --plan "D:/work/plan.json" --recognition "D:/work/asr-01/recognition.json" --output "D:/work/plan-captioned.json" --track-index 0
python scripts/headless_draft.py build --plan "D:/work/plan-captioned.json" --out "D:/work/build-captioned"
```

- `--track-index` 是从 0 开始的源视频/配音轨索引。省略时匹配所有含同一源文件的轨；
  多轨重复导致字幕重叠时，选择明确的源轨。片段须使用绝对 `source` 路径。
- 映射保留原计划与原字幕轨，追加名为「识别字幕」的新文字轨；同名时用
  `--track-name` 指定新名称。输出文件是新路径。裁剪半句话时依据词时间戳选词，
  不是把整句错误地套到剩余片段上。倒放和曲线变速尚未接入映射。
- 字体使用现有的 Windows 字体解析逻辑，Agent 可继续在新计划文字片段里设置
  `font_path`、字号、位置与描边。既有原生草稿应先通过副本编辑流程处理，
  此命令不直接覆写现有草稿。
- 字幕识别与计划映射本身不登记草稿。后续 `publish` 继续读取剪映自定义草稿目录设置；
  不把应用安装目录或字幕工作目录当成草稿根目录。

## 自然语言指令 → 单行字幕草稿

例如用户说：

> 将这些素材导入新剪映草稿，识别字幕，字号13，水平居中，X=0、Y=-900。
> 按语义合理断句，每条字幕只显示一行，不超宽，全程无界面。

Agent 完成素材盘点及时间线、每个有对白素材的本地识别、时间映射/单行排版、
新建原生可编辑草稿、校验并登记到用户配置的草稿位置。不要求用户手写 JSON。
多素材按各自真实时间范围依次调用，使用不同 `--track-name`，不删除已有字幕轨。
仅要草稿时不额外交付长片 MP4；需要画面质检可使用无界面原生导出，保持与 UI 验收分开。

### 参数与内部命令

单行排版还需要 `python -m pip install -r requirements-fonts.txt` 中的 fontTools，
用于读取实际本地字体的字形宽度；SDK 识别本身不依赖它。字体选中后显式绑定进计划，
并由 build 复制进草稿，避免检查时与打开草稿时用到不同字体。

```powershell
# 安装位置非默认时，在后续命令所在的进程环境中设置：
$env:JIANYING_APP_ROOT = "APP_DIRECTORY"
python scripts/headless_draft.py captions recognize --media "D:/media/source.mp4" --work "D:/work/asr-01"
python scripts/headless_draft.py captions add-to-plan --plan "D:/work/plan.json" --recognition "D:/work/asr-01/recognition.json" --output "D:/work/plan-captioned.json" --track-index 0 --single-line --font-size 13 --position-x 0 --position-y -900
python scripts/headless_draft.py build --plan "D:/work/plan-captioned.json" --out "D:/work/build-captioned"
python scripts/headless_draft.py verify-build --build "D:/work/build-captioned"
python scripts/headless_draft.py publish --build "D:/work/build-captioned" --audit "D:/work/publish-audit"
```

这些命令和中间文件由 Agent 管理。若剪映当前已打开，按现有发布前置条件等待用户保存退出，
不启动窗口、不强制终止编辑器。输出与工作目录都应是本次新路径。

- `--font-size 13` 是原生字号13，不是 CSS 13px。原生文本样式和 `font_size` 同步写入。
- `--position-x/y` 是以实际画布中心为原点的像素位移，X 正向右，Y 正向上；“居中”
  在此表示水平居中，并保留指定的 Y 位置。例如 1080×1920 的 X=0/Y=-900 对应计划
  `x=0,y=-0.9375`，位于画面底部附近；不是把 -900 直接写成归一化坐标。
  540×960 或 1920×1080 时 Y=-900 已出画；工具报出冲突，不暗中挪位置或改变画布比例。
- 每行依据实际字体 advance/ink bounds、已校准的原生字号比例、描边/光栅保护余量及
  两侧安全区检查，默认每边 6%（`--margin`）。字形缺失或一个完整英文词/数值本身超宽时
  保留错误让 Agent 处理，不截字、缩小字号或替换字体。当前校准限普通静态本地文字，
  花字、复杂连字/书写系统和其它 profile 需额外原生画面验收。
- 按句/词时间戳拆条，优先标点、真实停顿、从句边界，默认每条最多4秒
  （`--max-caption-seconds`）。英文词、网址和十进制数字整体保留。拆分需要逐词时间戳，
  不按字数平分时间。裁剪、常速变速和重复使用先映射，再断句。
- 每条文字写入 `single_line:true`，原生素材设置 `force_apply_line_max_width:false`，
  禁用原生自动折行；与宽度检查同时生效。长句拆为时间线上多条字幕，不是在一条里插入换行。
- 默认同时输出 `plan-captioned.captions.json`：字体来源/hash、字号、位置、行宽/高度保护量、
  每行文本与时间。`native_visual_verified:false` 表示这是排版检查，不伪称已经逐条原生渲染。
  静音或全句被裁掉时不追加空文字轨，保留可构建的纯视频计划。

### Agent 语义复核

自动断句是停顿/标点/从句规则，不等同于完整语义判断。Agent 应读取排版报告，保留产品名、
数字和关键短语，避免句尾单字或把修饰语与中心词生硬分开。需要调整时创建 `phrases.json`：

```json
[
  ["你好", "欢迎使用简映"],
  ["今天我们测试", "自动识别字幕"],
  ["这是一个", "完全无界面的本地测试"]
]
```

外层与**映射后、尚未断句**的句子按时间顺序一一对应；重复镜头也单独列出。
例子中的“简映”保留了真实识别错误，不用断句操作偷偷改字。Agent 可先普通
`add-to-plan` 到临时新文件查看映射后句子，再基于原计划执行最终单行排版。
在上面的单行命令末尾追加 `--phrases "D:/work/phrases.json"`，输出使用新路径。
工具检查原字/标点顺序、词边界、时间与行宽；省字、改词、切开原生词或仍然超宽都会报错。
断句复核与同音字校对是两件事；原始识别文件保留，文字校对应另行记录。

测试证据见 [Windows native ASR](../../../docs/evidence/windows-native-asr.md)。
