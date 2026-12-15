# Tela Studio Linux 重建与 V100 适配计划

## 仓库调查结论

- 当前仓库为 **Tela Studio v0.4.14 / 最佳兼容 tela v0.5.20**。Python/FastAPI、模型扫描、任务队列、SSE、路径拼接和更新器主体已使用 `pathlib`，Windows 专属逻辑大多有 `os.name == "nt"` 分支，不需要整体重写。
- 本机环境：Ubuntu 26.04、Python 3.14（另有 3.12）、3 × Tesla V100 32GB（sm_70）、驱动 580.196.07、CUDA 12.8、FFmpeg/ffprobe、约 126GB 内存。
- 自编译引擎 `/home/acproject/workspace/cpp_projects/tela/build/sm70/tela` 可执行，版本 `0.5.20 (abi v5)`，动态依赖能由 CUDA 12.8 满足，`doctor --json --device 0` 已识别 V100。
- 现有模型：
  - `P=/home/acproject/usb/comfyui/models/MiniMax-H3-INT8-CONVROT`：FL2VA/Ref2VA INT8、Qwen3-VL INT8、音频 VAE、LoRA。
  - `H=/home/acproject/usb/comfyui/models/MiniMax-H3`：包含 `tokenizer/`。
  - `V=/home/acproject/.cache/tela-v100/models/minimax_h3_video_vae_int8_convrot.safetensors`。
