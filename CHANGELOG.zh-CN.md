# 更新日志（Changelog）

[English](./CHANGELOG.md) | **简体中文**

本文件记录 **Tela Studio** 的完整版本更新历史。

---

## v0.5.9（2026-12-24）

### 内置无限画布升级至 `v1.0.12`
- **同步无限画布最新 `v1.0.12`（感谢 [@Alice414](https://github.com/Alice414)）**：
  - 从 `Alice414/tela-infinite-canvas` 拉取经 SHA-256、安全与冲突校验通过的 `v1.0.12`，完整保留 Studio `v0.5.6` 的运行中节点自动恢复（Issue #87）与滚动 `flex-shrink` 加固（Issue #88）。
  - 新增 **自由画布 / 配置中心双模式**、**JSON 配置导入**（Tela 配置卡 / 合集 / ComfyUI 工作流）及 **缺失模型与 LoRA 红字检测**（可一键直达模型管家下载）。
  - 防呆开启时仅开放比例、MP、时长、数量、种子和种子模式等基础参数；修复缩放百分比、Ctrl+Z 撤销、配置中心取消后的高亮残留、预设 LoRA / 双采第二段映射与批量建图速度。
  - 局部重绘支持多图列表选择、蒙版本地另存并自动回填；多选节点支持对齐与建组，并修复节点标题与分组命名。

### 全栈稳定性与可靠性审计修复（16 项核心问题 + 7 轮验收闭环）
- **启动阻断与设置事务回滚**：
  - 修复配置自定义内核目录（`tela_bin_dir`）后重启报 `NameError: apply_tela_bin_dir` 导致无法启动的 P0 阻断；统一设置中心、关联 ComfyUI、新手初始化与整包下载的配置文件 / 进程环境 / Windows 注册表（`TELA_MODELS`）原子保存与失败回滚。
- **二阶段成片保护与 RelayVSR 分段超分加固**：
  - 移除分段封装 `-shortest` 改为按视频时长限幅音轨，彻底杜绝短音轨截断长视频；修复零重叠/自定义分段精准切帧与 5% 尾段容差日志，并以编译计划显式元数据（`pixel_upscale_meta`）修复独立超分手动分段与旧版自动分段识别。
  - 升级二阶段落盘校验为真实解码帧与显示时间戳（PTS）覆盖校验（兼容变帧率，拦截 `faststart` 半截截断与首关键帧丢失），补齐多音轨逐轨比对并与分段拼接的视频时长交集对齐（避免旧引擎长音轨误删有效成片，同时严拦音轨缺失或截短）。
  - 阶段 2 异常、无法校验或手动取消时均以防重名路径保留阶段 1 完整视频（`*_stage1_saved.mp4`），并在任务历史区分状态、提供直达查看与送入超分入口。
- **串行队列并发、自动关机与递增种子保真**：
  - 解耦任务历史写盘与队列推进并加锁工作线程交接，杜绝写盘异常卡死队列或旧线程退出清空新任务导致并发冲突。
  - 区分“关闭未来自动关机”与“撤销当前系统关机计划”，撤销失败时保留状态、透显错误并提供重试；递增种子批次逐条落盘真实种子，历史重跑精准复现。
- **预检防串台、参数完整回填与交互修复**：
  - 提交与预检引入请求冻结与工作区代际校验，彻底阻止等待预检时切换工作区把新页面参数提交到旧接口；修复故事板全局参考图/音色（`shotsRefs`）回填，以及专业/新手模式下扩画（ReFrame）、双采（步数/节点/切分步）、SeedVR2/RelayVSR 超分槽位与分段参数的完整回填保真。
  - 修复含 `#`/空格路径的任务链接与画布导出、生图遮罩编辑器常驻页尾无法关闭（`.mask`）、更换超分输入残留旧缩略图、历史筛选乱序响应覆盖、新手扩画左右画幅不一致及 1280×720 硬件浮层自动折叠避让。

---

## v0.5.8（2026-12-23）

### 原生视频扩画（ReFrame）、双阶段无缝接力与预设工坊增强
- **原生视频扩画（ReFrame）与局部擦除/替换救场**：
  - Clean-Room 新增「视频扩画」工作区，支持 16:9 / 9:16 / 1:1 / 21:9 等多画幅外扩、自由偏移、局部涂抹擦除/替换救场与自动 32 像素对齐，并支持通过 ModelScope / HuggingFace 按需拉取 `H3-ReFrame` LoRA。
- **同分辨率双阶段无缝接力（Dual-Pass Handoff）**：
  - 支持一采按 `--stop-after-step` 提前交棒、二采通过 `--canvas` + `--resume-step` 同分辨率原生接力精修；预设工坊同步补齐导出/导入与 ReFrame 挂载支持。

### 多参考图 AI 扩写修复与 `tela v0.5.26` 引擎适配
- **多参考图 AI 扩写全链路修复 & 新增豆包 / 升级 WorkBuddy 本地 AI Agent**：
  - 修复 AI 提示词扩写仅读取参考图 1 的问题，完整打通本地 AI Agent、OpenAI 兼容 API 与无限画布，支持全部参考图与首/尾帧多图协同看图扩写。
  - 新增 **豆包 (`doubao` CLI)** 自动发现与短文本 / 长文本 / 多图 `prompt.txt` 适配，并扩展 **WorkBuddy / CodeBuddy**（`workbuddy` / `codebuddy` / `cbc`）安装路径、`~/.codebuddy` / `~/Doubao` 桌面端提示与命令行安装引导。
- **升级适配 `sfumato-ai/tela v0.5.26` & 手动指定内核目录（`tela_bin_dir`）**：
  - `BEST_TELA_VERSION` 同步至 `0.5.26`；设置弹窗新增手动指定本地 `tela` 内核目录（支持浏览与一键恢复内置 `bin/`，热重载不破坏内置 FFmpeg 探测）。

### 原生「另存为」与「定位文件」全端统一
- **下载体验重构**：
  - 舞台（视频 / 图片 / 换人 / 扩画）、新手灯箱与任务历史统一接入系统原生「另存为」弹窗（`/api/media/save-as`）与文件管理器「定位文件」（`/api/media/reveal`）；局域网 / 无头环境自动回落为浏览器附件下载（`/api/media/download`），并修复含 `#` / 空格文件名的 URL 编码截断问题。

### 社区 Issue 集中修复与前端架构瘦身
- **故事板单镜渲染保留参考图（[Issue #99](https://github.com/panxxpan/Tela-H3-Studio/issues/99)，感谢 [@LQRIDGE](https://github.com/LQRIDGE)）**：
  - 修复单镜渲染时丢失单镜参考图（`sh.ref`）与全局参考素材（`shotsRefs`）的问题，并在分镜卡片展示 `ref ×N` 徽标。
- **RelayVSR 原生 `O(1)` 流式超分直通与分段控制（[Issue #97](https://github.com/panxxpan/Tela-H3-Studio/issues/97)，感谢 [@Ehustein](https://github.com/Ehustein)）**：
  - 在 `tela >= 0.5.26` 上默认直通 RelayVSR 原生 `O(1)` 帧级流式超分（零接缝闪烁）；同时新增超分分段模式（自动 / 自定义分段 / 关闭）、分段时长与 `0–24` 重叠帧裁剪控制。
- **生图重绘可视化遮罩画笔编辑器（[Issue #60](https://github.com/panxxpan/Tela-H3-Studio/issues/60)，感谢 [@aije](https://github.com/aije)）**：
  - 高清生图「重绘」模式新增交互式遮罩画笔编辑器，支持画笔、矩形框选、橡皮擦、撤销、反选、清空与上传原图同步。
- **4-bit 文本编码提示修正与物理内存风险预警（[Issue #96](https://github.com/panxxpan/Tela-H3-Studio/issues/96)，感谢 [@gensou747](https://github.com/gensou747)）**：
  - 修复已启用 `text=int4` 时仍误提示“开启 text=int4”的文案问题，并新增主机物理内存接近极限 / Windows TDR 风险预检警告。
- **GTX 10 / Pascal `sm_61` 不兼容提示（[Issue #98](https://github.com/panxxpan/Tela-H3-Studio/issues/98)，感谢 [@Douglas198196](https://github.com/Douglas198196)）**：
  - 顶栏新增老卡架构不兼容显眼横幅，并在中英文 README 明确写出硬件门槛。
- **前端 18 模块结构瘦身、ESM 入口修复与许可证补全**：
  - 拆分 `video-storyboard.js`、`task-drawer.js`、`preset-workshop-io.js`，全部 18 个前端模块严格控制在 1800 行内；补全 `main.js` 对 `preset-workshop-io.js` 的静态导入并新增全模块静态可达性门禁（确保配置中心导入/导出/应用与专业模式快速切换栏正常生效）；自更新器新增四段式热修版本号解析支持；新增 `LICENSE.LGPL-2.1` 与 `THIRD_PARTY_NOTICES.txt` 跟随上游声明。

---

## v0.5.7（2026-12-20）

### 配置中心（实验模式）与引导式新手工作台重构
- **全屏独立「⚡ 配置中心（实验模式）」**：
  - 采用紫/蓝双栏分区展示「我的配置」与紧凑 3×3 网格「官方预设」，支持 5 步装配插槽、本机显存与模型就绪体检、单卡与批量 **一键导出（`.tela-preset.json` / `.tela-presets-bundle.json`）** 以及 Tela 配置卡 / 合集 / ComfyUI 工作流万能导入。
  - 在槽 2 新增常驻的 **Spark 稀疏注意力（关闭即 Dense 全量抗油腻）、注意力精度（Attn FP8/INT8/FP4）、Spark 块序复用、VAE 解码精度（`int8:bf16`/`fp16`）** 以及 Tau / Warmup / Min Rows / DnA 参考缓存精细调节，并完整透传至新手与专业模式。
- **引导式新手工作台与结果大灯箱**：
  - 重构为左侧创作管线分步引导，自动记忆各任务上次选用的方案、步数档位、二采/超分插件、画幅与清晰度；展示清晰度像素与预计成片分辨率链路；修复 `尾帧 → 续拍` 走真 `FL2VA` 首帧续拍并展示写词页已挂素材条；修复灯箱「复用参数」回填与生图快捷接力。

### 本地 AI Agent 免填 API 与本地大模型显存释放
- **本地 AI Agent 自动发现与联通**：
  - 设置弹窗拓宽至 `860px`，新增 **Antigravity (`agy`) / ZCode / WorkBuddy / DeepSeek Harness / Gemini / Qwen / Claude / Codex / Ollama / LM Studio** 自动识别与直连适配器，以及 8 家国内/常用 API 一键填入预设。
- **本地大模型自动卸载与一键释放显存（[Issue #92](https://github.com/panxxpan/Tela-H3-Studio/issues/92)，感谢 [@244972866](https://github.com/244972866)）**：
  - 新增 `POST /api/llm/unload-local` 接口、设置项「AI 写词/看图后自动卸载本地大模型释放显存（LM Studio / Ollama）」及提示词栏一键「🧹 释显存」按钮，避免本地大模型长期占显存导致 Tela 爆显存。

### 长视频 RelayVSR 稳定性与阶段 1 成果保护
- **串接像素超分失败自动保留阶段 1 成片（[Issue #94](https://github.com/panxxpan/Tela-H3-Studio/issues/94)，感谢 [@jakeuj](https://github.com/jakeuj)）**：
  - 修复 `_execute_planned_tela_cmds` 在阶段 1 已成功生成视频、阶段 2 像素超分失败时无条件清理中间文件的问题：现自动保留为 `*_stage1_saved.mp4` 并在日志与错误提示中给出文件名，可直接拖入「高清超分」重试。
- **RelayVSR 长视频自动分段超分与无损拼接（[Issue #95](https://github.com/panxxpan/Tela-H3-Studio/issues/95)，感谢 [@Ehustein](https://github.com/Ehustein)）**：
  - 独立「高清超分」与两阶段串接使用 RelayVSR 处理 `>45s` 长视频时，自动按 `30s` 切片分段跑超分并无损拼接回单条 MP4，同时完整保留原视频音轨。

### 无限画布升级至 v1.0.11 与社区 PR 合入
- **无限画布升级至 `v1.0.11` 与启动后台多源镜像补丁恢复（[PR #90](https://github.com/panxxpan/Tela-H3-Studio/pull/90)，感谢 [@Alice414](https://github.com/Alice414)）**：
  - 从 `Alice414/tela-infinite-canvas` 拉取 SHA-256 校验通过的最新 `v1.0.11` 画布资源，并完整保留 Studio `v0.5.6` 的运行中节点自动恢复（Issue #87）与滚动 `flex-shrink` 加固（Issue #88）。
  - 合入 PR #90 启动后台检查恢复与 `raw GitHub → jsDelivr → statically` 镜像回退，并补齐清单源 HTTPS 域名白名单校验。
- **参考素材修饰后缀复用修复与舞台多 LoRA 显示（[PR #91](https://github.com/panxxpan/Tela-H3-Studio/pull/91)，感谢 [@pokedo0](https://github.com/pokedo0)）**：
  - 合入 PR #91，修复 `:match` / `:max` / `:prompt` 修饰符复用破图与后端校验问题，并补回舞台「生成参数」面板副 LoRA 与额外 LoRA 展示。

---

## v0.5.6（2026-12-19）

### LoRA 下拉菜单修复与全代码库滚动 Flex 容器布局审计
- **修复多 LoRA 下拉列表纵向压扁截断（[Issue #88](https://github.com/panxxpan/Tela-H3-Studio/issues/88)，感谢 [@244972866](https://github.com/244972866)）**：
  - 修复 `.ss-opt` 开启单行省略后在 11+ 个 LoRA 超出 `320px` 高度时被 Flexbox 纵向压扁成细条（形似乱码）的问题，为 `.ss-list > *` / `.ss-opt` / `.ss-grp` / `.ss-empty` 增加 `flex: 0 0 auto; flex-shrink: 0;` 与 `min-height: 32px`。
  - 新增靠视口底部自动向上弹出（`.ss-menu.ss-align-top`）、水平与垂直最大尺寸限幅、列表内部 `scrollTop` 滚动避免外层页面跳动、`37px` 等高对齐以及 `MutationObserver` 监听 `characterData` + `label` 实现简/繁/英即时同步。
  - 在 `base-layout.css` 补齐缺失的 `--blue-bg` 与 `--mono` 变量，恢复浅色模式选中蓝底高亮、拖拽高亮与等宽元信息标签。
- **全代码库 10 处同类可滚动纵向 Flex 容器统一加固**：
  - 统一为 `components.css`（`.ph-body`、`.stage-card`）、`modals-workspaces.css`（`.modal-h` / `.modal-f` / `.modal-b` / `.cfg-pane`、`.td-head` / `.td-body` / `#tdQueueList` / `#tdHistoryList`）与 `tela-canvas.css`（非视频节点 `.tc-node-body`、`.tc-node-top`、`.tc-node-scroll`、`.tc-script-table` / `.tc-shot`、`.tc-ref-list` / `.tc-ref-item`、`.tc-asset-grid`）补充 `flex-shrink: 0` / `min-height: 0` 保护，并修复 RefMod 长名称挤出删除按钮与 `@` 空态提示单行截断。

### 故事板全局音色参考与关闭前端后重连恢复
- **故事板模式全局音色参考（`<Audio 1..N>`）（[Issue #85](https://github.com/panxxpan/Tela-H3-Studio/issues/85)，感谢 [@jerryYuX](https://github.com/jerryYuX)）**：
  - 新手与专业模式的故事板全局参考区新增「+ 添加全局音色」按钮与音图混合拖拽上传，展示 `<Audio 1..N>` 紫标卡片并在逐镜提示词 `@` 补全中列出 `<Audio N>`，存在全局音频参考时自动匹配 `Ref2VA` 底座保持多镜音色一致。
- **单实例后台自动重连与无限画布节点状态恢复（[Issue #87](https://github.com/panxxpan/Tela-H3-Studio/issues/87)，感谢 [@lshilin447-art](https://github.com/lshilin447-art)）**：
  - `run_tela.py` 启动时优先探测 `17860..17889` 端口上已运行的 Tela Studio 实例（校验 `/api/integrity/status`），直接重连打开原端口工作台并恢复实时任务进度与日志，不再于 `17861` 另起空白实例。
  - 无限画布再次打开时自动调用 `resumeRunningNodes()`，对本地持久化仍为 `生成中 / 排队中` 的节点向 `/api/queue` 与 `/api/history` 核对并自动恢复实时轮询或回填已完成产物。

### 上游引擎兼容同步
- **最佳兼容引擎升级至 `sfumato-ai/tela v0.5.25`**：
  - 将 `BEST_TELA_VERSION` 同步至 `"0.5.25"`（适配 `cu134`/`cu128` 双构建、Spark + Spectral 分块音频修复、运行时热路径修复与 HuggingFace Hub 只读缓存回退）。

---

## v0.5.5（2026-12-18）

### Windows 长提示词 `WinError 206` 自动护栏与 Sidecar 处理
- **自动切换 `--metadata sidecar`（[Issue #80](https://github.com/panxxpan/Tela-H3-Studio/issues/80)，感谢 [@mytoop](https://github.com/mytoop)）**：
  - 在 Windows 下当提示词或分镜脚本较长、可能导致最终合成 MP4 时触发 FFmpeg 命令行超长报错（`WinError 206`）时，自动将 `--metadata embed` 切换为独立 `.json` 文件（`--metadata sidecar`），并完善中转/临时 sidecar 文件清理与多语言提示。

### 实验性无限画布增强与修复
- **浅色主题暗色表单与 AI 扩写状态暴露（[PR #79](https://github.com/panxxpan/Tela-H3-Studio/pull/79)、[PR #81](https://github.com/panxxpan/Tela-H3-Studio/pull/81)，感谢 [@Alice414](https://github.com/Alice414)）**：
  - 修复主工作台开启浅色主题时覆盖无限画布暗色表单控件样式的问题。
  - 暴露 `globalThis.__telaState` 运行时状态，修复无限画布 AI 扩写提示词读取状态异常。
- **作者署名徽章与禁止商用倒卖声明（[PR #83](https://github.com/panxxpan/Tela-H3-Studio/pull/83)，感谢 [@Alice414](https://github.com/Alice414)）**：
  - 为无限画布新增作者署名徽章与非商用提示（`Tela无限画布由抖音@筑梦空间 开发，禁止商用或倒卖！`）。
- **实验性无限画布独立补丁检查、校验更新与一键回滚（[PR #84](https://github.com/panxxpan/Tela-H3-Studio/pull/84)，感谢 [@Alice414](https://github.com/Alice414)）**：
  - 新增实验性无限画布独立补丁检查、SHA-256 校验更新、自动备份与一键回滚；Studio 侧加固为严格限定写入 `studio/static/canvas/`（跳过核心 `studio/static/js/modals/` 文件，强制校验 GitHub 官方 HTTPS 下载源并启用动态静态资源防缓存时间戳）。

### 舞台隐私折叠、宽幅 LoRA 下拉与文档同步
- **持久化收起状态与视口贴合宽幅单行 LoRA 下拉（[Issue #77](https://github.com/panxxpan/Tela-H3-Studio/issues/77)，感谢 [@244972866](https://github.com/244972866)）**：
  - 为舞台预览区与最近作品画廊新增持久化收起/展开开关（自动记忆并在下次启动时保持收起）。
  - 将可搜索 LoRA 下拉菜单升级为宽幅单行展示，并为浮层菜单增加视口边界自动贴合定位。
- **README 按钮文案同步（[Issue #78](https://github.com/panxxpan/Tela-H3-Studio/issues/78)，感谢 [@omnipotence0101](https://github.com/omnipotence0101)）**：
  - 将 `README.zh-CN.md` 中过时的 `「+ 追加更多 LoRA」` 修正为 `「+ 添加 LoRA」`。

---

## v0.5.4（2026-12-18）

### 全量适配 `sfumato-ai/tela v0.5.23–0.5.24` 引擎（`BEST_TELA_VERSION = "0.5.24"`）
- **Spectral 频谱轨迹缓存（`--spectral off|on|speed`）与 LiteCa 步缓存（`--step-cache liteca`）**：
  - 新增 Spectral 频谱轨迹预测缓存（`--spectral off|on|speed`），支持在 `v0.5.23` 上自动将 `speed` 降级为标准 `on`，并配套 L2/L3 采样器与上游功能互斥校验。
  - 新增 LiteCa 步缓存（`--step-cache liteca`，需 `v0.5.24+`），当总步数 `< 10` 或采样器不匹配时给出引擎自动旁路（bypass）提示。
- **Windows 内置 `codec_gazer` 动态解锁、`TaoMate-RefVSR` 2K 潜空间放大与可选 NVENC 编码**：
  - 通过 `tela doctor --json`（`media.codec_gazer`）动态探测并解锁 Windows 内置 `codec_gazer` 视频分析器，不再硬性拦截。
  - 新增原生 **TaoMate-RefVSR** 2K 潜空间放大器（`taomate_refvsr_upsampler.safetensors`）与配套 Ref2VA Adapter LoRA（`taomate_refvsr_adapter.safetensors`），支持 1~2 步 `--latent-upscaler-steps` 调控与 L0/L1/L3 适配器检查。
  - 在「设置」新增 `tela v0.5.24+` 可选 NVENC 硬件视频编码参数（`--video-codec libx264|auto|h264_nvenc` 与 `--video-preset`）。

### Linux 支持（公测版）（[PR #9](https://github.com/panxxpan/Tela-H3-Studio/pull/9)，感谢 [@helloHub1212](https://github.com/helloHub1212)）
- **跨平台启动脚本、环境发现与 Windows + Linux 统一发布包**：
  - 新增 `启动Tela创作中台.sh` 与 `studio/bootstrap.sh`，支持自动探测 Python 3.9+、安装依赖至 `.deps/` 或 `.venv/`、多目录自动定位 Linux `tela` 二进制（`bin/tela`、`tela-linux-x86_64-*`、`PATH` 及 `TELA_ROOT` / `TELA_EXE`）并自动注入 `LD_LIBRARY_PATH`。
  - 适配 `/proc/meminfo` 系统内存读取、`zenity`/`kdialog`/`yad` 原生文件/目录选择器、`xdg-open` 打开文件夹、POSIX `no_window_flags` 子进程标记及 Linux/macOS 系统包管理器 FFmpeg 安装提示。
  - 升级 `tools/build_release.py` 与 `studio/core/integrity_guard.py`，实现 Windows + Linux 单一统一发布包构建，自动为 `.sh` 写入 `0o100755` 可执行权限并纳入 RSA-2048/SHA-256 完整性校验范围。

### 实验性无限画布（Beta）（[PR #69](https://github.com/panxxpan/Tela-H3-Studio/pull/69)，感谢 [@Alice414](https://github.com/Alice414)）
- **懒加载独立入口与媒体白名单安全导出（`studio/static/canvas/*`、`studio/routes/canvas_routes.py`、`docs/infinite-canvas.md`）**：
  - 顶栏右侧新增按需懒加载的 `∞ 无限画布 [实验]` 隔离入口与 Beta 测试提示横幅，不影响主舞台首屏加载与原有功能。
  - 新增 `/canvas/choose-export-location` 与 `/canvas/export-assets` 接口，严格校验路径边界，仅允许导出 `OUTPUT_DIR` / `UPLOAD_DIR` 内的合法媒体文件。

### 主舞台与作品画廊细节优化（[PR #73](https://github.com/panxxpan/Tela-H3-Studio/pull/73)，感谢 [@pokedo0](https://github.com/pokedo0)）
- **可折叠舞台提示词、双层紧凑参数网格与 SVG 收藏角标**：
  - 舞台顶部提示词支持折叠/展开并持久化状态。
  - 将舞台生成参数面板重构为双层紧凑网格，支持 `<wbr>` 优雅换行与耗时本地化展示。
  - 画廊卡片升级为 `19x19` 圆形 SVG 星标按钮及收藏数量角标。

### 社区修复与增强
- **多参合拍 FL2VA 底座与可选首尾帧锚点（[Issue #66](https://github.com/panxxpan/Tela-H3-Studio/issues/66)，感谢 [@Weller2018](https://github.com/Weller2018)）**：
  - 多参合拍模式支持搭配 FL2VA 底座并开放可折叠的首尾帧锚点输入区及一致性建议提示。
- **视频换人背景参考抗 `<Subject 2>` 隔离（[Issue #70](https://github.com/panxxpan/Tela-H3-Studio/issues/70)，感谢 [@yangbiaoliu](https://github.com/yangbiaoliu)）**：
  - 在换人 AI 看片写词与润色链路中隔离 `bg` 背景参考图角色，避免把背景图误识别为第二人物 `<Subject 2>`。
- **新增「不限制显存」预算档位（[Issue #71](https://github.com/panxxpan/Tela-H3-Studio/issues/71)，感谢 [@EclosionY](https://github.com/EclosionY)）**：
  - 在「设置」显存策略中新增「不限制显存（Unlimited）」档位，省略 `--vram-budget` 并跳过自动显存封顶限制。
- **换人 AI 看片写词偶数缩放与日志透显（[Issue #72](https://github.com/panxxpan/Tela-H3-Studio/issues/72)，感谢 [@kevinegf](https://github.com/kevinegf)）**：
  - 将看片写词抽帧格尺寸调整为偶数 `352x198` 并附加 `force_divisible_by=2`，同时在抽帧失败时透显 FFmpeg `stderr` 错误日志。
- **FFmpeg `-filter_complex_script` 规避 Win32 Error 206（[Issue #74](https://github.com/panxxpan/Tela-H3-Studio/issues/74)，感谢 [@mytoop](https://github.com/mytoop)）**：
  - 将长链 `filter_complex` 滤镜图写入临时脚本文件并通过 `-filter_complex_script` 传入 FFmpeg，避免 Windows 命令行长度溢出报错（Error 206）。

---

## v0.5.3（2026-12-16）

### 提示词 `@` 自动补全、全站布局加固与社区 PR/Issue 合入
- **提示词 `@` 自动补全全面修复与灯箱层级加固**：
  - 修复输入框处于聚焦态时点击选中 `<Picture N>` 无法写入的 Bug，提升 `.ref-pop`（`z-index: 115`）与图片灯箱（`z-index: 125`）弹窗层级。
  - 补齐「放大编写」弹窗（`#promptExpandModal`）与故事板逐镜卡片（`data-shot-idx`）的 `@` 引用联想，支持中文全角 `＠` 触发，并新增 `inpaint` 底图、`extend` 续写、`dub` 与换人场景标签说明。
- **长 LoRA 名称 Flex 溢出修复与全站布局加固**：
  - 修复附加/主 LoRA 选中超长文件名时挤压右侧强度输入框与删除按钮出界的问题，并全局加固 `.ss-wrap` 与 `.g2/.g3/.g4` 栅格容器防溢出。
- **生图全档位 `1MP–16MP` 分辨率阶梯 + 「原图比例 / 原图像素」跟随参考图（[PR #56](https://github.com/panxxpan/Tela-H3-Studio/pull/56)，感谢 [@fivemz](https://github.com/fivemz)）**：
  - 新增 `1mp` / `2mp` / `4mp` / `6mp` / `8mp` / `12mp` / `16mp`（共 42 档 32px 对齐）完整像素阶梯，并支持 `source` 跟随参考图原比例/原像素精确回缩输出（未传参考图时由 L1 门禁提示并可一键切回）。
- **混合底座与 `ref2v_turbo` 加速 LoRA 识别 & 内置 Turbo 模型 6 步直跑（[PR #63](https://github.com/panxxpan/Tela-H3-Studio/pull/63) / [Issue #61](https://github.com/panxxpan/Tela-H3-Studio/issues/61)、[Issue #64](https://github.com/panxxpan/Tela-H3-Studio/issues/64)，感谢 [@jqiris](https://github.com/jqiris)、[@kumo-31](https://github.com/kumo-31)）**：
  - 修复 `hybrid (fl2va+ref2va)` 混合底座在 `lora=auto` 时退回 25 步以及 `ref2v_turbo_8step` / `4step` 加速 LoRA 识别问题。
  - 放行自带 `Turbo` / `6step` / `4step` / `distill` 蒸馏底座在无外挂 LoRA 时按低步数直跑，不再被 L3 误拦。
- **超分原素材/成片对比与灯箱缩放、台词格式提示高亮、图生词语言对齐、步数耗时透显及模型管家高亮定位（[PR #54](https://github.com/panxxpan/Tela-H3-Studio/pull/54)、[#55](https://github.com/panxxpan/Tela-H3-Studio/pull/55)、[#57](https://github.com/panxxpan/Tela-H3-Studio/pull/57)、[#58](https://github.com/panxxpan/Tela-H3-Studio/pull/58)、[#59](https://github.com/panxxpan/Tela-H3-Studio/pull/59)，感谢 [@fivemz](https://github.com/fivemz)）**：
  - 高清超分舞台新增超分前原图与超分后成片并排/卷帘/透明度叠加对比，并为图片灯箱新增滚轮缩放、左键拖拽平移与双击 `1:1 / 2×` 切换。
  - 视频提示词区新增 `+ 台词` 模板插入、`(S1) says: <d>` 说话人台词高亮与未闭合/语种/字数实时提示。
  - 升级 H3-Image AI 写词/润色语言规则以对齐当前界面语言，在舞台与 `.meta.json` 透显实际步数与耗时，点击缺失依赖芯片可一键高亮定位并展开模型管家对应条目。

---

## v0.5.2（2026-12-16）

### 全量适配 `sfumato-ai/tela v0.5.22` 引擎（`BEST_TELA_VERSION = "0.5.22"`）
- **原生 FP16 视频 VAE 解码（`--quant vae-video-dec=fp16`）**：
  - 在专业视频与换人工作区新增 `--quant vae-video-dec=fp16` 原生零量化解码支持，配套独立 FP16 3D 视频 VAE 模型条目（`minimax_h3_video_vae_fp16.safetensors`，4.8 GB）及 L1/L3 就绪门禁校验。
- **`TAEH3` 神经网络实时预览与统一 `--preview` 模式**：
  - 新增 `TAEH3` 9.9 MB INT8 实时多帧预览解码器目录条目（`vae_approx/`）与统一 `--preview` 模式（`auto` / `taeh3_12` / `taeh3_24` / `linear` / `off`）；选择 `auto` 时优先探测本地 `TAEH3` 权重，未安装时自动回退至零显存 `linear` 预览以避免国内联网卡顿。
- **文本编码器量化选项与 `tela quantize` v2 混合精度参数**：
  - 新增 `--quant text=int4` 预编译 W4A8 护栏与 `--quant text=w4a16` CPU 重打包选项，并在模型管家本地量化工具适配 `tela quantize` v2 混合精度参数（`--av-lambda`、`--keep-int8-blocks`）。

### RSA-2048 + SHA-256 双层官方正版完整性与防倒卖保护
- **密码学防篡改校验与防倒卖机制（`studio/core/integrity_guard.py`、`studio/static/js/modals/anti-resale.js`）**：
  - 引入包含严格禁止商业倒卖条款的 `Source-Available Community License v1.1`。
  - 新增本地 SHA-256 + 原作者 RSA-2048 公钥签名双层校验、每次启动展示的原作者与防骗【仅退款】声明弹窗（顶栏「免费正版 · panxxpan」徽章）、逐任务执行前校验门禁（`403` 拦截）以及断网/篡改不可关闭锁定告警弹窗（支持联网连接 GitHub 官方重新核对）。

---

## v0.5.1（2026-12-15）

### 启动可靠性、ES 模块 MIME 加固与静态资源防缓存
- **Windows 注册表 `.js` MIME 纠偏与启动容错（`studio/app.py`、`studio/static/index.html`、`studio/static/js/*`）**：
  - 主动覆盖 Windows 注册表被污染的 `.js` `text/plain` 映射，确保 FastAPI 始终以标准 `application/javascript` 下发原生 ES 模块。
  - 新增 `studio/app.py` 直接运行 `sys.path` 兜底、旧版 Chromium 兼容 Polyfill（`Object.hasOwn` / `Array.prototype.at` / `String.prototype.replaceAll`）、静态资源 `?v=0.5.1` 防缓存参数、弹性弹窗容错（`openModal`）及 8 秒启动诊断看门狗。

### 显存与缩略图优化、自动关机、通知及社区 PR 合入
- **轻量 `/api/thumb` JPEG 缩略图缓存与舞台 `<video>` 解码器显存释放（[PR #50](https://github.com/panxxpan/Tela-H3-Studio/pull/50)，感谢 [@pokedo0](https://github.com/pokedo0)）**：
  - 画廊改用 `/api/thumb` 按需 JPEG 缩略图缓存与 `<img loading="lazy">`，杜绝列表页视频解码器堆积；切图/清屏时在保护画中画（PiP）的前提下释放舞台 `<video>` 解码显存并复用 DOM 节点。
- **队列完成后自动关机、统一桌面通知、0.1 MP 试片、作品收藏与舞台参数折叠面板（[PR #52](https://github.com/panxxpan/Tela-H3-Studio/pull/52)、[PR #51](https://github.com/panxxpan/Tela-H3-Studio/pull/51)，感谢 [@pokedo0](https://github.com/pokedo0)、[@chenyufei434-glitch](https://github.com/chenyufei434-glitch)）**：
  - 新增批量队列完成后自动关机控制器（`studio/services/auto_shutdown.py`）与顶部实时倒计时取消横幅；集成 Windows 原生 WinRT Toast 桌面通知与三音符完成提示音（`video_done.wav`，并发出 `<audio silent="true"/>` 防止系统提示音重叠）。
  - 新增 `0.1 MP (极速试片)` 视频草稿预设、作品画廊星标收藏与「★ 仅看收藏」筛选，以及舞台下方可折叠「生成参数」详情面板。
- **Kohya H3 LoRA 识别、ComfyUI 分组 TE 警告、扁平目录支持与可搜索 LoRA 下拉（[PR #47](https://github.com/panxxpan/Tela-H3-Studio/pull/47)、[PR #48](https://github.com/panxxpan/Tela-H3-Studio/pull/48)、[PR #49](https://github.com/panxxpan/Tela-H3-Studio/pull/49)，感谢 [@MarsSovereign](https://github.com/MarsSovereign)）**：
  - 兼容 Kohya 格式 H3 LoRA 自动识别，明确拦截并提示 ComfyUI 分组 `w4/w6`（`weight_s_rel`）文本编码器不支持情况，支持附加模型目录扁平存放 `.safetensors` 权重，升级 LoRA 下拉为可搜索选择器并修复小数输入（如 `0.`）被吞的问题。
- **视频换人 `<Picture 2..7>` 拖拽多图、逐图用途标签与 AI 写词输入项管理（[Issue #53](https://github.com/panxxpan/Tela-H3-Studio/issues/53)，感谢 [@Jimmy9511](https://github.com/Jimmy9511)）**：
  - 视频换人新增 `<Picture 2..7>` 拖拽多图批量上传、每张参考图独立用途标签（服装配饰/手持道具/背景环境/符号元素/角色补充/通用补充/自定义）与写词前输入项管理/场景补充说明。

---

## v0.5.0（2026-12-15）

### 全量适配 `sfumato-ai/tela v0.5.21` 内核（`BEST_TELA_VERSION = "0.5.21"`）
- **无损视频配音（`--dub`）与多帧音画无缝续写（`--extend`）**：
  - 视频工作区新增无损 `-c:v copy` 视频配音（`--dub`）与多帧音画无缝续写（`--extend [:frames][:at=idx][:no-audio][:soft]`）子模式，并配套完整的 L1/L3 能力校验与互斥拦截。
- **组合引导、精炼器主机内存驻留与可复现元数据**：
  - 支持基础 H3 组合引导（`--guidance` 与 `--slg`）、精炼器主机内存驻留（`--refiner-residency host`，LoRA 推理约省 1.5 GiB 显存）及可复现成片元数据策略（`--metadata embed|sidecar|none`）。
- **未剪枝 Comfy-Org 原版 H3 权重直连、诊断与安全路径中转**：
  - 通过加载期 rank-8 AdaLN 投影直接兼容未剪枝 Comfy-Org 原版 H3 权重（`minimax_h3_{fl2va,ref2va}_{bf16,int8_convrot}`），接入 `tela doctor --json` CUDA kernel-image 自检（`kernel_image_ok`），并为 `--dub`/`--extend`/`--from` 补齐 Windows 非 ASCII 安全路径中转。

### 全栈清晰分层架构重构（后端单向分层架构 & 前端零构建原生 ES Modules）
- **后端严格单向分层拆解（`studio/core`、`studio/catalog`、`studio/schemas`、`studio/runtime`、`studio/compilers`、`studio/services`、`studio/routes`）**：
  - 将 16,668 行的 `studio/app.py` 单体拆解为严格单向依赖的分层模块，并保留 199 行向后兼容的 `studio/app.py` 门面层。
  - 引入可组合 Pydantic Mixin、`DEPRECATED_FIELD_ALIASES` 旧字段迁移器与 `TASK_REGISTRY` 统一任务注册表。
- **前端零构建原生 ES Modules 拆解（`studio/static/index.html`、`studio/static/css/*`、`studio/static/js/*`）**：
  - 将 14,065 行的 HTML 单体拆解为 3,450 行 HTML 外壳 + 3 个模块化 CSS 样式表 + 11 个零构建原生 ES 模块（`core`、`components`、`workspaces`、`modals`）。
  - 引入 `StudioStore` 事务批处理、3 重防抖闭环 `BindingEngine`、按键分域 `AbortController` 预览取消、`<script type="importmap">` 映射以及 `/static/` `Cache-Control: no-cache`。
- **自更新器原子级清理（`studio/updater.py`）**：
  - 增强自更新器的原子级白名单清理能力，支持在升级与回滚过程中安全清理遗留孤儿文件与空目录。

---

## v0.4.15（2026-12-14）

### 社区 PR #42 并发高速下载器、画廊翻页与清除预览、故事板原始参考图、潜空间 Refine、设置关闭自动保存与提示词放大弹窗
- **4 路模型下载源路由与 HTTP 并发断点续传（[PR #42](https://github.com/panxxpan/Tela-H3-Studio/pull/42)，感谢 [@pokedo0](https://github.com/pokedo0)）**：
  - 合并社区 PR #42：新增「自动智能 / HF-Mirror / HuggingFace 官方 / ModelScope 魔搭」四路下载路由（模型管家与全局设置双向同步，持久化至 `studio_config.json`），加入纯标准库 8 并发 Range 断点续传下载器（`studio/fast_hf_downloader.py`）及同源单线程平滑回退，并补充 Singularity 官方 HF 源。
- **作品画廊翻页、舞台一键「清除预览」与品牌图标（[Issue #40](https://github.com/panxxpan/Tela-H3-Studio/issues/40)、[#38](https://github.com/panxxpan/Tela-H3-Studio/issues/38)，感谢 [@YN-WeiWei](https://github.com/YN-WeiWei)、[@34262315716](https://github.com/34262315716)）**：
  - 移除 `GET /api/gallery` 的 24/40 条硬上限（支持最高 500 条及 `page`/`page_size` 分页查询），前端画廊按标签独立每页 12 项分页浏览；四大舞台新增「清除预览」（暂停播放器并恢复初始空白占位框，绝不删除磁盘原片）；新增矢量图标 `studio/static/favicon.svg` 与 `/favicon.ico`。
- **兼容扫描 `unet` / `checkpoints`、补齐 Pillow 依赖与可见显存策略（[Issue #37](https://github.com/panxxpan/Tela-H3-Studio/issues/37)、[#35](https://github.com/panxxpan/Tela-H3-Studio/issues/35)、[#39](https://github.com/panxxpan/Tela-H3-Studio/issues/39)，感谢 [@34262315716](https://github.com/34262315716)、[@MarsSovereign](https://github.com/MarsSovereign)）**：
  - `scan_models_directory()` 同时递归扫描 ComfyUI `models/unet/` 与 `models/checkpoints/` 并按 `resolve()` 路径去重，对非 `diffusion_models/` 目录底模在 `resolve_model_cli_spec()` 自动输出绝对路径。
  - 在 `requirements.txt` 与 `studio/bootstrap.ps1` 增加 `pillow>=10.0.0` / `PIL` 自检并优化缺失依赖提示日志；新增 `_enrich_vram_plan_policy()` 在新手/专业显存状态条内直接显示生效的 `--vram-budget`、`--qkv-chunk`、`--preload-codecs`、`--gpu-limit` 与自动按阶段流式卸载策略。
- **故事板原始参考图、潜空间 Refine 二段步数估算与内置流派保留画布（[Issue #44](https://github.com/panxxpan/Tela-H3-Studio/issues/44)、[#41](https://github.com/panxxpan/Tela-H3-Studio/issues/41)、[#43](https://github.com/panxxpan/Tela-H3-Studio/issues/43)，感谢 [@MarsSovereign](https://github.com/MarsSovereign)、[@wanshengvip-svg](https://github.com/wanshengvip-svg)、[@pokedo0](https://github.com/pokedo0)）**：
  - 故事板（`--shots`）开放全局（`shotsRefs` → `--ref`）与单镜（`sh.ref[]`）原始参考图上传及删除卡片，自动切选 `ref2va` 底座并兼容 `v0.5.13+` 与首尾帧混用。
  - 解除 `v0.5.20+` 下 `--shots` 与 `--latent-upscaler` 联动限制；新增 `split` 与分窗滑窗（`--window-frames`）L3 互斥拦截与一键切换 `refine` 修复；短片非滑窗启用 `split` 时跳过 `single_pass_lock_wf`；`refine` 模式界面实时显示预计二段高分步数（`max(min(steps, 4), ceil(steps * denoise))`）。
  - 点击专业模式内置流派卡默认 `preserveCanvas: true` 保留画布比例/像素/时长，自定义保存配方仍按配方完整还原。
- **全局设置关闭自动保存、工作区参数持久化与提示词放大弹窗**：
  - 「全局设置」打开时录制配置快照，点 `×` / 遮罩 / `Esc` 关闭如有修改自动调用 `saveSettings()` 保存并生效（提供「放弃更改」按钮跳过保存）。
  - 自动持久化画幅、时长、二采、超分、流派与专业采样等常用工作区参数至浏览器 `localStorage`（绝不保存临时上传素材路径），支持设置内「恢复默认参数」。
  - 所有正向/负向提示词框及动态故事板逐镜卡片新增 `⤢ 放大` 弹窗编辑器（`#promptExpandModal`），支持实时字数/`||` 段数统计、`@` 引用联想、`Ctrl+Enter` 完成。

---

## v0.4.14（2026-12-13）

### 精确修复「5 秒参考视频生成变 4 秒」截短问题与全链路真随机种子
- **修复 5 秒参考视频截短为 4 秒（`studio/app.py`、`studio/static/index.html`）**：
  - 将 `SwapGenReq.start_sec`、MCP `run_swap` 及换人新手/专业 UI 默认「试片起始秒」由 `4.0` 统一改为 **`0`**，并在上传换人参考视频时对 `<= 5.5s` 自动归零、对更长视频自动钳制保证至少剩余 5 秒片源。
  - 将换人 `preview_5s` 的 FFmpeg 截取参数由 `-t 5.1`（产出 122–123 帧导致被 MiniMax-H3 的 `17k + 5` 网格向下截成 `107 帧 = 4.46s`）改为精确 `-frames:v 124 -t 5.18`。
  - 新增 `_calc_h3_tail_pad_frames()`、`_pad_video_tail_frames()` 与 `_trim_video_to_exact_frames()`：在视频换人（兼容不柔化与头部/全身柔化）和视频局部重绘 Inpaint（含视频底板与视频遮罩、保留非 24fps 原帧率）执行前自动对不足 `17k + 5` 的片段（如 `5.00s / 120 帧`）克隆尾帧临时补齐 `+4 帧` 至 `124 帧` 防引擎截断，渲染完成后原子裁回精确原帧数 `120 帧 (5.00s)` 并按真实探测时长写回 `.meta.json`。
- **全链路 OS CSPRNG 真随机种子（`studio/task_queue.py`、`studio/app.py`、`studio/static/index.html`、`locales/*.json`）**：
  - 移除视频换人新手/专业模式、`SwapGenReq` 与 MCP `run_swap` 中的硬编码固定种子 `1489`（统一默认 `-1` 随机），并统一界面文案 `随机种子 (-1随机)`。
  - 基于 Python `secrets`（操作系统 CSPRNG）重写连拍落种并在入队与全部四个 Worker（生图 / 视频 / 换人 / 独立超分，修复 SeedVR2 `-1` 时漏传 `:seed=` 且保证 RelayVSR 不传无效 `:seed=`）及故事板 `shots` 逐镜中落成互不重复的正整数种子；舞台信息栏与 `.meta.json` 展示实际 `seed`，同时 `params.seed` 保留原始 `-1` 确保复用参数不锁死。
- **验证覆盖**：
  - 完成 `SeedAndFiveSecondDurationFixTests`（含本机 FFmpeg 9.0.2 `120f → 124f → 120f` 与柔化滤镜实测）、150/150 项 Python 单元测试、16/16 项 Node UI 测试、0 缺失三语词库审计及 Chrome 无头截图验收。

---

## v0.4.13（2026-12-12）

### 全面适配 `sfumato-ai/tela v0.5.20`、独立 SelfLift 潜空间二采层（`3D-Conv v1` / `LMS v0.1`）与先二采后超分自动两段接力
- **上游 `tela v0.5.20` 能力全量对接（`studio/app.py`、`studio/model_registry.py`）**：
  - 版本同步为 **`STUDIO_VERSION = "0.4.13"`**、**`BEST_TELA_VERSION = "0.5.20"`**，自动识别并保留 `tela doctor --json` 能力矩阵（`relayvsr_x4`、`latent_upscaler`、`selflift`、`controlnet`、`dial`、`ref_match_max`、`ref_prompt_only`、`spark_reblock_reuse`、`turing_sm75`、`shots_upscaler_fixed`）。
  - 在 `v0.5.20+` 上放开 Turing（`sm_75`）显卡运行并严格将 `--quant attn=fp8` 门禁在 Ada+（`sm_89+`）；新增 **RelayVSR ×4**（专用 ×4 Flash VAE 头部校验）、**Fun ControlNet-Union v2**（`--controlnet` + `--control`、头部张量校验与 NVFP4/Remake/StepCache 互斥拦截）、**特征方向向量（`--dial`）** 多条挂载与 `:hold` 锁定、`--ref` 的 `:match` / `:max` / `:prompt` 修饰符、`--spark-reblock-reuse`、解除 `v0.5.20+` 故事板 `--shots --upscaler` 限制，并为全部新参数补齐 Windows 中文非 ASCII 路径临时中转。
- **独立 SelfLift 潜空间二采层与两段顺序接力执行链路**：
  - 拆分 **`H3 3D-Conv v1`**（`latent_upscaler_3d_conv`）与 **`H3 LMS v0.1`**（`latent_upscaler_lms_v01`）为独立的选型、下载包与本地扫描变体（二选一不可互串）。
  - 在专业模式视频生成（`05 → 06`）、视频换人（`04 → 05`）将**潜空间二采（SelfLift）**独立成严格位于像素超分前的默认关闭层级，并在新手模式视频/换人同步开放默认关闭下拉入口；支持按流派步数自动拆分 `S1+S2`（`4→3+1`、`6→4+2`、`8→6+2`、`15→10+5`、`25→17+8`），模式选项清晰标注为 `split（换模型二采）`、`refine（同模型二采）`、`upscale_only（纯放大）`。
  - 同时开启潜空间二采与像素超分时，编译与执行层自动拆分为**两段接力命令**（`阶段 1/2：一采 + 潜空间二采 → _stage2_tmp.mp4` 释放显存 → `阶段 2/2：-i _stage2_tmp.mp4 --upscaler` 像素超分 → 自动清理临时文件），并输出三段式分辨率预览与超 4K 提醒。
- **绑定提示优化、防误标红与控件收纳（`studio/static/index.html`、`locales/*.json`）**：
  - ControlNet 与 Dial 收纳在专业模式并默认关闭/折叠；开启二采时优先自动选用本机已安装的二采权重，并在选择框下方实时显示已绑定的 `.safetensors` 文件名、体积与精度（提示 `.pth` 不支持）；精准收敛 `applyFieldHighlights()`，缺模型不再连累 `S1 / S2` 框变红。
  - 完成 `test_v0520_adaptation.py`、`test_v051_features.py`、`test_i18n.py`、`i18n.test.cjs`、`audit_i18n.py` 与 Chrome 无头实机截图验收。

---

## v0.4.12（2026-12-12）

### 社区 PR（#31–#33）合并、附加模型目录（#34）、上传去重（#30）、自定义分辨率、侧边硬件浮窗与 H3-Image 写词指南
- **社区 PR 吸纳与全量冲突审计**：
  - **模型管家校准与目录操作分离（[PR #31](https://github.com/panxxpan/Tela-H3-Studio/pull/31)，感谢 [@98jinshanshan](https://github.com/98jinshanshan)）**：拆分模型校验「重新校准」与本地文件夹扫描/挂载动作，补充独立清空与三语词条。
  - **模式就绪状态条与下载结果明细（[PR #32](https://github.com/panxxpan/Tela-H3-Studio/pull/32)，感谢 [@98jinshanshan](https://github.com/98jinshanshan)）**：在「开始运行 / 加入队列」上方实时展示当前模式的主模型/编码器/VAE 就绪状态与下载校验摘要，并配套 `tests/test_model_readiness.py` 单元测试。
  - **换人舞台「洋葱皮叠加对比（Onion Skin）」（[PR #33](https://github.com/panxxpan/Tela-H3-Studio/pull/33)，感谢 [@wangqianreally](https://github.com/wangqianreally)）**：新增双透明度滑杆与同步播放控制的叠层对比模式，统一换行符与三语词典并完成功能无冲突审计。
- **多目录附加模型扫描（[Issue #34](https://github.com/panxxpan/Tela-H3-Studio/issues/34)，感谢 [@jerryYuX](https://github.com/jerryYuX)）**：
  - 在「设置」与「模型管家」新增可配置的多路径 `extra_model_dirs` 列表，支持跨盘符/外接目录只读发现模型权重，零复制且不写入额外硬链接。
- **上传内容去重与冗余存储清理（[Issue #30](https://github.com/panxxpan/Tela-H3-Studio/issues/30)，感谢 [@chenfanjey](https://github.com/chenfanjey)）**：
  - 为 `uploads/` 引入基于 SHA-256 内容哈希的自动去重、存储占用体检接口及安全孤儿文件清理（自动跳过排队任务与历史记录在用文件）。
- **视频 / 换人 / 生图自定义分辨率（`W × H`）**：
  - 全三大工作台支持 `custom` 32px 对齐自定义宽高输入、一键 `⇄` 横竖屏对调、实时 MP 显示、L3 超限预警、MCP 工具参数透传及 `.meta.json` 参数复用回填。
- **UI 布局重构与社区中台工作流吸纳** *（部分灵感与特性吸纳自微信群友魔改中台贡献）*：
  - 基于三栏对称 CSS Grid 永久锁定 `.task-tabs` 正中位置，`ResizeObserver` 同步顶栏与导轨粘性高度；彻底消除 `.p-rail` 在中英文下的横向滚动条；为专业管线展开卡片新增明/暗双主题渐变标题底纹与当前块高亮。
  - 新增主界面右侧可吸附折叠的 **100% 彩色进度条硬件监控浮窗（`#hwDock`）**（GPU / VRAM / CPU / RAM 四条负载热色条与 `localStorage` 记忆）。
  - 集成任务完成日志自动折叠、换人 **AI 看片写词（`/api/swap/watch-prompt`）**、视频硬切检测（`检测切镜`，`/api/video/detect-cuts`）及超清生图 **Reinhard 色彩迁移（`色彩迁移`）**。
- **MiniMax H3 提示词参考手册、H3-Image-PE 生图扩写与子模式智能模板**：
  - 在顶栏（`#btnPromptGuideTop`）与各模式卡片新增纯文本可折叠 **MiniMax H3 提示词编写参考手册（`#promptGuideModal`）**，支持按所在页签自动展开对应章节，并新增 **第七章：超清生图（H3-Image）静帧提示词与局部重绘规范**。
  - 升级 `mode="image"` AI 写词/扩写提示词（`_build_h3_image_system_prompt`），遵循 **MiniMax-H3-Image-PE** 静帧规范（与 H3 视频技能严格隔离，覆盖纯文生、`<Picture 1..9>` 多图合拍、局部重绘与 `--facefix`）。
  - 升级 `fillImgTemplate()`、`fillVidTemplate()` 并在换人专家栏新增「结构模板」（`fillSwapTemplate()`）按子模式与引擎输出对应模板，同时清理重复 JS 函数定义。

---

## v0.4.11（2026-12-11）

### 官方 H3 写词 Skill、GBK↔UTF-8 修复、21:9 画幅、无限多 LoRA、故事板拆镜/重抽、调度器预设与日志自动滚动修复
- **随项目内置官方 MiniMax-H3 写词规范 Skill（[Issue #25](https://github.com/panxxpan/Tela-H3-Studio/issues/25)）**：
  - 新增 `studio/skills/h3-prompt-writing/`（`SKILL.md`、`references/base-en.txt`、`references/ref-en.txt`），严格基于 `Path(__file__).resolve().parent` 加载，不依赖用户目录或运行时外链下载。
  - 新增统一写词路由、Prompt 构建与校验模块 `studio/h3_prompt_skill.py`，由 `/api/ai-write-prompt` 与 `/api/polish-prompt` 共用：
    - `T2VA / I2VA / FL2VA / L2VA`（含 FL2VA 按图数与 `frame_role` 动态识别）仅注入 `base-en.txt`；`video_multiref` 与 `swap + h3_6section` 仅注入 `ref-en.txt`；`H3-Image`、`viggle_edit`、精简换人及「AI 识别」严格不加载 H3 视频 Skill。
    - 统一设置 `max_tokens=3000`，对字段顺序、首尾帧对齐行、禁止 Markdown 代码块与 `||` 分窗数量执行严格校验，首次不合格自动带错误详情重试 1 次；重试仍不合格则在返回值 `h3_validation` 与前端 Toast 明确提示。
    - 任一 Skill 文件缺失/为空/编码损坏时直接返回 HTTP 500 明确报错，绝不静默降级；响应返回 `skill_id`、`h3_input_mode`、`h3_guide`、`h3_validation` 便于排障。
- **中文 Windows GBK（CP936）↔ UTF-8 全链路兼容修复（[Issue #27](https://github.com/panxxpan/Tela-H3-Studio/issues/27)）**：
  - 在 `启动Tela创作中台.bat`、`studio/bootstrap.ps1`、`run_tela.py`、`studio/updater.py` 与 `studio/app.py` 全链路强制启用 `chcp 65001`、`PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8` 与 UTF-8 标准流。
  - 为用户配置/配方/提示词读取及 `studio/mcp_server.py` 防火墙命令输出补齐 UTF-8 → GB18030 安全解码。
  - 对所有含中文/非 ASCII 字符的 CLI 路径（`--ref`、`--first-frame`、`--last-frame`、`--mask`、`--audio`、`--canvas`、`-i` 等）自动做纯 ASCII 临时中转，并对故事板 `@shots` JSON 启用 `ensure_ascii=True` + 纯 ASCII UTF-8 `@file` 提示词落盘，彻底规避 `tela <= v0.5.18` 在中文 Windows 下的 CP936 编码崩溃。
  - 最佳兼容引擎同步至 **`tela v0.5.19`**，并在失败日志分析中新增 GBK/UTF-8 编码错误定位提示。
- **21:9 超宽电影画幅支持（[PR #28](https://github.com/panxxpan/Tela-H3-Studio/pull/28)）**：
  - 为视频生成 / 换人全 8 档像素（`0.38`–`2.0MP`）与超清生图 3 档（`4mp`/`8mp`/`16mp`）补齐 32 倍数对齐的 `21:9` 分辨率表、素材比例自动识别（`ratio >= 2.05`）、MCP 工具说明与三语界面选项，感谢 **[@pokedo0](https://github.com/pokedo0)**。
- **无限叠串多 LoRA 支持（[Issue #23](https://github.com/panxxpan/Tela-H3-Studio/issues/23)）**：
  - 新增 `_normalize_extra_loras()` 与多 `--lora file:strength` 连续透传，支持视频、换人与生图三大工作台动态追加任意数量 LoRA（独立权重与 `auto`/`branch`/`fold`/`ref` 模式），兼容已有 `lora2` 字段并新增多加速 LoRA 叠串 L3 防呆提示。
- **故事板逐镜抽卡、尾帧串联、自动拆镜与无损拼接（[Issue #13](https://github.com/panxxpan/Tela-H3-Studio/issues/13)）**：
  - 支持在故事板卡片直接触发**单抽本镜 / 重抽本镜**、一键提取上一镜尾帧接入当前镜首帧，并展示逐镜已出片状态。
  - 新增 `_split_storyboard_video_by_shots()`（由 `shots_split_export` 控制）按 24fps 累计帧边界将整条故事板成片自动拆分为独立单镜 `.mp4` 与 `.meta.json`；新增 `POST /api/storyboard/concat` 一键流拷贝拼接（不兼容时自动平滑重编码兜底）。
- **调度器预设、`--knots` 生成、专家模式持久化、配方全保真与子模式引导（[Issue #26](https://github.com/panxxpan/Tela-H3-Studio/issues/26)）**：
  - 新增 `generate_scheduler_knots()` 与前端 `computeSchedulerKnots()`，支持 `linear`、`simple`、`sgm_uniform`、`karras`、`beta` 五种预设一键生成严格递减 `--knots`（同时保留手动微调 Custom Knots）。
  - 通过 `/api/settings` 持久化保存「自由实验模式（`expert_override_default`）」，修复自定义配方（`applyRecipe` / `saveCurrentAsRecipe`）完整还原底层模型、定量与 LoRA 模式、`extra_loras`、`steps` 与 `scheduler_preset`，并在视频子模式区增加一行场景选择引导。
- **实时日志自动滚动修复与发布包完整性加固**：
  - 通过 `overflow-anchor: none`、上翻自动暂停跟踪（`logAutoScroll`）+「↓ 跳到底部」悬浮按钮、`requestAnimationFrame` 展开/跨弹窗挂载重对齐及 2,000 行 DOM 上限（`MAX_TERM_LINES`），彻底解决长任务日志停滞与回看跳回底部的问题。
  - `tools/build_release.py` 构建后自动调用 `studio.updater.validate_update_archive()` 作为强门禁（并新增 `--verify <zip>` 校验参数），杜绝 `studio_config.json` 或 `__pycache__` 混入发布包，并对 H3 写词 Skill 四件套实施原子完整性校验。

---

## v0.4.9（2026-12-10）

### 自定义时长修复与 Studio ↔ `tela` 全链路深度审计
- **视频自定义时长（`durCustomMode`）修复**：
  - 引入显式 `durCustomMode` 状态标志与 `syncVidField('seconds', ..., { keepCustom: true })`，彻底修复选择「自定义秒数」后输入过程（含清空重输、偶合预设秒数或含小数输入）触发下拉框自动回弹并隐藏输入框的 Bug。
- **核心 CLI 编译与路径解析对齐**：
  - **局部重绘（Inpaint）`--frames` 自动对齐底图时长**：上传 `--canvas` 底板视频后自动按画布真实帧数对齐 `17k+5` / `4k+1` 网格，不再退回默认 5 秒。
  - **ComfyUI 回退模型库与环境透传**：在 `render`、`quantize`、`refmod` 子进程统一保留 `TELA_MODELS`，存在外部 ComfyUI 共享目录时省略 `--models` 以免遮蔽多目录发现；显式输出 `--cuda-graph auto` 对齐 UI 默认值。
  - **VAE 与文本编码器精度解析**：强制 `--video-vae-decode` 先于 `--quant vae-video-dec=...` 输出避免路径被覆盖；新增 `_resolve_auto_text_encoder_cli` 修正全局 `text_quant` 与兼容项 `text_int4` 解析优先级；文本编码器改为全键扫描区分 BF16 与 INT8 权重；`_worker_build_refmod()` 补齐显存/内存预算与配置对齐。
- **独立超分、故事板、换人与设置加固**：
  - **独立超分全链路打通与面板净化**：统一 `task_queue.py`、`mcp_server.py` 与历史记录/画廊的 `output_path` 传递与尾帧续拍支持；对齐 SeedVR2 默认修饰参数（`overlap=2`、`tile-overlap=64`、`noise=1.0`，且 `0` 值不再被吞掉）与 F32 权重 `quant=bf16` 支持；优化独立超分 Preflight 弹窗仅展示超分专属标签。
  - **故事板与换人护栏**：完整保留逐镜 `frames` / `seed` / `cfg` / `lora` / `sampler` / `steps` / `knots` / `shift` / `ref`，规范化标量 `--shift`（`X → X/3`）并校验 `steps >= 1`、补齐逐镜 `refmod` 状态重置；按 `17k+5` 校验 `--pins` 并拦截分窗与 `keyframe-until`/`--ref-mask` 互斥；支持子目录 CodecOPSD 识别与严格 `pcrg[:drop[:sigma]]` 范围校验；清理多参音频后缀及换人模糊失败残留临时文件。
  - **设置与多卡切换稳定性**：修复多卡切换失败时下拉框回滚失效的问题；对非显存/内存编辑的设置保存自动安全钳位过期自定义上限；将 MCP `submit_video` `seconds` 上限对齐至 `600` 秒并补全热更新核心文件清单。

---

## v0.4.8（2026-12-10）

### 管线级串联超分体验升级与防重叠加护栏
- **视频生成 / 换人 / 生图独立超分管线步骤（保留独立「高清超分」页签）**：
  - 将生成后直出超分（`--upscaler`）从折叠角落提升至专业模式独立管线步骤与顶部进度轨（视频生成 **`05 高清超分` `#pv-5`**、视频换人 **`04 高清超分` `#ps-4`**、超清生图 **`04 高清超分` `#pi-4`**）。
  - 提供一键直出开关（引擎原生 Hard Deload 自动清显存接力）、实时输出像素胶囊（如 `RelayVSR 2× → 2624x1472`）及分引擎精细调参（**RelayVSR** `detail` 锐度细节与 `interval` 关键帧间隔；**SeedVR2** `color-fix` 色彩校准与 `tile` 空间分块）。
  - 新手模式同步新增直出超分实际分辨率胶囊，并与专业模式、历史参数回填（`applyMetaParamsToWorkspace`）和冲突一键修复（`applyFixPatch`）双向互通。
  - 保留顶部独立「高清超分」页签与舞台/画廊「→ 2× 超分」按钮，方便先 1× 抽卡再精修或处理外部素材。
- **多镜故事板防连乘护栏与成片真实分辨率元数据**：
  - 修复多镜故事板（`--shots`）搭配 `--upscaler` 时引擎逐镜迭代写回尺寸导致 `2×→4×→8×` 连续放大翻车的问题，新增 L3 阻断检测 `shots_chained_upscaler_compound`。
  - 在 `ImageGenReq`、`VideoGenReq`、`SwapGenReq` 补齐 `upscaler_interval` 参数，并在生成后通过 `_resolve_actual_output_size()` 向 `.meta.json` 写入真实放大尺寸 `size` 与 `base_size`。

---

## v0.4.7（2026-12-10）

### 上游引擎同步更新（跟进 `sfumato-ai/tela` `main` — RelayVSR 与 SeedVR2）
- **原生 `--upscaler` 高清超分适配（RelayVSR & SeedVR2）**：
  - 对接上游 `sfumato-ai/tela` `main` 分支（`v0.5.18`，ABI v5），在后端（`studio/app.py`、`studio/model_registry.py`）与前端（`studio/static/index.html`）全面支持 **RelayVSR**（图像 / 视频时序 2× 超分）与 **SeedVR2**（3B / 7B 扩散模型超分）。
  - 新增独立「**高清超分**」工作区页签（`#tab-upscale`），支持直接对已有图片和视频执行 `-i <path> --upscaler ...` 独立放大（不冗余注入 `--checkpoint` / `--prompt`，完整保留原帧率与原音轨），并在舞台预览区与历史卡片加入一键「→ 2× 超分」按钮。
  - 在视频生成、视频换人、超清生图面板新增可选后置**串联 `--upscaler`** 开关，生完即自动超分。
  - 「模型管家」新增 RelayVSR / SeedVR2（3B / 7B + VAE）下载组合与文件头检查；加固 `_build_upscaler_cli_spec()`：按匹配模型精确文件名或路径传参（包含 `relayvsr_x2_int8_convrot.safetensors` 兼容，彻底规避 ComfyUI `diffusion_models\relayvsr\` 目录同名冲突），区分 SeedVR2 `3b` / `7b`，安全拼接含盘符的 `:vae=` 参数并对齐上游默认参数（`detail=1.0`、`interval=15`）。
- **新增 `res_2s` 采样器、`--ram-budget` / `--spill-dir` 与生图 `4:3` 比例**：
  - 采样器选项新增 `res_2s`，接入 `tela_caps` L0 版本门禁与新手预设防呆校验。
  - 「设置」面板新增系统内存预算（`--ram-budget`）与高速磁盘溢出目录（`--spill-dir`），生成参数预览与实际命令同步生效。
  - 生图尺寸映射表补充 `4:3` 画幅档位（`4MP / 8MP / 16MP`）并支持大小写无关档位识别。

### 设置页自定义显存修复与参考图完整缩略图
- **自定义显存限制与显存/内存防爆规划修复**：
  - 修复「设置 → 自定义显存上限 (GB)」缺少有限数值/上下界校验导致异常输入报错；在 `load_config()` 阶段规范化数值字段；修复切换多卡 `--device` 时覆盖未保存的设置表单输入；同步更新 `#mgrDirInput` 与保存 `#cfgMcpPort`；修复更新弹窗内切换设置页的路由逻辑。
  - 修复 `vram_policy="low_vram"` 与 `vram_budget_mode` 优先级倒挂、16GB 显卡选择「最高激进」反被隐式钳制为 `--vram-budget 12gb`、以及 32GB 内存主机在已装 4-bit 文本编码器时因传入未解析空值导致误报 `commit_tight` 并锁定单窗的问题。
- **参考图上传完整显示（不裁切）**：
  - 将 `.ref-chip img`、故事板分镜小图（`.drop.shot-mini-drop img`）和队列缩略图（`.td-thumb`）统一改为 `object-fit: contain`，完整展示竖图、横图、方图构图。

### 稳定性、CUDA 13、启动器与全量前端隐性 Bug 修复
- **启动器、端口探测与中文路径编码**：
  - 修复 `studio/bootstrap.ps1` 中零 Python 环境首次下载 `pip` 时未重定向标准输出导致 `$PyExe` 污染崩溃的问题。
  - 将 `run_tela.py` 与 `studio/app.py` 端口检测从 `connect_ex` 改为真实 `bind()` 探测，避免选中 Windows 保留/排除端口导致 Uvicorn 启动失败。
  - 修复中文系统控制台调用文件夹选择器 UTF-8 乱码、`tela doctor --json` 在中文 `models_dir` 下崩溃及中文用户名临时目录回退问题。
- **CUDA 13 与模型扫描**：
  - 修复 CUDA 13 pip 运行库目录（`nvidia/cu13/bin/x86_64`）扫描、CUDA 12/13 版本互相遮蔽误判、`refresh_windows_path()` 破坏已注入运行库/虚拟环境 `PATH`、以及子进程丢失用户自定义 `COMFYUI_MODELS` 的问题。
  - 修复子目录 RefMod 相对路径解析、中文文件名 RefMod 命名碰撞/路径穿越防护、损坏残缺文件遮蔽有效回退模型、`api_download_bundle` 与 `resolve_dwd_adapter` 忽略回退模型库、量化器路径穿越检查及 ComfyUI 工作流导入嵌套键名匹配问题。
- **管线、队列、MCP 与前端状态隔离**：
  - `/api/settings` 返回值统一脱敏 `llm_api_key` 与 `mcp_lan_token`；为配置文件/配方/提示词写入增加线程锁与唯一临时文件；保护回滚目标最旧备份不被提前清理；修复 MCP 绑定端口失败仍返回成功弹窗、UAC 防火墙取消误报成功，以及 MCP `list_history` 与队列状态 `"failed"` / `"canceled"` 对齐。
  - 修复 `TASKS.history` 无锁遍历异常、渲染期间后台触发 `run_tela_doctor()` 污染显存/内存快照、`_enqueue_render_batch` 原子超限预检、Video Inpaint 丢弃参考视频/音频参数、换人任务异常时清理临时 `*_orig_ref.mp4` 并提前校验纯音频 RefMod、故事板数值解析异常与首镜同步下丢失负向提示词问题。
  - 修复前端 `loadStatus()` 无刷新状态丢失、`_findSameFamilyLoraForRole('auto')`、RefMod `0` 强度与双模式同步、`buildTaskPayload()` 子模式与故事板形态隔离、`submitGeneration()` 前置门禁拦截、`startTaskWatch()` 暂停/接力状态守卫、`applyFixPatch()` 异步拆段与 `audio_mode` 同步、多参参考图 9 张上限与清空按钮、`applyMetaParamsToWorkspace()` 媒体全量回填、`extractLastFrameToVideo()` 宽高传参、`invalidateParsedComfy()` 状态失效及 `#thSelAll` / `#bSwapOptsRow` 界面一致性问题。

---

## v0.4.6（2026-12-10）

### 修复与优化
- **修复多条队列任务完成时右侧作品库（Gallery）与舞台不刷新问题**：
  - 在 `BatchQueueController` 中新增单调递增 `completion_seq` 与脱敏 `last_completed` 追踪，通过 `/api/status` 与去重 SSE `queue_event: "done"` 同步完成信号，避免队列线程 `<1ms` 连跑切下一条任务时前端轮询错过上一条完成结果。
  - 前端新增 `refreshGallerySafe()` 与 `syncGalleryForCompletedTask()`，每条中间任务完成时立即刷新右侧 Gallery、成片舞台与历史记录；即使队尾任务失败/取消也保证执行兜底刷新，且对每个失败队列项仅提示一次。
  - 加固 `submitGeneration()` 防重提交与 SSE 复用，完善 `toggleQueuePause()` 恢复监听与 `loadStatus()` 空闲队列恢复，并将 Gallery 卡片展示上限由 `12` 提升至 `24`。
- **修复多条队列结果未保存至 `outputs`、同秒重名冲突与非 ASCII 路径失败问题**：
  - 为 `tela.exe` 输出、故事板 `@shots` 与视频换人引导文件新增纯 ASCII 安全中转目录与任务级临时隔离（`_safe_tela_io_dir`、`_prepare_render_out_path`、`_finalize_render_out_path`），彻底解决 Windows 下含中文/非 ASCII 输出名或目录路径导致 `tela.exe` UTF-8 参数解析崩溃使结果无法落盘的问题。
  - 扩展 `resolve_out_path()` 在 `out_name` 留空回退 `auto_name` 时同样启用 `_1`/`_2` 递增防重名（并保持对 `hero.v2` 等非目标扩展名后缀的保留）。
  - 批量入队改用深拷贝（`req.model_copy(deep=True)`）防止队列共享列表串扰，队列繁忙时复用缓存 GPU `doctor` 探测结果避免显存探测冲突，并在续跑任务中保留 `latest_debug.log` 同批日志。

## v0.4.5（2026-12-09）

### 新增与升级
- **全面跟进 `tela v0.5.9–v0.5.18` 上游特性**：
  - **RTX 30 / 40 系运行 NVFP4-AWQ Qwen3-VL（`#164`，`tela >= 0.5.11`）**：同步在头文件识别、模型管家组包及 L0/L6 校验中解锁 RTX 30/40 系（`sm_86`/`sm_89`）运行 `text=nvfp4`（走 bf16-dequant），同时保留 `text=nvfp4a8` 为 RTX 50 系 Blackwell 专属。
  - **故事板单镜首尾帧与 `--ref` 混用解锁（`#163`，`tela >= 0.5.13`）**：当检测到 `tela >= 0.5.13` 时放行单镜内首尾帧与 `--ref` 并用，对旧版引擎仍维持严格门禁保护。
- **多参考图鼠标拖动排序（[Issue #22](https://github.com/panxxpan/Tela-H3-Studio/issues/22)）**：
  - 在超清生图参考区、视频多参素材区、换人追加参考图、RefMod 编译器素材清单统一接入轻量原生 HTML5 拖拽排序（`⋮⋮` 拖动手柄 + `↑`/`↓` 快捷键式微调按钮，内部 MIME 与桌面拖入上传完全隔离），实时重写 `<Picture 1..9>` 序号并刷新命令行预览。

### 修复与优化
- **修复故事板第一镜 Pika 后第 2 镜起退回 25 步原版的问题**：
  - 修正故事板模式二（RefMod）默认底座指向 `ref2va`，并在切换子模式或「尾帧 → 续拍首帧」时自动映射同流派 LoRA（如 `pika_ref2va` ↔ `pika_fl2va`）；新增「**后续镜头统一跟随第 1 镜采样设置**」（`shots_follow_first=True`）开关，统一将第 1 镜的 Pika 6步 / LoRA / CFG 锁定应用到后续全部镜头。
- **修复 RefMod 编译后无法删除的问题**：
  - 新增 `DELETE /api/refmods/{name}` 与 `POST /api/refmods/delete` 磁盘安全删除接口（带路径穿越校验与只读外部目录保护）；在各处 RefMod 控制栏与编译弹窗内提供直接删除入口及已编译模块列表，并修复导入 JSON 字符串型 `sh.refmod` 时无法删除或改权重的 bug。
- **社区反馈问题一并修复（#14 / #16 / #18 / #19 / #20 / #21 / #22）**：
  - **[Issue #19](https://github.com/panxxpan/Tela-H3-Studio/issues/19)**：全链路统一注入 `CUDA_DEVICE_ORDER=PCI_BUS_ID`，解决多卡环境 CUDA 序号与 `nvidia-smi` 不一致导致的选卡偏移。
  - **[Issue #18](https://github.com/panxxpan/Tela-H3-Studio/issues/18) & [Issue #21](https://github.com/panxxpan/Tela-H3-Studio/issues/21)**：抽取共用 PyPI 镜像回退函数（清华源 → 官方 PyPI）用于下载组件安装；模型下载在 HF-Mirror 失败后自动回退 `huggingface.co` 官方直连并给出 SSL/代理排查建议。
  - **[Issue #16](https://github.com/panxxpan/Tela-H3-Studio/issues/16)**：移除关联 ComfyUI 目录及设置保存后的 `flatten_subfolders_with_hardlinks()` 自动硬链接写盘，改为纯只读递归扫描子目录并将嵌套相对/绝对路径直接传给 `tela` 执行。
  - **[Issue #20](https://github.com/panxxpan/Tela-H3-Studio/issues/20)**：基于纯标准库解析上传图片尺寸与 EXIF 竖屏旋转信息，传图及作品投喂后自动匹配对应视频画面比例；移除 `.drop-thumb` 与 `.gal-th` 强制横屏裁切，按竖屏/方形/横屏完整自适应预览。
  - **[Issue #14](https://github.com/panxxpan/Tela-H3-Studio/issues/14)**：模型管家将当前所选组合必需的底座/VAE/编码器/LoRA 置顶高亮（带「本组合必需」标签及 `分类/文件名` 目标路径），并在存在缺口时自动展开明细列表。

### 贡献者与致谢（Contributors）
衷心感谢各位社区开发者与用户在本版本中提供的问题定位、日志排查、功能建议与验收标准：
- **[@yishiqwq](https://github.com/yishiqwq)**（[Issue #18](https://github.com/panxxpan/Tela-H3-Studio/issues/18)、[#19](https://github.com/panxxpan/Tela-H3-Studio/issues/19)、[#20](https://github.com/panxxpan/Tela-H3-Studio/issues/20)）
- **[@vstone2024](https://github.com/vstone2024)**（[Issue #22](https://github.com/panxxpan/Tela-H3-Studio/issues/22)）
- **[@madisonTc](https://github.com/madisonTc)**（[Issue #21](https://github.com/panxxpan/Tela-H3-Studio/issues/21)）
- **[@eokoo](https://github.com/eokoo)**（[Issue #16](https://github.com/panxxpan/Tela-H3-Studio/issues/16)）
- **[@dj1394](https://github.com/dj1394)**（[Issue #14](https://github.com/panxxpan/Tela-H3-Studio/issues/14)）
- 同时感谢 **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)** 上游团队持续推进 `v0.5.9–v0.5.18` 引擎能力。

## v0.4.3（2026-12-08）

### 新增与升级
- **故事板双模式重构（`首尾帧 + 文字切镜` vs `场景多图打包 (RefMod)`）**：
  - 在新手与专业工作区统一将故事板拆分为互斥清晰的两种子模式（`state.video.shotsMode`：`frames` / `refmod`），彻底消除“一镜只能添两张图”的误解。
  - **模式一（`首尾帧 + 文字切镜`）**：保留顶部全局开场/收尾帧与每镜文字切镜框、`承接上一镜` 和单镜 `+ 首帧` / `+ 尾帧`，隐藏多余 RefMod 控件。
  - **模式二（`场景多图打包 (RefMod)`）**：隐藏首尾帧占位格子，在每张分镜卡内直接突出「**+ 选多张图做成 RefMod**」（支持点击多选与直接拖入多张图片），预填素材打开 RefMod 编译器并在编译完成后**自动挂入目标镜头**（同时顺带修复 `renderRefmodLists` 变量引用隐患并兼容导入旧版 `--shots` JSON）。
- **全面集成 `tela v0.5.2–v0.5.8 (ABI v5)`（`cu134` / `cu128`）**：
  - **CUDA 13.4 + L2 Cache Hints 支持**：升级 `check_cuda_runtime_details` 与 `_worker_fix_cublas`，原生兼容校验并自动补齐 CUDA 13（`cudart64_13.dll`、`cublasLt64_13.dll`）与 CUDA 12 运行库；解析 `tela doctor --json` ABI v5 中的 `build.cuda_toolkit` 与 `build.l2_hints`。
  - **9 种流匹配采样器 + 多步求解滑窗护栏**：全面接入 `res_multistep`（`v0.5.3+`）及 `euler_ancestral`、`dpmpp_2m`、`dpmpp_2m_sde`、`er_sde`、`dpmpp_3m_sde`（`v0.5.5+`），补全专业视频采样器选择、L0 版本门禁、ComfyUI `KSamplerSelect` 原生映射以及多步求解器在分窗下的 `--window-blend pin` 强校验。
  - **NVIDIA AnyFlow 2.0 与 FastH3 Omni 收录**：在 `MODEL_CATALOG` 收录 `anyflow2_h3_ref2va_33b_4step_bf16.safetensors`、`anyflow2_h3_t2va_33b_4step_bf16.safetensors` 与 `fasth3_omniref_8step_pruned_int8_convrot.safetensors`，新增对称 3×2 流派网格内的 **AnyFlow2 4步** 卡片，并扩展 LyCORIS LoKr（`.lokr_w1`/`.lokr_w2`）头文件识别。
  - **多路人声（`<Audio 1..16>`）、多视频滑窗、`:w<spec>`、`--pins none,0` 与 `3 GB` 预算下限**：`tela >= 0.5.5` 下放开 `multiref` 最多 16 路独立音频并自动避开 `--audio forced`、放行多视频 Context Window 分窗与 `:w<spec>` 按窗限域、支持 `--pins none,0` 跳过单图锁帧，`tela >= 0.5.7` 下设置自定义显存安全线放宽至 `3.0 GB`。

## v0.4.1（2026-12-07）

### 修复与优化
- **全时长（5s–120s+）多参考图防提示词/剧情重复修复**：
  - **根因定位**：当「5 张参考图 + 15–20s」等高负载场景叠加 `--vram-budget`（小显存默认预算或防爆流式自动触发）且未显式传入 `--window-frames` 时，`tela.exe` 会在内部静默开启 MultiDiffusion 分窗并打印 `using the full prompt for all N windows`，造成同一个提示词动作在多段内反复重演；超过 22 秒（30s–120s+）时若未写成多段 `||` 同样会重演或触碰时序与显存上限。
  - **修复（`≤22s`）**：新增 `estimate_tela_single_pass_gb` 与 `resolve_effective_vram_budget_gb` 对齐引擎阈值；在按块流式安全区间内为单段视频自动传入 `--window-frames <ceil_17k+5>` 锁定单窗直出（既保留 `--vram-budget` 流式卸载又彻底杜绝静默切窗，同时自动避开多视频/重绘/故事板）；显存确不足时撤下虚假绿灯并提示降分辨率或拆 `||`。
  - **修复（`>22s`，覆盖 30s–120s+）**：升级 `_detect_requested_window_beats` 与前端 `aiVideoPrompt`，超 22 秒自动按单窗 ≤8.7s（`recommend_long_video_beats`）规划递进式 `||` 分段；将无 `||` 的长视频与单窗超 22 秒的配置升级为前置 L4 拦截，支持「AI 按时长自动拆 || 分段」一键扩写；并在 `TaskManager.log` 中捕获引擎自动分窗警告实时提醒。
- **新手模式换人补齐「原片防残留柔化」**：在新手模式换人区补全 `原片防残留柔化` 下拉选择，并与专业模式（`syncSwapField`）、Viggle Remake 自动隐藏、AI 润色及历史作品复用完全同步。
- **修复全局拖放上传素材直接跳开浏览器问题（[Issue #12](https://github.com/panxxpan/Tela-H3-Studio/issues/12)）**：拦截全局 `dragenter` / `dragover` / `drop` 默认事件避免 Edge/Chrome 直接打开 `file://` 本地文件，并完成虚线上传框与文件类型校验绑定。感谢 **[@eokoo](https://github.com/eokoo)** 提交 Issue #12 反馈。

## v0.4.0 (2026-12-07)

- **全面接入 `tela v0.4.22–v0.5.1 (ABI v4)` 新特性与 L0–L6 防冲突门禁**：
  - **4-bit Qwen3-VL 文本编码器与本地量化**：在「模型管家」收录 `W4A8`（14.73 GB 全通用）与 Blackwell 专属 `NVFP4 AWQ`（15.69 GB），头文件校验同步放行并拦截非 50 系 NVFP4；「设置」新增文本编码精度开关（`auto / w4a8 / int4 / int8 / nvfp4a8`），「本机量化压制」新增 `text_encoders` 支持。
  - **Viggle Remake 轻量版与零散图 RefMod 直出**：新增 `INT4`（11.78 GB）与 `NVFP4`（12.83 GB）换人/编辑底座与对应一键下载组包，并支持挂载视觉 RefMod 后零角色图直跑（同时校验 `--pins` 帧号与原始图数量对应）。
  - **多视频参考（`<Video 1..16>`）、视频/静帧局部重绘 + `--facefix` 与 `--shots` 故事板**：视频区扩展 5 模式、生图区扩展 2 模式；视频重绘自动保留底板音轨并拦截超 16 路视频与分窗互斥；静帧局部重绘自动切回 `Ref2VA` + `Pika` 底座；长视频滑窗新增 `warmup` 无缝预热策略。
  - **RefMod 潜空间模块编译器与 ComfyUI 多目录复用**：新增 `POST /api/refmod` 可复用模块预编码弹窗、`refmods/*.safetensors` 扫描、`--gpu-limit` 算力温控档位、ABI v4 `doctor --json` 解析及 MCP 裸模块名安全透传。
- **升级最新完整版 FFmpeg 并自动写入 Windows 系统用户 `PATH`**：改用 `BtbN/FFmpeg-Builds` 最新 `win64-gpl` 完整静态版（校验 `ffmpeg` / `ffprobe` / `libx264` / `libx265` / `aac`），并在模型管家与设置页提供状态检测与一键下载写入 `HKCU\Environment\Path`（同步广播环境变量更新）。
- **暗色模式、分页式全局设置与繁體中文界面（[PR #11](https://github.com/panxxpan/Tela-H3-Studio/pull/11)）**：新增高对比深色 / 浅色 / 跟随系统三态主题系统与顶栏快捷切换图标（`tela.ui.theme`）；将全局设置弹窗精简归类为「模型与显存」「AI 与 FFmpeg」「MCP 与外观」「软件更新」四个分页标签；并合并 PR #11 新增**繁體中文**支持，补齐 `v0.4.0` 全量词典（`简体 | 繁體 | EN`）。
- **社区 Issue 与 PR 修复（[Issue #7](https://github.com/panxxpan/Tela-H3-Studio/issues/7)、[PR #10](https://github.com/panxxpan/Tela-H3-Studio/pull/10)、[PR #11](https://github.com/panxxpan/Tela-H3-Studio/pull/11)）**：修正 8 步 FL2VA 加速 LoRA 默认主文件名（`_v1.0_comfyui_bf16`）；4 处 LLM 对话补全接口支持推理模型 `max_completion_tokens` 与 `temperature` 受限回退；合并繁體中文多语言支持（`@BIGWOO`）。

---

## v0.3.9 (2026-12-06)

- **任务中心双列表（批量任务队列 + 持久化历史）、多策略连跑抽卡与自定义输出路径**：新增独立模块 `studio/task_queue.py` 与顶栏右侧滑出式「任务中心」抽屉，清晰拆分为**批量任务队列**（单 GPU 串行排单、上移/下移、暂停/恢复后续排队、停止当前、清空待跑、`+ 加入队列`、`×1~×10` 连跑配合**随机抽卡 / 递增种子 / 固定同种子**三种策略，以及安全清洗的 `out_name` 自定义子目录文件名与重名 `_1/_2` 顺延）和**历史任务列表**（原子落盘 `studio_task_history.json` 最多 500 条，支持筛选搜索、一键重跑、统一回填工作台修改与批量删除/清空）；系统维护任务与创作渲染严格互斥，`studio_task_history.json` 已加入 `.gitignore`、自动更新保护白名单与打包防泄漏检查。
- **一键「尾帧 → 续拍首帧」（[Issue #6](https://github.com/panxxpan/Tela-H3-Studio/issues/6)）**：新增 `POST /api/extract-last-frame`（严格限定 `outputs/videos` 与 `outputs/swaps` 目录，两级 FFmpeg `-sseof -1.0` + `reverse` 精准抽取严格最后一帧并存为纯 ASCII PNG），在视频舞台、换人对比舞台及历史任务视频行均提供快捷按钮，一键填入下一段视频的起始首帧图（兼容单图与 FL2VA 模式）。
- **默认关闭、强鉴权隔离的独立局域网 MCP 算力服务（`studio/mcp_server.py`）**：WebUI 始终锁死本机 `127.0.0.1`，在「设置」中按需开启独立端口（默认 `17890`，零新增三方依赖）的标准 MCP Streamable HTTP 服务（`POST /mcp` JSON-RPC 2.0），强制 256-bit Bearer Token 鉴权与不停服实时轮换、抗 DNS 重绑定 Host/Origin 校验（兼容 RFC1918 私网与 Tailscale `100.64.0.0/10`）、仅暴露 10 个受控算力工具（彻底禁用设置、API Key、更新、`extra_args` 与任意本地磁盘路径）、提供鉴权产物下载 `/artifacts/...`、按需单端口 `LocalSubnet` 防火墙放行按钮及一键复制 MCP 客户端接入配置 JSON。

---

## v0.3.8 (2026-12-06)

- **修复 Windows `\r\n` 吞日志与 Viggle Remake 运行无日志问题**：彻底修复 `TelaHudParser` 在 Windows 下因 `\r\n` 换行导致吞掉全部 `tela.exe` 普通日志并将 HUD 行清空的致命问题；新增去重阶段/步数里程碑日志（`[Tela] loading / encode / step / decode / done`）同步写入日志框与 `outputs/latest_debug.log`，收到实时状态条时自动展开日志面板（Viggle 加载模型与 6 步采样全程可见），并将 SSE 历史回放限制为最近 450 行避免挤掉 HUD 预览。
- **新增可折叠「提示词复用」面板（临时会话 + 永久收藏双层）**：在视频、换人/Viggle 编辑、超清生图的所有提示词框下方新增紧凑可折叠的「提示词复用」列表，支持点击内容或「填入」一键填充。写过、生成过或 AI 改写过的提示词自动暂存于本轮会话内存（标为「临时」，**未单独保存则下次启动自动清空**）；点击「+ 保存当前」或「保存」后写入 `studio_prompts.json` 永久保留（自动更新与打包白名单隔离保护）。
- **恢复「复制日志」、消除双收起按钮冲突并支持随时回看日志**：恢复任务横幅「复制日志」按钮（拉取 `/api/logs/full` 完整日志并带兼容剪贴板回退）；将易混淆的第二个「收起」更名为「关闭提示条」并修复报错自动展开时的按钮文字同步；在右侧舞台「打开输出目录」旁新增「运行日志」按钮，关闭横幅后仍可随时回看或复制上一次任务日志。
- **全面巡检与体验细节修复**：修复新手模式 Viggle 视频编辑 `@` 素材引用自动补全目标 ID 笔误（`bSwapEditPrompt`）、专业换人 `03` 摘要胶囊时长读取（`durMode`）、专业视频 `04` 摘要胶囊 Sigmas 步数显示、换人防冲突 `applyFixPatch()` 漏写 `steps`、`crf/seed/loraStr/startSec` 填 `0` 或清空的解析回退、画廊改为按 `swaps/videos/images` 分目录各保留最新 24 条（不再被单品类挤掉）、FL2VA 首尾帧新增「清除」按钮、作品回看「复用参数」补全全部核心字段、按 `Esc` 关闭已打开弹窗及异步按钮双语文案恢复。

---

## v0.3.7 (2026-12-06)

- **恢复日志区 24-bit 真彩色实时生成预览（HUD）**：前端完整恢复 `ansiToHtml()` 真彩色渲染器（修复 `v0.3.1` 改版误剥离 `▀` 半块像素 RGB 转义码导致预览变空白/纯色块的问题）与 `#hudStatusBar` 实时单行状态条，调整 `line-height: 1` 消除行缝，并在收到首帧预览时自动展开面板；后端升级为带虚拟屏幕缓冲区的 `TelaHudParser`，正确处理 `tela v0.4.x` 局部单行覆写序列（`\x1b[NA\r...\x1b[NB\r`）与整帧重绘，不再清空已渲染预览画面。
- **`@` 素材引用自动补全与参考图 Lightbox 预览**：在视频生成、视频换人、超清生图的新手/专业提示词框输入 `@` 即可弹出带缩略图的素材引用菜单（`<Picture N>` / `<Video 1>` / `<Audio 1>`），支持方向键筛选、`Enter/Tab` 插入与 `Esc` 取消；所有上传缩略图支持点击弹出全屏灯箱查看大图，并附角落「更换」快捷胶囊。
- **专业模式顶部横向管线条、卡片摘要胶囊折叠与分栏作品墙**：将左侧 `168px` 竖排管线栏改为吸顶横向「管线执行顺序」条，为右侧预览对比舞台释放更大宽度；01–04 卡片支持手风琴折叠且折叠态自动展示关键参数摘要胶囊（底模/流派、素材就绪态、分辨率/步数），提交缺必填项时自动展开定位；作品墙按当前页签（换人/视频/生图）过滤并采用安全 `data-*` 绑定。
- **主页更新精简与独立日志**：GitHub 主页 README 仅展示最新 3 条亮点，完整历史归档至 `CHANGELOG.md` 与 `CHANGELOG.zh-CN.md`。

---

## v0.3.6 (2026-12-06)

- **内置安全自动更新与一键回滚**：启动时异步检查 GitHub Releases 新版本（6 小时本地缓存，离线静默跳过，可在「设置」关闭），有新版时顶栏亮起 `↑ 新版本` 提示胶囊。点击「一键下载并更新重启」自动从 GitHub 下载（支持可选加速前缀）、强制校验官方 SHA-256 + 路径白名单 + Zip-Slip 防穿越、自动备份旧版（保留最近 3 版支持一键回滚），通过 `run_tela.py` 托管进程原子替换程序文件并同端口重启自动刷新，绝不触碰 `studio_config.json`、`bin/`、`presets/` 与 `outputs/`；检测到 `.git/` 仓库或有运行中任务时自动拦截保护。
- **最佳兼容 Tela 引擎提示**：点击顶栏版本号随时核对本机 `bin/tela.exe` 与最佳兼容 Tela 版本（`v0.4.23`，完整功能最低要求 `v0.4.21`）的兼容状态。
- **发版校验清单**：`tools/build_release.py` 发版自动生成 `SHA256SUMS.txt` 与 `update-manifest.json`。

---

## v0.3.5 (2026-12-06)

- **Viggle Remake 6 步换人与视频编辑（`tela >= 0.4.19`）**：换人页新增三段引擎切换（Ref2VA 经典换人 / Viggle 换人 6 步 / Viggle 视频编辑），新手/专业模式同步，支持 `--pins`、`--keyframe-until`、自动 `[guide, sheets]` 排序、`0.38 / 0.57 MP` 档位与 `0.28 MP` 引导提速、帧号范围校验及模型管家第 4 张 Viggle 功能卡。
- **DnA 参考缓存加速（`--ref-cache off | auto | dna`，`tela >= 0.4.9`）**：自动识别 Windows `codec_gazer=false` 并一键引导切换至 `--ref-cache auto`。
- **RTX 50 系 Blackwell 原生 NVFP4 注意力（`--quant attn=fp4`，`tela >= 0.4.11`）**：在专业模式视频与换人开放 `attn=fp4` 并配严格 L0 门禁。
- **无接缝羽化 Video VAE + `int8:bf16` + 4 文件核心包（`tela >= 0.4.16`）**：默认启用羽化 INT8 解码、新增 `int8:bf16`、强拦截已移除 `:tile` 参数，并将 `minimax_h3_video_vae_fp16.safetensors` 移至可选（直省 4.8 GB）。
- **Windows 中文文件名上传修复（[PR #3](https://github.com/panxxpan/Tela-H3-Studio/pull/3)）**：上传文件自动纯 ASCII 化落盘，避免 `ffprobe` / `tela` 路径解析报错。
- **引擎版本门禁与社区稳定性修复**：新增 `run_tela.py` 解决 ComfyUI 便携包 `python_embeded`（`._pth` 隔离模式）启动报错、刷新页面日志 SSE 重连与贴底滚动、任务总耗时、自动 LoRA 白名单防误挂风格 LoRA、`runtime_mixed` 隔离与空描述换人防退回提示词加固。

---

## v0.3.4 (2026-12-05)

- **完整中英双语界面（[PR #2](https://github.com/panxxpan/Tela-H3-Studio/pull/2)）**：顶栏一键切换中文/English 无需重启，配套 `tools/audit_i18n.py` 翻译审计与双语自动化测试。
- **多显卡设备选择（[Issue #1](https://github.com/panxxpan/Tela-H3-Studio/issues/1)）**：支持 `--device N` 切换与 `CUDA_VISIBLE_DEVICES` 对齐。
- **标准化打包与英文主页**：新增 `tools/build_release.py` 及英文主页文档与主界面截图。

---

## v0.3.3 (2026-12-04)

- **L0–L6 防冲突门禁与运行前体检**：实时参数冲突诊断、一键修复与渲染前体检弹窗。
- **单次整段直出与全系 6G–32G+ 按块流式安全线**：无 `||` 时默认整段直出避免剧情重复，设置页新增保守/推荐/激进/自定义 GB 显存安全线。

---

## v0.3.1 (2026-12-05)

- **新手/专业双模式工作台**：统一 6 格推理流派预设、对齐 `tela v0.4.7`、小数秒 `17k+5` 帧网格、真实物理+提交内存防爆评估、SVG `--knots` 编辑器与 ComfyUI JSON 配方导入。
