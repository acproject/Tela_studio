# Tela Studio v0.5.9

[![多语言支持 / Language Support: English · 简体中文 · 繁體中文](https://img.shields.io/badge/Language-EN%20%7C%20%E7%AE%80%E4%BD%93%20%7C%20%E7%B9%81%E9%AB%94-blue)](#多语言支持--language-support)
[![Release: v0.5.9](https://img.shields.io/badge/Release-v0.5.9-2563EB)](https://github.com/panxxpan/Tela-H3-Studio/releases)
[![最佳兼容引擎: tela v0.5.26 / main](https://img.shields.io/badge/Best%20Engine-tela%20v0.5.26%20%2F%20main-10B981)](https://github.com/sfumato-ai/tela/releases)

[English](./README.md) | **简体中文** | [完整更新日志](./CHANGELOG.zh-CN.md)

Tela Studio 是 [sfumato-ai/tela](https://github.com/sfumato-ai/tela) 的第三方图形界面。`tela` 是在本机用 MiniMax-H3（Ref2VA / FL2VA / H3-Image / FastH3 Omni / AnyFlow 2.0）与 Viggle Remake 系列模型生成视频、人物替换、视频编辑与超清图像的纯 C++/CUDA 引擎，Tela Studio 将它封装为简洁的本地工作台，提供**新手模式**与**专业模式**双工作区、**浅色/暗色主题切换**、**简体 / 繁體 / English 三语切换**以及**多显卡设备选择（`--device`）**。

![Tela Studio v0.4.3 主界面](./docs/screenshots/tela-studio-main.png)

> 本仓库仅包含界面层代码：`studio/` 文件夹、`启动Tela创作中台.bat`、`启动Tela创作中台.sh`、三语词典与构建工具。`tela` 主程序、CUDA 运行库和模型权重都不在里面，请按下方步骤准备。本项目为非官方独立作品，与 Sfumato AI 无隶属关系。

---

## 多语言支持 / Language Support

Tela Studio 的**新手模式**和**专业模式**均支持简体中文、繁體中文与英文，覆盖**视频换人、视频生成和超清生图**。

- 在顶部点击 **简体**、**繁體** 或 **EN** 即可即时切换，无需重启，默认随浏览器/简体中文。
- 语言偏好保存在当前浏览器（`tela.ui.language`）中，下次打开同一工作台地址时自动恢复。
- 语言切换仅影响界面显示，模型标识、用户提示词、CLI 参数和推理载荷保持完全一致。
- 了解本地化架构、上游更新后的翻译审计流程及添加新语言的方法，请参阅[本地化文档](./docs/I18N.md)。

## 最新更新（v0.5.9）

- **内置无限画布升级至 `v1.0.12`（感谢 [@Alice414](https://github.com/Alice414)）**：
  - 拉取经 SHA-256 与安全/冲突双校验的 **`v1.0.12`**（自由画布 / 配置中心双模式、JSON 配置导入、缺失模型与 LoRA 红字检测直达模型管家、防呆精简参数、局部重绘多图选择与蒙版本地另存回填、多选对齐建组，以及缩放 / `Ctrl+Z` / 双采二段映射与批量建图提速修复），完整保留 `resumeRunningNodes()`（Issue #87）与 `flex-shrink` 加固（Issue #88）。
- **全栈稳定性深度审计修复（16 项核心问题 + 7 轮验收闭环）**：
  - **启动与设置事务一致性**：修复配置自定义 `tela_bin_dir` 后冷启动报错的 P0 阻断；统一设置中心与 ComfyUI/新手初始化/整包下载的配置文件、进程环境及 Windows 注册表原子保存与失败回滚。
  - **二阶段成片与音轨保护**：修复 RelayVSR 分段短音轨截断、精准切帧与独立超分分段识别；升级二阶段落盘校验为解码帧/PTS 覆盖校验（拦截半截截断与首关键帧丢失）及分段视频时长交集对齐的多音轨逐轨比对；异常、未校验与取消场景均防重名保留阶段 1 原片（`*_stage1_saved.mp4`）并在历史面板提供直达入口。
  - **队列、关机与回填保真**：加固串行队列线程交接与历史写盘容错、区分关闭未来自动关机与撤销当前系统计划、落盘递增批次真实种子、预检请求冻结防串台、补齐专业/新手全参数回填（扩画/双采/故事板全局素材/超分模型与分段），并修复含 `#` 路径链接与导出、生图遮罩弹窗、超分旧缩略图残留、历史筛选乱序与 1280×720 硬件浮层避让。

### v0.5.8 更新要点

- **原生视频扩画（ReFrame）与局部擦除/替换救场**：
  - 新增 Clean-Room「视频扩画」工作区（16:9 / 9:16 / 1:1 / 21:9 等画幅外扩、自由偏移、局部涂抹擦除/替换救场、自动 32px 对齐，支持 ModelScope / HuggingFace 按需拉取 `H3-ReFrame` LoRA）。
- **同分辨率双阶段无缝接力（Dual-Pass Handoff）与预设工坊增强**：
  - 一采按 `--stop-after-step` 提前交棒，二采通过 `--canvas` + `--resume-step` 同分辨率原生接力精修，预设工坊同步补齐 ReFrame 挂载与导出/导入增强。
- **多参考图 AI 扩写全链路修复 & 新增豆包 / 增强 WorkBuddy 本地 AI Agent**：
  - 修复 AI 扩写只读参考图 1 的问题，完整打通本地 AI Agent、OpenAI 兼容 API 与无限画布；新增 **豆包（`doubao` CLI）** 并扩展 **WorkBuddy / CodeBuddy**（`workbuddy` / `codebuddy` / `cbc`）及 `~/.codebuddy` / `~/Doubao` 桌面端检测与安装命令提示。
- **适配 `sfumato-ai/tela v0.5.26` & 手动指定内核目录（`tela_bin_dir`）**：
  - `BEST_TELA_VERSION` 同步至 `0.5.26`；设置页新增手动指定本地 `tela` 内核目录（支持浏览与一键恢复内置 `bin/`，热重载不破坏内置 FFmpeg 探测）。
- **原生「另存为」与「定位文件」全端统一**：
  - 舞台、新手灯箱与任务历史统一接入系统原生「另存为」（`/api/media/save-as`）与「定位文件」（`/api/media/reveal`），局域网 / 无头环境自动回落浏览器附件下载，并修复 `#` / 空格文件名 URL 编码截断。
- **社区 Issue 集中修复与架构瘦身**：
  - 修复故事板单镜渲染丢失 `sh.ref` / `shotsRefs` 并显示 `ref ×N`（[Issue #99](https://github.com/panxxpan/Tela-H3-Studio/issues/99)，感谢 [@LQRIDGE](https://github.com/LQRIDGE)）；`tela >= 0.5.26` 默认直通 RelayVSR 原生 `O(1)` 流式超分并新增分段/重叠帧控制（[Issue #97](https://github.com/panxxpan/Tela-H3-Studio/issues/97)，感谢 [@Ehustein](https://github.com/Ehustein)）；生图重绘新增可视化遮罩画笔编辑器（[Issue #60](https://github.com/panxxpan/Tela-H3-Studio/issues/60)，感谢 [@aije](https://github.com/aije)）；修正 4-bit 文本编码提示并新增主机物理内存 / Windows TDR 风险预警（[Issue #96](https://github.com/panxxpan/Tela-H3-Studio/issues/96)，感谢 [@gensou747](https://github.com/gensou747)）；顶栏新增 GTX 10 / Pascal `sm_61` 不兼容显眼横幅（[Issue #98](https://github.com/panxxpan/Tela-H3-Studio/issues/98)，感谢 [@Douglas198196](https://github.com/Douglas198196)）；拆分为 18 个严格 `<1800` 行前端模块、修复 `main.js` 导入 `preset-workshop-io.js` 恢复配置中心导入/导出/使用、支持四段式热修版本号自更新，并补全 `LICENSE.LGPL-2.1` 与 `THIRD_PARTY_NOTICES.txt`。

### v0.5.7 更新要点

- **全新「⚡ 配置中心（实验模式）」与引导式新手工作台重构**：
  - 新增全屏实验性**配置中心**：紫/蓝双栏分区区分「我的配置」与紧凑 3×3「官方预设」，支持 5 步插槽装配、实时本机算力体检、**单卡/批量导出配置（`.tela-preset.json` / `.tela-presets-bundle.json`）** 与 Tela / ComfyUI 工作流万能导入；新增 **Spark 稀疏注意力 / 注意力精度（Attn）/ 块序复用 / VAE 解码精度** 底层防油腻微调并透传至新手与专业模式。
  - 重做**新手模式**为左侧管线分步引导工作台，自动记忆上次方案/分辨率/插件/画幅选择、展示清晰度与预计成片分辨率链路、`尾帧 → 续拍` 走真 `FL2VA` 首帧续拍并显示已挂素材条、支持结果大灯箱预览与无损复用参数。
- **本地 AI Agent 免填 API 联通 & 本地大模型显存释放（[Issue #92](https://github.com/panxxpan/Tela-H3-Studio/issues/92)，感谢 [@244972866](https://github.com/244972866)）**：
  - 设置页升级 `860px` 宽弹窗，支持自动识别并直连本机 **Antigravity (`agy`) / ZCode / WorkBuddy / DeepSeek Harness / Gemini / Qwen / Codex / Claude / Ollama / LM Studio**，同时在手动 API 模式内置豆包、DeepSeek、智谱、通义千问等 8 家一键预设。
  - 新增「**AI 写词/看图后自动卸载本地大模型释放显存**」开关与提示词区 / 设置页一键 **「🧹 释显存」** 按钮（`POST /api/llm/unload-local`，自动兼容 LM Studio 与 Ollama 显存卸载）。
- **串接超分失败自动保留阶段 1 成片 & RelayVSR 长视频自动分段超分（[Issue #94](https://github.com/panxxpan/Tela-H3-Studio/issues/94)、[Issue #95](https://github.com/panxxpan/Tela-H3-Studio/issues/95)，感谢 [@jakeuj](https://github.com/jakeuj) 与 [@Ehustein](https://github.com/Ehustein)）**：
  - 修复两阶段渲染（一采/二采 + 像素超分）在阶段 2 超分失败时无条件删除阶段 1 中间视频的严重痛点：现自动保留为 `*_stage1_saved.mp4` 并在日志与报错中提示路径，无需重跑前段。
  - 独立「高清超分」与串接阶段 2 使用 **RelayVSR** 处理长视频（`>45s`）时自动按 `30s` 切片逐段超分，再无损拼接并完整保留原视频音轨，避免长视频内存/显存溢出。
- **内置无限画布升级至 `v1.0.11` & 启动多源镜像补丁恢复（[PR #90](https://github.com/panxxpan/Tela-H3-Studio/pull/90)，感谢 [@Alice414](https://github.com/Alice414)）**：
  - 同步拉取 `Alice414/tela-infinite-canvas` 最新 **`v1.0.11`**（左键框选批量拖拽、双击改标题、层级穿模修复、剪映式滑动预览取帧、遮罩编辑器黑屏修复等），并完整保留 Studio `v0.5.6` 的运行中节点自动恢复（Issue #87）与滚动 `flex-shrink` 加固（Issue #88）。
  - 合入 PR #90 启动后台画布补丁检查与 `raw GitHub → jsDelivr → statically` 多源镜像回退，并加固清单镜像 URL 的官方域名白名单校验。
- **参考图修饰后缀复用修复 & 舞台多 LoRA 展示补全（[PR #91](https://github.com/panxxpan/Tela-H3-Studio/pull/91)，感谢 [@pokedo0](https://github.com/pokedo0)）**：
  - 修复参考素材带 `:match` / `:max` / `:prompt` 后缀复用时缩略图裂图、二次叠拼及后端本地校验失败的问题，并补齐舞台「生成参数」面板的副 LoRA 与额外 LoRA 展示。

### v0.5.6 更新要点

- **LoRA 搜索下拉列表多条目压扁修复 & 全代码库滚动容器布局审计（[Issue #88](https://github.com/panxxpan/Tela-H3-Studio/issues/88)，感谢 [@244972866](https://github.com/244972866)）**：
  - 彻底修复本地安装 11+ 个 LoRA 时下拉列表被纵向压缩截断（形似乱码）的 Flexbox 收缩问题（`flex-shrink: 0` + `min-height: 32px`）；新增贴底自动向上弹出（`.ss-align-top`）、可视区最大宽高限幅、列表内部滚动不带动外层页面跳动、`37px` 等高对齐与多语言切换实时同步，并补齐未定义的 `--blue-bg` / `--mono` 样式变量。
  - 全库排查并加固其余 10 处同类纵向可滚动 Flex 容器（提示词复用、右侧舞台区、全部弹窗、任务队列与历史抽屉、无限画布节点与参考素材列表），以及 RefMod 长文件名省略与 `@` 空态换行。
- **故事板模式全局音色参考（`<Audio 1..N>`）（[Issue #85](https://github.com/panxxpan/Tela-H3-Studio/issues/85)，感谢 [@jerryYuX](https://github.com/jerryYuX)）**：
  - 在新手与专业模式的故事板「全局参考图 / 音色」区域新增「+ 添加全局音色」按钮与拖拽上传支持，自动渲染 `<Audio 1..N>` 紫标卡片并在逐镜提示词 `@` 补全中注入 `<Audio N>`，挂载全局音色时自动选用 `Ref2VA` 底座保持跨镜音色一致。
- **关闭前端后单实例自动重连 & 无限画布运行中节点状态恢复（[Issue #87](https://github.com/panxxpan/Tela-H3-Studio/issues/87)，感谢 [@lshilin447-art](https://github.com/lshilin447-art)）**：
  - 修复误关闭窗口后再次双击 `启动Tela创作中台.bat` / `run_tela.py` 会静默在 `17861` 另起空服务导致看不到原任务的问题：启动器现自动探测 `17860..17889` 上已运行的 Tela Studio 实例并直接重新打开原端口工作台恢复实时进度与日志。
  - 无限画布再次打开时自动对持久化状态仍为 `生成中 / 排队中` 的工作节点执行队列/历史核对并恢复实时轮询（`resumeRunningNodes()`）。
- **同步适配 `sfumato-ai/tela v0.5.25` 引擎（`BEST_TELA_VERSION = "0.5.25"`）**：
  - 最佳兼容引擎版本升级至 `tela v0.5.25`（双 CUDA `cu134`/`cu128` 构建、Spark + Spectral 分块音频修复、运行时热路径护栏及 HuggingFace Hub 只读缓存兜底）。

### v0.5.4 更新要点

- **全量适配 `sfumato-ai/tela v0.5.23–0.5.24` 引擎（`BEST_TELA_VERSION = "0.5.24"`）**：
  - 新增 Spectral 频谱轨迹缓存（`--spectral off|on|speed`）、LiteCa 步缓存（`--step-cache liteca`）、通过 `tela doctor --json` 动态解锁 Windows 内置 `codec_gazer`、原生 **TaoMate-RefVSR** 2K 潜空间放大（含配套 RefVSR Adapter LoRA 与 1~2 步放大控制）以及可选 NVENC 硬件视频编码（`--video-codec` / `--video-preset`）。
- **Linux 支持（公测版）（[PR #9](https://github.com/panxxpan/Tela-H3-Studio/pull/9)，感谢 [@helloHub1212](https://github.com/helloHub1212)）**：
  - 新增 `启动Tela创作中台.sh` 与 `studio/bootstrap.sh`，支持 Linux 多目录布局自动发现 `tela`（`bin/tela`、`tela-linux-x86_64-*`、`PATH` 及 `TELA_ROOT` / `TELA_EXE` 环境变量覆盖）并自动配置 `LD_LIBRARY_PATH`、读取 `/proc/meminfo` 内存信息、适配 `zenity`/`kdialog`/`yad` 文件选择弹窗与 `xdg-open` 打开目录，并与 Windows 共用同一份统一发布压缩包。
- **实验性无限画布（Beta）（[PR #69](https://github.com/panxxpan/Tela-H3-Studio/pull/69)，感谢 [@Alice414](https://github.com/Alice414)）**：
  - 顶栏右侧新增懒加载独立入口 `∞ 无限画布 [实验]`，带 Beta 测试提示横幅与仅限合法媒体文件的安全导出路由；详见[无限画布指南](./docs/infinite-canvas.md)。
- **主舞台与作品画廊细节优化（[PR #73](https://github.com/panxxpan/Tela-H3-Studio/pull/73)，感谢 [@pokedo0](https://github.com/pokedo0)）**：
  - 舞台顶部提示词支持可持久化折叠/展开，生成参数区重构为双层紧凑网格并支持 `<wbr>` 自动换行，画廊卡片升级为 `19x19` 圆形 SVG 收藏星标与数量角标。
- **社区反馈修复与增强**：
  - 多参合拍支持 FL2VA 底座并开放可选首尾帧锚点（[Issue #66](https://github.com/panxxpan/Tela-H3-Studio/issues/66)，感谢 [@Weller2018](https://github.com/Weller2018)）、视频换人背景参考图抗 `<Subject 2>` 隔离（[Issue #70](https://github.com/panxxpan/Tela-H3-Studio/issues/70)，感谢 [@yangbiaoliu](https://github.com/yangbiaoliu)）、新增「不限制显存」预算档位（[Issue #71](https://github.com/panxxpan/Tela-H3-Studio/issues/71)，感谢 [@EclosionY](https://github.com/EclosionY)）、换人 AI 看片写词偶数 `352x198` + `force_divisible_by=2` 与 stderr 日志透显（[Issue #72](https://github.com/panxxpan/Tela-H3-Studio/issues/72)，感谢 [@kevinegf](https://github.com/kevinegf)）以及 `-filter_complex_script` 规避 Windows Error 206 命令行长度溢出（[Issue #74](https://github.com/panxxpan/Tela-H3-Studio/issues/74)，感谢 [@mytoop](https://github.com/mytoop)）。

### v0.5.3 更新要点

- **提示词 `@` 自动补全全面修复与灯箱层级加固**：
  - 修复聚焦态选中 `<Picture N>` 无法写入的 Bug，提升 `.ref-pop`（`z-index: 115`）与灯箱（`z-index: 125`）层级，补齐「放大编写」弹窗与故事板逐镜卡片 `@` 补全，并支持中文全角 `＠` 触发及 `inpaint` / `extend` / `dub` / 换人场景说明。
- **长 LoRA 名称 Flex 溢出修复与全站布局加固**：
  - 修复附加/主 LoRA 选中超长文件名时挤压强度框与删除按钮出界的问题，并全局加固 `.ss-wrap` 与 `.g2/.g3/.g4` 栅格防溢出。
- **生图全档位 `1MP–16MP` 分辨率阶梯 + 「原图比例 / 原图像素」跟随参考图（[PR #56](https://github.com/panxxpan/Tela-H3-Studio/pull/56)，感谢 [@fivemz](https://github.com/fivemz)）**：
  - 新增 `1mp` / `2mp` / `4mp` / `6mp` / `8mp` / `12mp` / `16mp`（42 档 32px 对齐）及 `source` 跟随参考图原比例/原像素精确回缩输出。
- **混合底座与 `ref2v_turbo` 加速 LoRA 识别 & 内置 Turbo 模型 6 步直跑（[PR #63](https://github.com/panxxpan/Tela-H3-Studio/pull/63) / [Issue #61](https://github.com/panxxpan/Tela-H3-Studio/issues/61)、[Issue #64](https://github.com/panxxpan/Tela-H3-Studio/issues/64)，感谢 [@jqiris](https://github.com/jqiris)、[@kumo-31](https://github.com/kumo-31)）**：
  - 修复 `hybrid (fl2va+ref2va)` 底座 `lora=auto` 退回 25 步及 `ref2v_turbo_8step/4step` 识别，并放行自带 Turbo/6step/4step/distill 蒸馏底座无 LoRA 低步数直跑。
- **超分原素材/成片对比与灯箱缩放、台词格式提示高亮、图生词语言对齐、步数耗时透显及模型管家高亮定位（[PR #54](https://github.com/panxxpan/Tela-H3-Studio/pull/54)、[#55](https://github.com/panxxpan/Tela-H3-Studio/pull/55)、[#57](https://github.com/panxxpan/Tela-H3-Studio/pull/57)、[#58](https://github.com/panxxpan/Tela-H3-Studio/pull/58)、[#59](https://github.com/panxxpan/Tela-H3-Studio/pull/59)，感谢 [@fivemz](https://github.com/fivemz)）**：
  - 超分舞台支持原素材与超分成片并排/卷帘/透视对比及灯箱滚轮缩放拖拽，视频提示词支持 `+ 台词` 与 `(S1) says: <d>` 高亮及语法提示，H3-Image AI 写词自动对齐界面语言，渲染信息栏透显步数与耗时，点击缺失依赖芯片一键高亮定位模型管家条目。

### v0.5.2 更新要点

- **全量适配 `sfumato-ai/tela v0.5.22` 引擎（`BEST_TELA_VERSION = "0.5.22"`）**：
  - 新增原生 FP16 视频 VAE 解码（`--quant vae-video-dec=fp16`）及独立 FP16 VAE 模型条目与就绪校验。
  - 新增 `TAEH3` 9.9 MB INT8 神经网络实时预览解码器目录（`vae_approx/`）与统一 `--preview` 模式（`auto` / `taeh3_12` / `taeh3_24` / `linear` / `off`），选择 `auto` 时优先检测本地 `TAEH3` 权重以防国内联网卡顿。
  - 新增 `--quant text=int4` 预编译 W4A8 护栏与 `--quant text=w4a16` CPU 重打包选项，并适配 `tela quantize` v2 混合精度参数（`--av-lambda`、`--keep-int8-blocks`）。
- **RSA-2048 + SHA-256 双层官方正版完整性与防倒卖保护**：
  - 引入 `studio/core/integrity_guard.py` 与 `Source-Available Community License v1.1` 严格禁止商业倒卖条款，新增启动原作者及防骗仅退款声明弹窗（顶栏「免费正版 · panxxpan」徽章）、逐任务校验拦截门禁以及断网/篡改不可关闭锁定告警弹窗。

### v0.5.1 更新要点

- **启动可靠性与浏览器兼容性加固**：
  - 覆盖 Windows 注册表 `.js` `text/plain` 异常 MIME 映射，补充 `studio/app.py` 直接启动 `sys.path` 保护、旧版 Chromium `Object.hasOwn`/`at`/`replaceAll` Polyfill、静态资源 `?v=0.5.1` 防缓存、弹性弹窗打开容错及 8 秒启动诊断看门狗。
- **轻量缩略图缓存与舞台解码显存释放（[PR #50](https://github.com/panxxpan/Tela-H3-Studio/pull/50)，感谢 [@pokedo0](https://github.com/pokedo0)）**：
  - 新增 `/api/thumb` JPEG 缩略图缓存（画廊 `<img loading="lazy">` 零视频解码占用），并支持保护画中画的舞台 `<video>` 解码显存释放与 DOM 复用。
- **自动关机、统一通知、0.1 MP 试片、画廊收藏与舞台参数面板（[PR #52](https://github.com/panxxpan/Tela-H3-Studio/pull/52)、[PR #51](https://github.com/panxxpan/Tela-H3-Studio/pull/51)，感谢 [@pokedo0](https://github.com/pokedo0)、[@chenyufei434-glitch](https://github.com/chenyufei434-glitch)）**：
  - 新增队列完成后自动关机及顶部实时倒计时取消横幅、Windows 原生 WinRT Toast 通知 + 三音符提示音（`video_done.wav` + `<audio silent="true"/>` 防重叠）、`0.1 MP` 极速试片预设、画廊星标收藏（「★ 仅看收藏」）及可折叠舞台「生成参数」面板。
- **Kohya LoRA 识别、扁平附加目录与可搜索 LoRA 下拉（[PR #47](https://github.com/panxxpan/Tela-H3-Studio/pull/47)、[PR #48](https://github.com/panxxpan/Tela-H3-Studio/pull/48)、[PR #49](https://github.com/panxxpan/Tela-H3-Studio/pull/49)，感谢 [@MarsSovereign](https://github.com/MarsSovereign)）**：
  - 支持 Kohya 格式 H3 LoRA 识别、ComfyUI 分组 `w4/w6`（`weight_s_rel`）TE 提示、附加目录扁平 `.safetensors` 发现、可搜索 LoRA 下拉菜单以及小数输入修复。
- **视频换人 `<Picture 2..7>` 拖拽多图与写词输入管理（[Issue #53](https://github.com/panxxpan/Tela-H3-Studio/issues/53)，感谢 [@Jimmy9511](https://github.com/Jimmy9511)）**：
  - 新增视频换人 `<Picture 2..7>` 拖拽多图上传、逐图用途标签与 AI 写词输入项管理面板。

### v0.5.0 更新要点

- **全量适配 `sfumato-ai/tela v0.5.21` 内核（`BEST_TELA_VERSION = "0.5.21"`）**：
  - 视频工作区新增无损 `-c:v copy` 视频配音（`--dub`）与多帧音画无缝续写（`--extend [:frames][:at=idx][:no-audio][:soft]`）子模式；
  - 支持基础 H3 组合引导（`--guidance` 与 `--slg`）、精炼器主机内存驻留（`--refiner-residency host`，LoRA 推理约省 1.5 GiB 显存）及可复现成片元数据策略（`--metadata embed|sidecar|none`）；
  - 通过加载期 rank-8 AdaLN 投影直接兼容未剪枝 Comfy-Org 原版 H3 权重（`minimax_h3_{fl2va,ref2va}_{bf16,int8_convrot}`），接入 `tela doctor --json` CUDA kernel-image 自检（`kernel_image_ok`），并为 `--dub`/`--extend`/`--from` 补齐 Windows 非 ASCII 安全路径中转。
- **全栈清晰分层架构重构（v0.5.0 Full-Stack Clean Architecture Refactoring）**：
  - **后端严格单向分层拆解**：将原 16,668 行单文件后端拆解为严格单向依赖的分层架构（`studio/core`、`studio/catalog`、`studio/schemas`、`studio/runtime`、`studio/compilers`、`studio/services`、`studio/routes`），保留 199 行向后兼容的 `studio/app.py` 门面层，并引入可组合 Pydantic Mixin、`DEPRECATED_FIELD_ALIASES` 旧字段迁移器与 `TASK_REGISTRY` 任务注册表。
  - **前端零构建原生 ES Modules 模块化**：将原 14,065 行单文件 HTML 拆解为 3,450 行 HTML 外壳 + 3 个模块化 CSS 样式表 + 11 个零构建原生 ES 模块（`core`、`components`、`workspaces`、`modals`），引入 `StudioStore` 事务批处理、3 重防抖闭环 `BindingEngine`、按键分域 `AbortController` 预览取消、`<script type="importmap">` 映射以及 `/static/` `Cache-Control: no-cache` 响应头。
  - **自更新器原子级孤儿清理**：增强自更新器的原子级白名单清理能力，在版本升级与回滚流程中安全清理遗留孤儿文件与空目录。

### v0.4.15 更新要点

- **4 路模型下载源智能路由与并发分片加速（[PR #42](https://github.com/panxxpan/Tela-H3-Studio/pull/42)，感谢 [@pokedo0](https://github.com/pokedo0)）**：
  - 新增下载源选择（自动智能 / HF-Mirror / HuggingFace 官方 / ModelScope 魔搭），模型管家与全局设置实时联动持久化，内置 HTTP Range 8 并发断点续传下载器（`studio/fast_hf_downloader.py`）与同源单线程平滑回退，并补充 Singularity 官方 HuggingFace 源。
- **作品画廊翻页、舞台一键「清除预览」与品牌图标（[Issue #40](https://github.com/panxxpan/Tela-H3-Studio/issues/40)、[#38](https://github.com/panxxpan/Tela-H3-Studio/issues/38)，感谢 [@YN-WeiWei](https://github.com/YN-WeiWei)、[@34262315716](https://github.com/34262315716)）**：
  - 移除 `/api/gallery` 的 24 条硬截断上限并支持分页查询，前端画廊每页 12 项自由翻页；四大舞台新增「清除预览」（仅重置预览区，不删磁盘原片）；补充 SVG 网站图标及 `/favicon.ico`。
- **扩展扫描 `models/unet` 与 `checkpoints`、补齐 Pillow 依赖与可见显存策略（[Issue #37](https://github.com/panxxpan/Tela-H3-Studio/issues/37)、[#35](https://github.com/panxxpan/Tela-H3-Studio/issues/35)、[#39](https://github.com/panxxpan/Tela-H3-Studio/issues/39)，感谢 [@34262315716](https://github.com/34262315716)、[@MarsSovereign](https://github.com/MarsSovereign)）**：
  - 自动扫描 `models/unet/` 与 `models/checkpoints/` 兼容 H3 底模（去重解析），并对非 `diffusion_models` 目录模型自动传绝对路径；补齐 `requirements.txt` 与 `studio/bootstrap.ps1` 的 `pillow>=10.0.0` 依赖以支撑图像色调迁移。
  - 在新手/专业显存状态条内直接显示生效的 `--vram-budget`、`--qkv-chunk`、`--preload-codecs`、`--gpu-limit` 与自动按阶段流式卸载策略，不再隐藏于折叠日志。
- **故事板支持原始参考图、潜空间二采 Refine 提示与内置流派保留画布（[Issue #44](https://github.com/panxxpan/Tela-H3-Studio/issues/44)、[#41](https://github.com/panxxpan/Tela-H3-Studio/issues/41)、[#43](https://github.com/panxxpan/Tela-H3-Studio/issues/43)，感谢 [@MarsSovereign](https://github.com/MarsSovereign)、[@wanshengvip-svg](https://github.com/wanshengvip-svg)、[@pokedo0](https://github.com/pokedo0)）**：
  - 故事板支持上传全局及单镜原始参考图（`--ref` / `sh.ref`），支持在 `v0.5.13+` 上与首尾帧及承接上一镜混用；解除 `v0.5.20+` 故事板与 `--latent-upscaler` 限制，增加 `split` 与滑窗 L3 互斥提示及 `refine` 二段实时步数估算。
  - 点击专业模式内置流派卡默认保留用户已选画幅/像素/时长，自定义保存配方仍完整恢复画布。
- **设置弹窗关闭自动保存、工作区参数持久化与提示词放大弹窗**：
  - 修改「全局设置」后点 `×` / 遮罩 / `Esc` 自动保存并生效（提供显式「放弃更改」按钮）；自动记忆画幅/时长/二采/超分/流派等常用参数并在下次打开恢复（支持一键「恢复默认参数」，绝不误存临时素材路径）。
  - 所有正向/负向与故事板逐镜提示词框新增 `⤢ 放大` 独立编辑弹窗，支持实时字数/`||` 段数统计、`Ctrl+Enter` 确认与 `@` 引用联想。

### v0.4.14 更新要点

- **彻底修复「参考视频 5 秒，生成变 4 秒」截短问题**：
  - 将换人新手/专业模式及后端/MCP 默认「试片起始秒」由 `4.0` 改为 **`0`**（上传 ≤ 5.5s 参考视频自动归零，更长视频自动前移防剩余不足 5s）；`preview_5s` 改用精确 `-frames:v 124 -t 5.18`（5.17s），避免 `-t 5.1`（122–123 帧）被 `17k + 5` 网格向下取整到 `107 帧 (4.46s)`。
  - 在换人与视频局部重绘（Inpaint）执行期自动检测非 `17k + 5` 帧数（如精确 `5.00s / 120 帧`），先临时克隆尾帧补齐至 `124 帧` 供 `tela` 完整渲染，成片后原子裁回精确原帧数 `120 帧 (5.00s)` 并按真实成片回填 `.meta.json` 时长（同时兼容非 24fps Inpaint 底板及柔化滤镜）。
- **全链路操作系统真随机种子（OS CSPRNG）**：
  - 移除视频换人默认写死的固定种子 `1489`（新手/专业模式、后端及 MCP 默认统一为 `-1` 真随机）。
  - 使用 Python `secrets`（操作系统 CSPRNG）在入队与全部四个 Worker（视频 / 生图 / 换人 / 独立 SeedVR2 超分）及故事板 `--shots` 逐镜中落成明确正整数随机种子，日志、`SeedVR2 :seed=`、`.meta.json` 与舞台信息栏均可直接核验实际种子，同时在 `params.seed` 中保留原始 `-1` 确保「复用参数」不锁死单一种子。

### v0.4.13 更新要点

- **全量跟进上游 `sfumato-ai/tela v0.5.20` 内核升级**：
  - 将 `BEST_TELA_VERSION` 同步至 **`0.5.20`**，接入 Turing（`sm_75`）显卡兼容与 `attn=fp8` 仅限 Ada+（`sm_89+`）L0/L3 校验，保留 `tela doctor --json` 增量字段探测，并为 `v0.5.20` 新增 CLI 文件参数补齐 Windows 中文/非 ASCII 路径安全中转。
  - 原生适配 **RelayVSR ×4**（专用 ×4 Flash VAE）、**Fun ControlNet-Union v2**（`--controlnet` + `--control`，默认关闭折叠收纳于专业模式）、**特征方向向量 Steering Vectors**（`--dial` + `:hold`）、`--ref` 的 `:match` / `:max` / `:prompt` 修饰符、`--spark-reblock-reuse`，以及解除 `v0.5.20+` 下故事板 `--shots --upscaler` 串联限制。
- **独立潜空间二采层（SelfLift：`H3 3D-Conv v1` / `H3 LMS v0.1`）与严格先二采后超分管线**：
  - 将 **`H3 3D-Conv v1`** 与 **`H3 LMS v0.1`** 拆分为两款独立识别/下载的模型条目（二选一不可串联），支持 Safetensors 3D-Conv 张量校验并在模型选择框下方实时显示已绑定的本地权重文件名、体积与精度（明确提示 `.safetensors` 支持与 `.pth` 不支持）。
  - 将**潜空间二采（SelfLift / `--latent-upscaler`）**独立成专业模式默认关闭步骤（视频 **`05 → 06`**、换人 **`04 → 05`**，严格置于生成后像素超分之前），并在**新手模式**（视频 / 换人）同步开放默认关闭的下拉入口；支持按流派/步数自动拆分 `S1+S2`，提供三项直观模式名：`split（换模型二采）`、`refine（同模型二采）`、`upscale_only（纯放大）`。
  - 同时开启潜空间二采与像素后处理超分时，后台自动拆分为**两段顺序接力执行**（`阶段 1/2：一采 + 潜空间二采` → 退出释放显存 → `阶段 2/2：RelayVSR / SeedVR2 像素超分` → 自动清理临时文件），前端同步展示三段式分辨率预览（`原画布 → 二采 → 超分成片`）与超 4K 非阻断提醒。

### v0.4.12 更新要点

- **社区 PR 吸纳与审计加固（[PR #31](https://github.com/panxxpan/Tela-H3-Studio/pull/31)、[#32](https://github.com/panxxpan/Tela-H3-Studio/pull/32)、[#33](https://github.com/panxxpan/Tela-H3-Studio/pull/33)）**：
  - 拆分模型管家「重新校准」与本地文件夹扫描操作，并在开始运行按钮上方新增当前模式模型就绪状态条与下载校验摘要（感谢 **[@98jinshanshan](https://github.com/98jinshanshan)**）。
  - 整合换人舞台「洋葱皮叠加对比（Onion Skin）」模式（双透明度滑杆 + 同步播放控制），完成换行符与三语词典同步审计（感谢 **[@wangqianreally](https://github.com/wangqianreally)**）。
- **附加模型目录（[Issue #34](https://github.com/panxxpan/Tela-H3-Studio/issues/34)）与上传内容去重（[Issue #30](https://github.com/panxxpan/Tela-H3-Studio/issues/30)）**：
  - 新增可配置的 `extra_model_dirs` 多目录只读扫描列表，支持跨盘符统一发现权重（感谢 **[@jerryYuX](https://github.com/jerryYuX)**）；引入 SHA-256 上传去重与安全孤儿存储清理（感谢 **[@chenfanjey](https://github.com/chenfanjey)**）。
- **自定义分辨率（`W × H`）全平台支持**：
  - 视频生成、视频换人与超清生图均支持 32px 对齐自定义宽高、`⇄` 横竖屏对调、L3 防爆校验、MCP 透传与参数复用。
- **界面框架重构、侧边彩色进度条硬件浮窗与社区工作流集成**：
  - 顶栏核心切换区三栏对称居中锁定，彻底消除中英文下 `.p-rail` 横向滚动条，展开管线卡片增设明/暗双主题渐变标题底纹与当前块高亮，右侧新增可吸附折叠的 **100% 彩色条硬件监控浮窗（`#hwDock`）**；吸纳日志自动折叠、换人 **AI 看片写词**、**检测切镜** 与 **Reinhard 色彩迁移**。
- **MiniMax H3 提示词参考手册、H3-Image-PE 写词扩写与智能子模式模板**：
  - 顶栏与各卡片新增纯文本可折叠「参考手册（`#promptGuideModal`）」，打开时按当前任务自动展开对应章节并新增第七章超清生图规范；升级生图 AI 扩写为 **MiniMax-H3-Image-PE** 静帧规则，并让生图/视频/换人模板按子模式与引擎智能适配。

### v0.4.11 更新要点

- **内置官方 MiniMax-H3 写词规范 Skill（[Issue #25](https://github.com/panxxpan/Tela-H3-Studio/issues/25)）**：
  - 随项目完整内置 `studio/skills/h3-prompt-writing/`（`SKILL.md`、`references/base-en.txt`、`references/ref-en.txt`）与统一路由模块 `studio/h3_prompt_skill.py`，同时接入 `/api/ai-write-prompt` 与 `/api/polish-prompt`。
  - 后端自动区分 `T2VA / I2VA / FL2VA / L2VA`（注入 `base-en.txt`）与 `Ref2VA / 六段式换人`（注入 `ref-en.txt`），与生图 / Viggle 编辑 / 精简换人 / AI 识别严格隔离；统一 `max_tokens=3000`、执行字段顺序/首行对齐/无代码块/`||` 分窗校验与 1 次自动纠错重试，并在热更新中校验四件套完整性。
- **中文 Windows GBK（CP936）↔ UTF-8 全链路编码加固（[Issue #27](https://github.com/panxxpan/Tela-H3-Studio/issues/27)）**：
  - 在启动脚本、守护进程、更新器与后端全链路启用 `chcp 65001` 与 `PYTHONUTF8=1`；为配置文件/配方/日志解码补齐 UTF-8 → GB18030 兜底；对所有非 ASCII 路径与多镜故事板中文提示词采用纯 ASCII UTF-8 `@file` 中转（`ensure_ascii=True`），彻底解决中文系统调用 `tela.exe` 报 GBK/UTF-8 编码错问题，并将最佳兼容引擎同步至 **`tela v0.5.19`**。
- **新增 21:9 超宽电影画幅支持（[PR #28](https://github.com/panxxpan/Tela-H3-Studio/pull/28)）**：
  - 全面支持视频生成（0.38–2.0MP）、视频换人与超清生图（4MP/8MP/16MP）的 32 倍数对齐 `21:9` 分辨率阶梯、上传素材比例自动识别（`ratio >= 2.05`）、MCP 工具说明与三语界面选项，感谢 **[@pokedo0](https://github.com/pokedo0)**。
- **无限叠串多 LoRA 支持（[Issue #23](https://github.com/panxxpan/Tela-H3-Studio/issues/23)）**：
  - 在专业视频、换人与生图工作台提供「+ 添加 LoRA」动态叠加面板（独立模型 + 强度 + `auto`/`branch`/`fold`/`ref` 挂载模式），向后兼容 `lora2` 并提供多加速 LoRA 叠串 L3 防呆提醒。
- **故事板逐镜抽卡、尾帧串联、自动拆镜与无损拼接（[Issue #13](https://github.com/panxxpan/Tela-H3-Studio/issues/13)）**：
  - 支持单镜独立渲染/重抽、一键提取上一镜尾帧接入当前首帧、整条故事板生成后自动拆分为逐镜 `.mp4`（`shots_split_export`），以及通过 `POST /api/storyboard/concat` 一键流拷贝/重编码拼接已出分镜。
- **调度器预设、`--knots` 曲线、专家模式持久化、配方全保真与子模式引导（[Issue #26](https://github.com/panxxpan/Tela-H3-Studio/issues/26)）**：
  - 新增 `linear` / `simple` / `sgm_uniform` / `karras` / `beta` 调度器预设并实时生成合规 `--knots`；支持重启持久保留「自由实验模式（`expert_override_default`）」；自定义配方完整还原底层模型、追加 LoRA、步数与调度器；在视频子模式区增加一行场景选择引导。
- **实时日志自动滚动修复与发布包强门禁自检**：
  - 修复长日志不随输出自动滚到底部及回看位置跳跃问题（新增 `overflow-anchor: none`、上翻智能暂停+「跳到底部」悬浮按钮、`requestAnimationFrame` 展开同步与 2,000 行 DOM 上限）；`tools/build_release.py` 构建后自动调用 `studio.updater.validate_update_archive()`（新增 `--verify <zip>`），杜绝配置泄漏与半成品 Skill 包。

### v0.4.9 更新要点

- **修复视频自定义时长回弹失效**：引入显式 `durCustomMode` 状态锁，彻底解决新手/专业模式下选择自定义秒数及清空/修改数值时自动切回预设并隐藏输入框的问题。
- **全链路 `tela` 引擎参数对齐与审计加固**：修复局部重绘 `--frames` 底图帧数对齐、ComfyUI 回退目录发现（`TELA_MODELS` 与 `--models` 策略）、`--video-vae-decode` 传参顺序、`text_quant` 编码器优先级、独立超分历史/尾帧/MCP 全链路与 SeedVR2 `0` 值参数透传、故事板逐镜保真与 `shift`/`refmod` 重置、`--pins` `17k+5` 与分窗互斥、`--cuda-graph auto`、`refmod` 显存/内存预算转发、CodecOPSD/`pcrg` 校验、BF16 编码器全键扫描、多卡切换失败回滚及独立超分 Preflight 精简展示。

### v0.4.8 更新要点

- **视频生成 / 换人 / 生图管线级串联超分（方案 A · 保留独立「高清超分」页签）**：
  - 将生成后直出超分（`--upscaler`）提升为专业模式顶部管线与主卡片独立步骤（视频生成 **`05 高清超分`**、视频换人与超清生图 **`04 高清超分`**），配备一键直出开关（自动 Hard Deload 零叠加显存）、实时分辨率预估胶囊（如 `RelayVSR 2× → 2624x1472`）与分引擎微调项（RelayVSR `detail` / `interval`；SeedVR2 `color-fix` / `tile`）。
  - 新手模式同步展示直出超分后实际分辨率预测胶囊。
  - 新增多镜故事板（`--shots`）直出串联超分 L3 护栏，拦截上游逐镜连乘放大（`2×→4×→8×`），并修复生成完成写入 `.meta.json` 的成片真实分辨率记录。

### v0.4.7 更新要点

- **原生适配上游 `tela main` RelayVSR 与 SeedVR2 高清超分**：
  - 跟进上游 [sfumato-ai/tela](https://github.com/sfumato-ai/tela) `main` 分支（`tela 0.5.18`，ABI v5）原生 `--upscaler` 能力，全面适配 **RelayVSR**（图像与视频时序 2× 超分）和 **SeedVR2**（3B/7B 扩散模型超分）。
  - 新增独立「**高清超分**」工作区标签页，支持对现有图片/视频直接执行 `-i <path> --upscaler ...` 独立放大（保留原帧率与原音轨），并在舞台成品区与历史卡片提供一键「→ 2× 超分」接力。
  - 在视频生成、视频换人、超清生图面板中增加可选后置**串联 `--upscaler` 超分**选项；「模型管家」新增 RelayVSR / SeedVR2 模型组合与规范校验，自动规避 `diffusion_models\relayvsr\` 同名目录冲突。
- **支持 `res_2s` 采样器与 `--ram-budget` / `--spill-dir` 内存策略**：
  - 采样器新增 `res_2s`（附带 L0 能力门禁保护）；右上角「设置」新增主机系统内存上限（`--ram-budget`）与高速溢出目录（`--spill-dir`）配置。
- **修复自定义显存限制失效与参考图完整缩略图展示**：
  - 修复「设置 → 自定义显存上限 (GB)」缺少上下界与 `NaN`/`Infinity` 校验、多卡切换覆盖未保存修改、`low_vram` 与 `vram_budget_mode` 优先级倒挂、16GB 显卡选「最高激进」反被锁 `12gb`、32GB 内存主机误报 `commit_tight` 等问题。
  - 参考图上传缩略图、故事板小图格子与队列缩略图统一改为完整居中适配（`object-fit: contain`），竖图/横图完整显示不裁切。
- **全方位前后端稳定性与细节修复**：
  - 修复零 Python 首次启动 `bootstrap.ps1` 捕获 `pip` 输出崩溃、端口检测误选 Windows 保留端口、CUDA 13 (`nvidia/cu13/bin/x86_64`) 运行库检测与修复、`refresh_windows_path()` 冲掉环境变量、环境变量 `COMFYUI_MODELS` 丢失、中文路径 CP936 乱码、设置页返回脱敏、回滚误删最旧备份、MCP 启动失败假成功、以及前后端故事板/Inpaint/换人/RefMod/队列状态隔离等隐藏问题。

### v0.4.6 更新要点

- **多条队列结果保存与右侧画廊刷新修复**：
  - 修复批量队列切换时轮询错过中间完成项导致右侧作品库（Gallery）和舞台不刷新的问题（新增 `completion_seq` 追踪与去重 SSE `queue_event: "done"` 通知，并将画廊上限由 `12` 提升至 `24`）。
  - 为 `tela.exe` 输出、故事板 `@shots` 与视频换人引导路径新增纯 ASCII 安全中转与任务隔离，修复含中文/非 ASCII 命名或目录路径下无法保存 `outputs` 的问题；为默认空输出名补全 `_1`/`_2` 递增防重名，并深拷贝批量入队载荷。
- **全面跟进 `tela v0.5.18` 上游能力（`v0.5.9–v0.5.18`）**：
  - `tela >= 0.5.11` 下解锁 RTX 30 / 40 系（`sm_86`/`sm_89`）运行 **NVFP4-AWQ Qwen3-VL** 文本编码器（`text=nvfp4` 走 bf16-dequant，`nvfp4a8` 保留 50 系 Blackwell 专属）。
  - `tela >= 0.5.13` 下解锁故事板分镜同时传入首尾帧与 `--ref` 参考图。
- **多参考图鼠标拖动排序（[Issue #22](https://github.com/panxxpan/Tela-H3-Studio/issues/22)）**：在「超清生图多参考」「视频多参参考」「换人追加参考图」「RefMod 编译器素材」四处均支持鼠标拖动（`⋮⋮` 手柄 + `↑`/`↓` 微调按钮）实时调整顺序并刷新 `<Picture N>` 编号，感谢 **[@vstone2024](https://github.com/vstone2024)**。
- **故事板 Pika 跟随第一镜与 RefMod 磁盘删除**：
  - 修复故事板模式二（RefMod）路由及切模式时 Pika/AnyFlow LoRA 丢失问题，新增「**后续镜头统一跟随第 1 镜采样设置**」锁，防止第 2 镜起退回 25 步原生去噪。
  - 新增 `DELETE /api/refmods/{name}` 后端接口与前端 RefMod 删除按钮及管理列表，并修复导入 JSON 字符串格式 `sh.refmod` 无法删除/改权重的 Bug。
- **修复社区反馈问题（#14 / #16 / #18 / #19 / #20 / #21）**：
  - **[#19](https://github.com/panxxpan/Tela-H3-Studio/issues/19)**（**[@yishiqwq](https://github.com/yishiqwq)**）：全链路注入 `CUDA_DEVICE_ORDER=PCI_BUS_ID`，多卡序号严格对齐 `nvidia-smi`。
  - **[#18](https://github.com/panxxpan/Tela-H3-Studio/issues/18)**（**[@yishiqwq](https://github.com/yishiqwq)**）& **[#21](https://github.com/panxxpan/Tela-H3-Studio/issues/21)**（**[@madisonTc](https://github.com/madisonTc)**）：下载引擎 SDK 安装支持清华源 -> 官方 PyPI 回退，模型下载在 `hf-mirror.com` 失败后自动回退 `huggingface.co` 直连并提供 SSL/代理排查提示。
  - **[#16](https://github.com/panxxpan/Tela-H3-Studio/issues/16)**（**[@eokoo](https://github.com/eokoo)**）：取消 ComfyUI 目录硬链接展平写盘，改为纯只读递归扫描并直接透传子目录路径给 `tela`。
  - **[#20](https://github.com/panxxpan/Tela-H3-Studio/issues/20)**（**[@yishiqwq](https://github.com/yishiqwq)**）：上传图片及作品库自动探测像素宽高与 EXIF 方向，自动匹配视频生成比例并按竖屏/横屏等比例展示缩略图。
  - **[#14](https://github.com/panxxpan/Tela-H3-Studio/issues/14)**（**[@dj1394](https://github.com/dj1394)**）：模型管家将当前所选玩法必需模型置顶高亮并自动展开明细显示子目录路径。

> 更多历史更新：请查看 **[CHANGELOG.zh-CN.md](./CHANGELOG.zh-CN.md)**（[English Changelog](./CHANGELOG.md)）。

## 需要准备什么

- **系统与显卡**：Windows 10 / 11 或 Linux x86_64（公测版），NVIDIA 显卡，显存 6GB 起步。`tela` 官方预编译包仅面向 `sm_86`、`sm_89`、`sm_120` 架构（**RTX 30、40、50 系**）；RTX 20 系（`sm_75`，Turing）需自行编译 `tela v0.5.20+`；**GTX 10 系（Pascal `sm_61`）及更早架构暂不支持**。多卡主机（如 40 系 + 50 系混插）可直接在界面内指定目标显卡。
- **显卡驱动**：支持 CUDA 12.8 或更高版本（Windows 推荐 `572+` 驱动）。
- **磁盘空间**：预留 40GB 以上空间放模型（4-bit Qwen3-VL 与 Viggle INT4 体积均减半，且支持只读复用 ComfyUI 目录已有模型）。
- **系统内存**：物理内存不超过 32GB 的电脑，建议把 Windows 虚拟内存（或 Linux Swap）设为 45GB–65GB（放在固态硬盘上），界面会自动读取本机真实可用提交内存（Linux 通过 `/proc/meminfo`）给出防爆提醒。
- **Python**：Python 3.9 以上。Windows 首次启动若未安装会自动下载免安装版 Python 3.12。
- **Tela 引擎**：到 [tela Releases](https://github.com/sfumato-ai/tela/releases) 下载 Windows（`tela-windows-x86_64-cu134.zip` / `cu128`）或 Linux（`tela-linux-x86_64-cu134.tar.gz` / `cu128`）版并解压（若使用原生 **RelayVSR / SeedVR2 / TaoMate-RefVSR** 超分，需使用最新 `tela v0.5.26+ / main` 构建版）。最佳兼容 **tela v0.5.26 / main**（通过严格 L0 版本门禁向后兼容 `v0.5.1+`）。

## 安装

1. 前往 [Releases](https://github.com/panxxpan/Tela-H3-Studio/releases) 下载 Windows + Linux 统一发布包 `Tela-H3-Studio-v0.5.8.zip`（或点 Code → Download ZIP）并解压。
2. 把 `studio/` 文件夹、`run_tela.py`、`启动Tela创作中台.bat` 和 `启动Tela创作中台.sh` 放进 `tela` 解压目录，与 `bin` 同级：

   ```text
   D:\Tela\  （或 Linux 下的 ~/Tela/）
   ├── bin\tela.exe           （Linux 下为 bin/tela，官方包自带）
   ├── assets\                官方包自带
   ├── presets\               官方包自带
   ├── studio\                本仓库
   ├── run_tela.py            本仓库
   ├── 启动Tela创作中台.bat    本仓库（Windows 启动器）
   └── 启动Tela创作中台.sh     本仓库（Linux 启动器）
   ```

3. **Windows 启动**：双击 `启动Tela创作中台.bat`。它会自动查找或下载便携 Python、安装界面依赖并打开窗口。工作期间请保持黑色命令行窗口开启。
4. **Linux 快速启动（公测版）**：
   - Windows 与 Linux 共用同一份单一发布压缩包，解压后在目录内执行（首次运行会自动在根目录生成 `./启动Tela创作中台.sh` 快捷脚本）：
     ```bash
     chmod +x studio/bootstrap.sh && bash studio/bootstrap.sh
     ```
   - 如需指定自定义引擎路径，可通过环境变量覆盖 `TELA_ROOT` 或 `TELA_EXE`（例如 `TELA_ROOT=/path/to/tela bash studio/bootstrap.sh`）。
5. 点击顶部的「模型管家」：
   - **多卡用户**：先在「运行显卡设备 (`--device`)」选中目标显卡，界面会自动按该卡架构给出精度推荐（如 RTX 50 系自动高亮 `NVFP4`）。
   - **已有 ComfyUI**：填入 ComfyUI 目录并点「关联 / 扫描目录」，零空间复用已有 H3 模型。
   - **全新部署**：选择存放目录，按显卡与玩法勾选组合（50 系首选 NVFP4，30/40 系首选 INT4；依托 50 层按块流式机制，小显存同样可选 21GB 魔搭直连原版 INT8），点击「一键下载所选组合」即可自动补齐 CUDA 12 运行库、FFmpeg 与模型。

## 主要功能

- **双工作区互通与 L0–L6 防冲突门禁**：右上角一键切换**新手模式**（三步直出，与专业模式流派实时同步）与**专业模式**（01 流派与底座 → 02 素材剧本 → 03 画布与滑窗 → 04 采样防冲突），内置等宽 6 格推理流派快捷切换（LightX2V 8步 / Pika 6步 / CZX 15步 / 原生 25步 TeaCache / pi-H3 4步 DWD / 自动重置），含 L0–L6 实时防呆拦截与运行前最终参数体检弹窗。
- **多显卡选择与 `CUDA_VISIBLE_DEVICES` 感知**：支持在「模型管家」与「设置」随时切换 CUDA 显卡，自动为 `doctor` / `render` / `quantize` 注入 `--device N`，实时同步该卡的推荐精度与显存安全线。
- **单次整段直出 + 全系显卡按块流式安全线**：视频生成默认**整段一次直出不主动切窗**（避免无 `||` 时剧情重复），显存吃紧时自动按 6G / 8G / 10G / 12G / 16G / 24G / 32G+ 档位注入 `--vram-budget` 50 层按块流式护航（6G–12G 自动配套 `--preload-codecs off`）；右上角「设置」支持手动切换**最低保守 / 推荐安全 / 最高激进 / 自定义 GB** 显存安全线；仅当提示词明确写出 `||` 分段时才按段数精准匹配完整单窗。
- **视频换人与 Viggle Remake 编辑**：同时支持 **Ref2VA 经典换人**与 **Viggle Remake 6 步换人 / 视频编辑**（`--remake on`、`--pins`、`--keyframe-until`、`0.38/0.57 MP` 档位与 `0.28 MP` 引导提速），支持 AI 识别目标与新角色、5 秒试片或完整原片输出、等比居中裁剪不拉伸、并排锁帧与拖拽卷帘实时对比。
- **视频生成**：支持文生/单图、多参（最多 9 图 + 1 视频 + 1 音频）、首尾帧（FL2VA）；提供官方标准比例 × `0.4 / 0.5 / 0.7 / 0.98 / 1.5 / 2.0 MP` 像素档位；支持 `2.5s` 等小数秒自动贴合最近 `17k+5` 帧网格及不限 60 秒的长视频 Context Window 分窗生成；专业模式支持 `v0.4.21` 的 `--ref-cache`、`attn=fp4`、无接缝羽化 `vae-video-dec=int8|int8:bf16`、`--crf`、`--pix-fmt`、`--cuda-graph` 细粒度控制。
- **采样配方与 ComfyUI 导入**：支持手动 `--knots` Sigma 曲线编辑与可视化，并可从 ComfyUI API / 工作流 JSON 中提取高价值画质参数（自动忽略 `strength=0` 绕过节点）并永久保存。
- **超清生图与 AI 高清超分（RelayVSR & SeedVR2）**：默认优先使用原生 **H3-Image**（6 步 PDD 直出 `4MP / 8MP / 16MP`，支持 `4:3` 等多比例，自动补齐 `--audio none` 与 Ostris 2D 去网格 VAE），仅本机未安装 H3-Image 时才自动向下兼容降级为视频底座出单帧；支持「高清超分」独立页签与后置串联 **RelayVSR / SeedVR2 (3B/7B)** 超分，成图可一键「→ 送去换人 / 生视频 / 2× 超分」。
- **系统内存预算与溢出目录控制**：「设置」面板支持配置 `--ram-budget` 与 `--spill-dir`，与按显卡架构匹配的显存安全预设、多卡切换和 CUDA 12/13 一键运行库修复协同工作。
- **AI 视觉写词辅助（可选）**：点右上角「设置」填写 OpenAI 兼容接口（智谱、DeepSeek、通义、OpenAI、Ollama 等）后，按官方 MiniMax-H3 规范结合目标时长与段数生成提示词（保留原语言台词不附英文重复翻译、默认 `non_diegetic_music: N/A`）；不配置也可离线使用全部渲染功能。

生成的结果保存在 `outputs\` 目录，并附带 `.meta.json` 参数元数据，支持画廊一键回看与复用参数。

## 致谢

感谢社区伙伴与上游项目对 Tela Studio 的贡献与支持：

- **[@helloHub1212](https://github.com/helloHub1212)** — 贡献 Linux 启动脚本与跨平台运行时适配（`启动Tela创作中台.sh`、`studio/bootstrap.sh`、POSIX 引擎/动态库/弹窗探测），合入 `v0.5.4`（[PR #9](https://github.com/panxxpan/Tela-H3-Studio/pull/9)）。
- **[@Alice414](https://github.com/Alice414)** — 贡献实验性无限画布（Beta）工作台与媒体导出安全接口（`v0.5.4` [PR #69](https://github.com/panxxpan/Tela-H3-Studio/pull/69)），以及浅色主题表单控件与 `globalThis.__telaState` AI 扩写修复、作者署名与禁止商用声明、实验性无限画布独立补丁检查 / SHA-256 校验更新与一键回滚（`v0.5.5` [PR #79](https://github.com/panxxpan/Tela-H3-Studio/pull/79)、[PR #81](https://github.com/panxxpan/Tela-H3-Studio/pull/81)、[PR #83](https://github.com/panxxpan/Tela-H3-Studio/pull/83)、[PR #84](https://github.com/panxxpan/Tela-H3-Studio/pull/84)）。
- **[@244972866](https://github.com/244972866)**、**[@jerryYuX](https://github.com/jerryYuX)**、**[@lshilin447-art](https://github.com/lshilin447-art)** 与 **[@omnipotence0101](https://github.com/omnipotence0101)** — 反馈多 LoRA 下拉截断压扁问题（[Issue #88](https://github.com/panxxpan/Tela-H3-Studio/issues/88)）、提出故事板全局音色参考建议（[Issue #85](https://github.com/panxxpan/Tela-H3-Studio/issues/85)）、反馈关闭前端后重连后台与恢复运行节点问题（[Issue #87](https://github.com/panxxpan/Tela-H3-Studio/issues/87)），均于 `v0.5.6` 修复落地；以及此前 `v0.5.5` 的舞台隐私折叠（[Issue #77](https://github.com/panxxpan/Tela-H3-Studio/issues/77)）与中文 README 按钮文案同步（[Issue #78](https://github.com/panxxpan/Tela-H3-Studio/issues/78)）。
- **[@pokedo0](https://github.com/pokedo0)** — 贡献主舞台可折叠提示词、双层紧凑参数网格与 `19x19` 圆形 SVG 画廊星标角标（`v0.5.4` [PR #73](https://github.com/panxxpan/Tela-H3-Studio/pull/73)），以及此前 `v0.5.1`、`v0.4.15` 与 `v0.4.11` 的多项改进。
- **[@Weller2018](https://github.com/Weller2018)**、**[@yangbiaoliu](https://github.com/yangbiaoliu)**、**[@EclosionY](https://github.com/EclosionY)**、**[@kevinegf](https://github.com/kevinegf)**、**[@mytoop](https://github.com/mytoop)** — 反馈并推动落地多参 FL2VA 首尾帧锚点、换人背景参考抗 `<Subject 2>` 隔离、不限制显存预算档位、换人看片写词偶数尺寸与错误日志，以及 `-filter_complex_script` 规避 Windows 命令行溢出（`v0.5.4` [Issue #74](https://github.com/panxxpan/Tela-H3-Studio/issues/74)）与长提示词自动 `--metadata sidecar` 护栏（`v0.5.5` [Issue #80](https://github.com/panxxpan/Tela-H3-Studio/issues/80)）（[Issues #66](https://github.com/panxxpan/Tela-H3-Studio/issues/66)、[#70](https://github.com/panxxpan/Tela-H3-Studio/issues/70)、[#71](https://github.com/panxxpan/Tela-H3-Studio/issues/71)、[#72](https://github.com/panxxpan/Tela-H3-Studio/issues/72)、[#74](https://github.com/panxxpan/Tela-H3-Studio/issues/74)、[#80](https://github.com/panxxpan/Tela-H3-Studio/issues/80)）。
- **[@fivemz](https://github.com/fivemz)** — 贡献生图全档位 `1MP–16MP` 与原图比例/像素跟随、超分对比与灯箱缩放、台词格式高亮、图生词语言对齐、步数耗时透显及模型管家高亮定位等多项改进，合入 `v0.5.3`（[PR #54](https://github.com/panxxpan/Tela-H3-Studio/pull/54)–[#59](https://github.com/panxxpan/Tela-H3-Studio/pull/59)）。
- **[@jqiris](https://github.com/jqiris)** — 贡献 `hybrid (fl2va+ref2va)` 混合底座与 `ref2v_turbo_8step/4step` 加速 LoRA 识别修复，合入 `v0.5.3`（[PR #63](https://github.com/panxxpan/Tela-H3-Studio/pull/63) / [Issue #61](https://github.com/panxxpan/Tela-H3-Studio/issues/61)）。
- **[@kumo-31](https://github.com/kumo-31)** — 反馈内置 Turbo/蒸馏底座无 LoRA 6 步直跑被 L3 拦截问题，推动 `v0.5.3` 放行支持（[Issue #64](https://github.com/panxxpan/Tela-H3-Studio/issues/64)）。

- **[@98jinshanshan](https://github.com/98jinshanshan)** — 贡献模型管家校准/扫描操作拆分与运行按钮上方模式就绪状态条，合入 `v0.4.12`（[PR #31](https://github.com/panxxpan/Tela-H3-Studio/pull/31)、[PR #32](https://github.com/panxxpan/Tela-H3-Studio/pull/32)）。
- **[@wangqianreally](https://github.com/wangqianreally)** — 贡献换人舞台「洋葱皮叠加对比（Onion Skin）」功能及三语本地化，合入 `v0.4.12`（[PR #33](https://github.com/panxxpan/Tela-H3-Studio/pull/33)）。
- **[@jerryYuX](https://github.com/jerryYuX)** — 提出配置附加模型扫描目录（`extra_model_dirs`）需求建议，落地于 `v0.4.12`（[Issue #34](https://github.com/panxxpan/Tela-H3-Studio/issues/34)）。
- **[@chenfanjey](https://github.com/chenfanjey)** — 反馈本地上传与输出重复文件占用空间问题，推动 `v0.4.12` 上线 SHA-256 上传去重与安全清理（[Issue #30](https://github.com/panxxpan/Tela-H3-Studio/issues/30)）。
- **社区微信群友（魔改中台贡献者）** — 分享社区魔改中台特性与交互思路并在 `v0.4.12` 中吸纳落地（实时硬件监控浮窗、日志自动折叠、换人 AI 看片写词、硬切检测、H3 提示词编写参考手册与 Reinhard 色彩迁移）。
- **[@pokedo0](https://github.com/pokedo0)** — 贡献 `21:9` 超宽电影画幅支持，合入 `v0.4.11`（[PR #28](https://github.com/panxxpan/Tela-H3-Studio/pull/28)）。
- **[@jovanyGao](https://github.com/jovanyGao)** — 反馈中文 Windows 提示词 GBK/UTF-8 编码问题，合入 `v0.4.11`（[Issue #27](https://github.com/panxxpan/Tela-H3-Studio/issues/27)）。
- **[@MarsSovereign](https://github.com/MarsSovereign)** — 提供详尽使用体验与优化建议，推动 `v0.4.11` 落地调度器预设、自由实验模式持久化、配方全保真与子模式引导（[Issue #26](https://github.com/panxxpan/Tela-H3-Studio/issues/26)）。
- **[@Ning-987](https://github.com/Ning-987)** — 提出单任务叠加多个 LoRA 需求建议，合入 `v0.4.11`（[Issue #23](https://github.com/panxxpan/Tela-H3-Studio/issues/23)）。
- **[@yishiqwq](https://github.com/yishiqwq)** — 提交详尽的复现环境、根因分析与验收标准，协助完成 `v0.4.5` 多卡 `CUDA_DEVICE_ORDER=PCI_BUS_ID` 对齐、pip 官方 PyPI 回退及竖屏图片/作品库画幅适配（[Issues #18](https://github.com/panxxpan/Tela-H3-Studio/issues/18)、[#19](https://github.com/panxxpan/Tela-H3-Studio/issues/19)、[#20](https://github.com/panxxpan/Tela-H3-Studio/issues/20)），并提出接入官方 MiniMax-H3 写词 Skill 建议（[Issue #25](https://github.com/panxxpan/Tela-H3-Studio/issues/25)）。
- **[@vstone2024](https://github.com/vstone2024)** — 提出多参考图鼠标拖动排序需求建议，修复合入 `v0.4.5`（[Issue #22](https://github.com/panxxpan/Tela-H3-Studio/issues/22)）。
- **[@madisonTc](https://github.com/madisonTc)** — 提供 `hf-mirror.com` 下载异常完整日志，推动加入 HuggingFace 官方直连回退与代理/SSL 排查提示（[Issue #21](https://github.com/panxxpan/Tela-H3-Studio/issues/21)）。
- **[@dj1394](https://github.com/dj1394)** — 提出模型管家高亮并自动展开所需模型列表的需求建议，合入 `v0.4.5`（[Issue #14](https://github.com/panxxpan/Tela-H3-Studio/issues/14)）。
- **[@eokoo](https://github.com/eokoo)** — 反馈本地素材拖放上传触发浏览器跳转（[Issue #12](https://github.com/panxxpan/Tela-H3-Studio/issues/12) 合入 `v0.4.1`）以及关联 ComfyUI 目录在根目录冗余写入硬链接的问题（[Issue #16](https://github.com/panxxpan/Tela-H3-Studio/issues/16) 修复合入 `v0.4.5`）。
- **[@BIGWOO](https://github.com/BIGWOO)** — 贡献繁體中文（`繁體中文`）界面本地化支持（[PR #11](https://github.com/panxxpan/Tela-H3-Studio/pull/11)）。
- **爱鼓捣的大白（微信一群）** — 贡献多项实测稳定性与交互优化并合入 `v0.3.5` 与 `v0.3.7`：`run_tela.py` 解决 ComfyUI 便携包 `._pth` 启动隔离、日志 SSE 重连与贴底滚动、任务总耗时、自动 LoRA 白名单、`runtime_mixed` 隔离、空描述换人防退回提示词、专业模式顶部横向管线条、`@` 素材引用补全、参考图灯箱预览及分栏作品墙思路。
- **[@xiyunyun](https://github.com/xiyunyun)** — 贡献 Windows 上传中文/非 ASCII 文件名纯 ASCII 化修复，彻底避免 `ffprobe` 与 `tela` 路径解析报错（[PR #3](https://github.com/panxxpan/Tela-H3-Studio/pull/3)）。
- **[@aigc-unclejoel](https://github.com/aigc-unclejoel)** — 贡献完整中英文双语界面、本地化自动化测试套件及 `tools/audit_i18n.py` 翻译审计工具（[PR #2](https://github.com/panxxpan/Tela-H3-Studio/pull/2)）。
- **[@jammyjaccy](https://github.com/jammyjaccy)** — 提出并详述多显卡设备选择（`--device`）与 `CUDA_VISIBLE_DEVICES` 需求建议（[Issue #1](https://github.com/panxxpan/Tela-H3-Studio/issues/1)）。
- **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)** — 提供上游原生 C++/CUDA 推理引擎，让本地流畅运行 MiniMax-H3 与 Viggle Remake 成为可能。

## 许可

[Source-Available Community License v1.0](./LICENSE)。个人非商业使用免费；年营收或累计融资达到 100 万美元的组织需要商业授权；再分发要保留协议并注明改动。