- 真正的阻断点：
  1. [studio/app.py](file:///home/acproject/workspace/python_projects/Tela-H3-Studio/studio/app.py#L151-L154) 只使用项目 `bin/tela`，不会发现用户的 `build/sm70/tela`。
  2. [studio/app.py](file:///home/acproject/workspace/python_projects/Tela-H3-Studio/studio/app.py#L1575-L1587) 最低只放行 sm_75，会把 V100 sm_70 硬拦截。
  3. [studio/app.py](file:///home/acproject/workspace/python_projects/Tela-H3-Studio/studio/app.py#L1305-L1321) 在非 Windows 直接返回空驱动信息，导致状态页无法正确显示 GPU/驱动。
  4. 扫描器只识别模型根下的 `diffusion_models/`、`text_encoders/`、`vae/`、`loras/` 等标准类别目录；现有权重是自定义扁平命名，直接把 `P` 设为模型根会识别不到核心模型。
  5. tela 还需要 `text_encoders/qwen2-tokenizer/vocab.json`，当前 tokenizer 位于 `H/tokenizer`，不在默认搜索位置。
  6. Linux 的“选择文件夹”按钮目前直接返回空路径；可保留手工输入，但接入本机已有的 `zenity` 更完整。
- Linux 不需要迁移的部分：GBK 解码兜底、Windows 非 ASCII 路径中转、Windows CUDA DLL 修复、PowerShell 防火墙/UAC；这些分支可继续仅在 Windows 生效。Linux 防火墙自动配置保留“仅 Windows 支持”的明确提示。

## 文件和模块

- [studio/app.py](file:///home/acproject/workspace/python_projects/Tela-H3-Studio/studio/app.py)：引擎路径发现、sm_70 门禁与提示、Linux 驱动检测、Linux 文件夹选择、必要的 FFmpeg 错误提示。
- [tests/test_v0520_adaptation.py](file:///home/acproject/workspace/python_projects/Tela-H3-Studio/tests/test_v0520_adaptation.py)：补充 sm_70 版本门禁回归测试。
- [tests/](file:///home/acproject/workspace/python_projects/Tela-H3-Studio/tests)：如引擎发现 helper 增加独立分支，补一个不依赖真实模型的单元测试。
- `start-linux.sh`（新增，仓库根目录）：创建 `.venv`、安装依赖、继承 `TELA_BIN/TELA_MODELS/TELA_CACHE/TELA_SPILL_DIR` 等环境变量并启动 `run_tela.py`。
- 本地运行状态（被 `.gitignore` 忽略，不提交密钥）：
  - `models/`：用软链接建立标准类别目录。
  - `studio_config.json`：指向上述模型索引、GPU 0、24GB 显存预算、64GB 内存预算和现有 spill 目录。
  - `.venv/`、`outputs/`：运行时生成。
- 不修改 tela C++ 源码，不复制或移动 USB 上的权重，不新增模型下载器、Linux 防火墙守护或新的前端设置页。

## 实施步骤

1. **引擎自动发现**
   - 保留显式配置最高优先级：`TELA_BIN`，兼容 `TELA_EXE`。
   - 然后使用 `TELA_ROOT/bin/tela`、项目 `bin/tela`、`PATH` 中的 `tela`，最后搜索 `~/workspace/cpp_projects/tela/build/*/tela` 和 `~/.local/bin/tela` 等少量常见位置，选择可执行文件。
   - 在 doctor/status 中返回实际 `tela_path`，便于确认使用的是哪个构建。
   - 保持测试对 `studio.app.TELA_EXE` 的 patch 方式不变。

2. **开放自编译 V100 sm_70**
   - 与现有 sm_75 策略一致：tela >= 0.5.20 时允许 sm_70；更老版本和 sm_61 及以下继续拒绝。
   - 对 `70 <= cc < 75` 增加非阻断提示：V100 需使用含 sm_70 的自编译构建，不能使用不含 Volta 机器码的官方/其他构建。
   - 继续禁止 NVFP4、FP4/FP8 等硬件不支持的量化/注意力选项；本次实测使用 INT8、`attn` 默认/自动、`spark off`、`cuda-graph off`。

3. **修复 Linux GPU 状态与目录选择**
   - `inspect_nvidia_driver()` 在 Linux 同样通过 `nvidia-smi`/doctor 获取 GPU、显存和驱动版本；驱动过低提示按平台说明。
   - `/api/pick-folder` 在 Linux 依次尝试 `zenity --file-selection --directory`、`kdialog --getexistingdirectory`；无图形会话或用户取消时返回空字符串，仍允许手工输入路径。
   - FFmpeg 保持使用系统 PATH；若 Linux 缺少 FFmpeg/ffprobe，给出安装提示，不调用 `winget`，不下载 Windows 压缩包。

4. **建立只读模型索引**
   - 在 `models/diffusion_models/`、`models/text_encoders/`、`models/vae/`、`models/loras/` 创建指向原文件的绝对路径软链接，并使用 Studio 已识别的标准文件名，例如：
     - FL2VA/Ref2VA INT8 checkpoint；
     - `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`；
     - 视频 VAE 指向 `V`，音频 VAE 指向 `P/MiniMax-H3-audio_vae.safetensors`；
     - FL2V turbo LoRA。
   - 将 `models/text_encoders/qwen2-tokenizer` 链接到 `H/tokenizer`。
   - 软链接已存在且指向正确位置时不重复创建；若目标是真实文件/目录则不覆盖。原始模型始终保留在原地，卸载 USB 后只需重新挂载即可。

5. **增加 Linux 启动入口并安装环境**
   - 新增简洁的 `start-linux.sh`：优先 `python3.12`，否则使用满足要求的 `python3`；创建 `.venv`，安装 `requirements.txt`（清华源失败后回退官方 PyPI），然后 `exec python run_tela.py`。
   - 用 Python 3.12 虚拟环境避开 Ubuntu 26.04 的 Python 3.14 兼容性风险。
   - 本地配置使用绝对路径；设置 `vram_budget_mode=custom`、`vram_budget_custom_gb=24`、`ram_budget_mode=custom`、`ram_budget_custom_gb=64`、`spill_dir=$TELA_CACHE/spill`、`gpu_device=0`。启动时保留用户的 `TELA_CACHE=/home/acproject/.cache/tela-v100`。

6. **按依赖顺序验证并修正实际阻断**
   - 先运行单元测试与模型扫描，再启动 FastAPI 服务，最后进行真实 tela 渲染。
   - 若实测暴露的是本计划未列出的 Linux 路径/参数问题，只修共同调用点的根因；若涉及 tela 引擎本身，则单独说明，不盲目修改上游 C++。

## 依赖与注意事项

- 启动前必须挂载 `/home/acproject/usb`；软链接不包含权重内容。
- V100 不支持 NVFP4/FP8，部分新内核路径可能只有 sm_75+ 实现；本次只承诺已验证的 INT8 FL2VA 基础链路，不承诺所有后期加速功能。
- `--device` 只选择一张 GPU；tela 不会把三张 V100 自动合并成一张显存。
- 32GB 显存依赖分块流式，USB 读取、页面交换和 32B 文本编码器加载可能较慢；保留 `TELA_SPILL_DIR` 到空间充足的本地磁盘。
- 不提交 `studio_config.json`，避免把本机路径、LLM Key 或 MCP Token 加入 Git。
- 现有 Windows 启动脚本和分支保持可用，不能因 Linux 改动改变其命令行参数顺序或编码中转行为。

## 验证

1. **静态与单元测试**
   - `python -m unittest discover -s tests -v`。
   - 如有 Node.js，运行 `node --test tests/i18n.test.cjs`。
   - 对修改过的 Python 文件做编译检查；确认新增 sm_70 测试通过且 sm_61 仍被拒绝。

2. **模型与 doctor**
   - Studio 扫描能看到 FL2VA/Ref2VA checkpoint、INT8 文本编码器、视频/音频 VAE、LoRA，核心就绪。
   - `/api/status` 显示实际引擎路径、V100 sm_70、驱动和显存；`cc_supported=true`。
   - 预览命令包含正确的 `--checkpoint`、`--text-encoder`、`--video-vae`、`--video-vae-decode`、`--audio-vae`、`--lora`、`--device 0`、预算和 `--spill-dir`，且不含 Windows 专属中转。

3. **真实引擎冒烟**
   - 先直接执行用户给出的 `320x320 / 1 帧 / 8 步 / cfg 1.0 / seed 42 / audio none / spark off / cuda-graph off` 命令，输出到 `/tmp/tela-release-test.png`（或 `.mp4`，以引擎实际输出为准）。
   - 检查退出码、输出文件和日志；若失败，保留首个真实错误并定位是模型名、tokenizer、VAE、sm_70 内核还是内存问题。

4. **Studio 全链路**
   - 后台启动服务并设置 `TELA_NO_BROWSER=1`，通过 HTTP 检查 `/api/status`、模型扫描和 `/api/preview-cmd`。
   - 用 Studio 允许的最小分辨率、最短时长和 8 步参数入队一次视频任务，确认 worker 能启动、日志/SSE 正常、任务结束后产物和 `.meta.json` 进入画廊。
   - 若第二次完整模型加载成本过高，至少用一个临时假引擎验证队列/命令/收尾流程，并明确区分“真实 tela 渲染已通过”和“Studio 端到端渲染未重复执行”，不把模拟结果说成真实出片。

## 风险与处理

- **官方 sm_70 支持不完整**：保留版本/架构提示和硬件量化门禁，以实际渲染结果为准；失败时记录具体不支持的内核，不通过强行放宽所有校验掩盖问题。
- **模型内部名称虽匹配但不被 Studio 识别**：依据 safetensors 头信息和 tela doctor 修正软链接/必要的 alt filename，而不是复制整份模型。
- **USB 路径或文件系统性能问题**：保留本地 spill/cache，先检查挂载与读取错误；不把临时文件写回 USB 模型目录。
- **Python 3.14 依赖兼容**：使用已安装的 Python 3.12 重建 `.venv`。
- **Linux 自动更新/防火墙/硬件监控差异**：更新器以现有测试覆盖；防火墙继续明确不支持自动配置；CPU 监控缺失不阻断渲染，不为此引入新依赖。
