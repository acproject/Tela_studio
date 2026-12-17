# Tela Studio v0.5.3

[![Language: English | 简体中文 | 繁體中文](https://img.shields.io/badge/Language-EN%20%7C%20%E7%AE%80%E4%BD%93%20%7C%20%E7%B9%81%E9%AB%94-blue)](#language-support--多语言支持)
[![Release: v0.5.3](https://img.shields.io/badge/Release-v0.5.3-2563EB)](https://github.com/panxxpan/Tela-H3-Studio/releases)
[![Engine: tela v0.5.22 / main](https://img.shields.io/badge/Best%20Engine-tela%20v0.5.22%20%2F%20main-10B981)](https://github.com/sfumato-ai/tela/releases)

**English** | [简体中文](./README.zh-CN.md) | [Changelog](./CHANGELOG.md)

Tela Studio is an unofficial local web workbench for [sfumato-ai/tela](https://github.com/sfumato-ai/tela). `tela` is a native C++/CUDA CLI engine for running MiniMax-H3 (Ref2VA, FL2VA, H3-Image, FastH3 Omni, AnyFlow 2.0) and Viggle Remake models locally. Tela Studio wraps it in a clean desktop UI with dedicated **Beginner Mode** and **Pro Mode** workspaces, **Light / Dark Theme** switching, **English / Simplified Chinese / Traditional Chinese**, and **Multi-GPU** selection.

![Tela Studio v0.4.3 Main Interface](./docs/screenshots/tela-studio-main.png)

> This repository contains only the interface layer (`studio/`, `启动Tela创作中台.bat`, localization assets, and tools). The `tela` engine, CUDA runtime libraries, and model weights are not bundled. This project is independent and not affiliated with Sfumato AI.

---

## Language Support / 多语言支持

**English, 简体中文, and 繁體中文** are built into both **Beginner** and **Pro** workspaces across **Character Swap, Video Generation, and High-Resolution Images**.

- Click **简体**, **繁體**, or **EN** in the top bar to switch instantly without restarting.
- Your preference is stored in the browser (`tela.ui.language`) and restored automatically on future visits.
- Switching languages affects presentation only — model identifiers, user prompts, CLI flags, and generation payloads stay 100% identical.
- See the [localization guide](./docs/I18N.md) for the i18n architecture, `tools/audit_i18n.py` maintenance workflow, and adding new languages.

## What's New in v0.5.3

- **Prompt `@` Autocomplete Overhaul & Lightbox Layering**:
  - Fixed active-focus `<Picture N>` insertion failures, elevated `.ref-pop` (`z-index: 115`) and lightbox (`z-index: 125`) stacking, added `@` completion to the Expand Prompt modal and Storyboard shot cards, and added full-width `＠` trigger support plus `inpaint` / `extend` / `dub` / Swap context labels.
- **Long LoRA Name Flex Overflow Fix & Global Grid Hardening**:
  - Fixed extra/main LoRA selectors with long filenames squeezing strength inputs and delete buttons out of bounds, and hardened `.ss-wrap` and `.g2/.g3/.g4` grids against horizontal overflow.
- **`1MP–16MP` Image Ladder + Source Aspect / Pixels Follow-Reference ([PR #56](https://github.com/panxxpan/Tela-H3-Studio/pull/56), thanks [@fivemz](https://github.com/fivemz))**:
  - Added full `1mp` / `2mp` / `4mp` / `6mp` / `8mp` / `12mp` / `16mp` presets (42 32px-aligned tiers) plus `source` aspect/pixel matching with exact output downscaling to the reference dimensions.
- **Hybrid Base & `ref2v_turbo` LoRA Detection + Built-in Turbo 6-Step Direct Run ([PR #63](https://github.com/panxxpan/Tela-H3-Studio/pull/63) / [Issue #61](https://github.com/panxxpan/Tela-H3-Studio/issues/61), [Issue #64](https://github.com/panxxpan/Tela-H3-Studio/issues/64), thanks [@jqiris](https://github.com/jqiris), [@kumo-31](https://github.com/kumo-31))**:
  - Fixed `hybrid (fl2va+ref2va)` checkpoints with `lora=auto` falling back to 25 steps and `ref2v_turbo_8step/4step` detection, and allowed built-in Turbo/6step/4step/distill checkpoints to run low-step passes without an external LoRA.
- **Upscale Source/Result Compare & Lightbox Zoom, Dialogue Syntax Highlighting, Image Caption Language Sync, Steps/Elapsed Readout & Model Manager Highlight ([PR #54](https://github.com/panxxpan/Tela-H3-Studio/pull/54), [#55](https://github.com/panxxpan/Tela-H3-Studio/pull/55), [#57](https://github.com/panxxpan/Tela-H3-Studio/pull/57), [#58](https://github.com/panxxpan/Tela-H3-Studio/pull/58), [#59](https://github.com/panxxpan/Tela-H3-Studio/pull/59), thanks [@fivemz](https://github.com/fivemz))**:
  - Added Side-by-Side / Curtain / Onion-Skin upscale comparison and scroll/drag/double-click lightbox zoom, `+ Dialogue` template & `(S1) says: <d>` syntax highlighting, UI-aligned H3-Image captioning language, stage steps/elapsed metrics, and click-to-highlight missing dependencies in Model Manager.

### Earlier in v0.5.2

- **Full `sfumato-ai/tela v0.5.22` Engine Adaptation (`BEST_TELA_VERSION = "0.5.22"`)**:
  - Added native FP16 Video VAE decoding (`--quant vae-video-dec=fp16`) with standalone FP16 VAE catalog entry & readiness checks.
  - Added the `TAEH3` 9.9 MB INT8 neural live preview decoder catalog entry (`vae_approx/`) and unified `--preview` modes (`auto` / `taeh3_12` / `taeh3_24` / `linear` / `off`), where `auto` probes local `TAEH3` weights first to avoid domestic network stalls.
  - Added `--quant text=int4` prebuilt W4A8 compatibility guard, `--quant text=w4a16` CPU repack option, and `tela quantize` v2 mixed-precision flags (`--av-lambda`, `--keep-int8-blocks`).
- **Dual-Layer RSA-2048 + SHA-256 Official Integrity & Anti-Resale Guard**:
  - Added `studio/core/integrity_guard.py` and `Source-Available Community License v1.1` strict non-resale clause, startup author & anti-scam refund notice modal (`Official Free · panxxpan` top-bar badge), per-task verification gate (`403` intercept), and a non-dismissible offline/tamper lockout alarm modal.

### Earlier in v0.5.1

- **Boot Reliability & Browser Compatibility**:
  - Overrode Windows Registry `.js` `text/plain` ES-Module MIME mappings, added a direct `studio/app.py` `sys.path` guard, older-Chromium `Object.hasOwn`/`at`/`replaceAll` polyfills, `?v=0.5.1` cache-busted static URLs, resilient modal opening, and an 8s boot diagnostic watchdog.
- **Thumbnail Cache & Stage Decoder VRAM Release ([PR #50](https://github.com/panxxpan/Tela-H3-Studio/pull/50), thanks [@pokedo0](https://github.com/pokedo0))**:
  - Added `/api/thumb` lightweight JPEG thumbnail caching (`<img loading="lazy">`) and PiP-safe stage `<video>` decoder VRAM release / DOM reuse.
- **Auto-Shutdown, Notifications, `0.1 MP` Draft, Gallery Starring & Stage Params ([PR #52](https://github.com/panxxpan/Tela-H3-Studio/pull/52), [PR #51](https://github.com/panxxpan/Tela-H3-Studio/pull/51), thanks [@pokedo0](https://github.com/pokedo0), [@chenyufei434-glitch](https://github.com/chenyufei434-glitch))**:
  - Added post-queue auto-shutdown with live countdown cancel banner, unified Windows WinRT Toast notifications + 3-note completion chime (`video_done.wav`), `0.1 MP` fast video draft preset, gallery starring (`★ Starred Only`), and a collapsible stage parameter details panel.
- **Kohya H3 LoRA, Flat Extra Model Dirs & Searchable LoRA Dropdowns ([PR #47](https://github.com/panxxpan/Tela-H3-Studio/pull/47), [PR #48](https://github.com/panxxpan/Tela-H3-Studio/pull/48), [PR #49](https://github.com/panxxpan/Tela-H3-Studio/pull/49), thanks [@MarsSovereign](https://github.com/MarsSovereign))**:
  - Added Kohya-format H3 LoRA recognition, ComfyUI grouped `w4/w6` (`weight_s_rel`) TE warning, flat `.safetensors` extra model dir support, searchable LoRA dropdowns, and decimal typing fix.
- **Video Swap Multi-Image Upload, Role Tags & AI Input Manager ([Issue #53](https://github.com/panxxpan/Tela-H3-Studio/issues/53), thanks [@Jimmy9511](https://github.com/Jimmy9511))**:
  - Added `<Picture 2..7>` drag-and-drop multi-image upload, per-image asset role tags, and a pre-AI-write input manager.

### Earlier in v0.5.0

- **Full `sfumato-ai/tela v0.5.21` Kernel Adaptation (`BEST_TELA_VERSION = "0.5.21"`)**:
  - Lossless `-c:v copy` Video-to-Audio dubbing (`--dub`) & seamless multi-frame video+audio continuation (`--extend [:frames][:at=idx][:no-audio][:soft]`) submodes in Video workspace;
  - Composable base-H3 guidance (`--guidance` & `--slg`), host text-refiner residency (`--refiner-residency host`, saving ~1.5 GiB VRAM on LoRA renders), and reproducible render metadata (`--metadata embed|sidecar|none`);
  - Direct loading of unpruned Comfy-Org H3 checkpoints (`minimax_h3_{fl2va,ref2va}_{bf16,int8_convrot}`) via load-time rank-8 AdaLN projection, `tela doctor --json` CUDA kernel-image diagnostics (`kernel_image_ok`), and Windows non-ASCII safe-path staging for `--dub`/`--extend`/`--from`.
- **Full-Stack Clean Architecture Refactoring**:
  - **Backend Layered Decomposition**: Decomposed the 16,668-line `studio/app.py` monolith into a strictly unidirectional layered architecture (`studio/core`, `studio/catalog`, `studio/schemas`, `studio/runtime`, `studio/compilers`, `studio/services`, `studio/routes`) behind a 199-line backward-compatible `studio/app.py` facade, featuring composable Pydantic mixins, a `DEPRECATED_FIELD_ALIASES` schema migrator, and `TASK_REGISTRY`.
  - **Frontend Native ES Modules**: Decomposed the 14,065-line HTML monolith into a 3,450-line HTML shell (`studio/static/index.html`) + 3 modular CSS stylesheets + 11 zero-build Native ES Modules (`core`, `components`, `workspaces`, `modals`) with `StudioStore` transaction batching, a 3-guard `BindingEngine`, keyed `AbortController` preview cancellation, `<script type="importmap">`, and `/static/` `Cache-Control: no-cache`.
  - **Atomic Self-Updater Pruning**: Enhanced the self-updater with atomic whitelisted orphan-file and empty-directory pruning across both upgrades and rollbacks.

## Requirements

- **OS & GPU**: Windows 10 or 11 with an NVIDIA GPU (6 GB VRAM minimum). Prebuilt `tela` binaries target `sm_86`, `sm_89`, and `sm_120` (RTX 30, 40, and 50 series). Multi-GPU systems (e.g., RTX 40 + RTX 50) are supported via the built-in `--device` selector.
- **Driver**: NVIDIA driver supporting CUDA 12.8+ (`572+` recommended on Windows).
- **Disk Space**: 40 GB+ free space for models (4-bit Qwen3-VL & Viggle INT4 cut footprint roughly in half; existing ComfyUI models can be reused read-only via zero-space discovery in **Settings** / **Models**).
- **System Memory**: On machines with 32 GB RAM or less, set a 45–65 GB Windows page file on SSD. Tela Studio reads real available commit memory and VRAM for live OOM protection.
- **Python**: Python 3.9+ (portable Python 3.12 is downloaded automatically on first launch if missing).
- **Tela Engine**: Download `tela-windows-x86_64-cu134.zip` (CUDA 13+ drivers) or `tela-windows-x86_64-cu128.zip` from [tela Releases](https://github.com/sfumato-ai/tela/releases) (or build upstream `main` for native **RelayVSR** / **SeedVR2** upscaling) and extract it. Best compatible with **tela v0.5.22 / main** (backward compatible with `v0.5.1+` via automatic L0 version gating).

## Installation

1. Download `Tela-H3-Studio-v0.5.3.zip` from [Releases](https://github.com/panxxpan/Tela-H3-Studio/releases) (or click **Code → Download ZIP**) and extract it.
2. Copy `studio/`, `run_tela.py`, and `启动Tela创作中台.bat` into your extracted `tela` folder alongside `bin`:

   ```text
   D:\Tela\
   ├── bin\tela.exe           from the official tela release
   ├── assets\                from the official tela release
   ├── presets\               from the official tela release
   ├── studio\                from this repository
   ├── run_tela.py            from this repository
   └── 启动Tela创作中台.bat    from this repository
   ```

3. Double-click `启动Tela创作中台.bat`. Keep the background console window open while using the workbench.
4. Click **Models** (模型管家) in the top bar:
   - **Multi-GPU users**: Pick your preferred GPU from **Active GPU Device (`--device`)** first so precision recommendations (e.g., `NVFP4` on RTX 50 series vs. `INT4` on RTX 30/40 series) match that card.
   - **Existing ComfyUI users**: Point to your ComfyUI models folder and click **Link / Scan** to reuse MiniMax-H3 weights with zero extra disk usage.
   - **Fresh setup**: Pick a model directory, select the features you want, and click **Download Bundle** to automatically set up CUDA 12 runtime libraries, FFmpeg, and model weights.

## Key Features

- **Dual Workspaces & L0–L6 Pipeline Guard**: Seamless sync between **Beginner Mode** and **Pro Mode** (`01 Pipeline & Models → 02 Media & Audio → 03 Canvas & Windowing → 04 Sampling & Checks`), uniform 6-card pipeline presets (LightX2V 8-step, Pika Flex 6-step, CZX 15-step, Native 25-step + TeaCache, pi-H3 4-step DWD, Auto Reset), live conflict diagnostics with one-click fixes, and a mandatory Pre-Flight Check before every render.
- **Multi-GPU Selection & `CUDA_VISIBLE_DEVICES` Support**: Switch GPUs on the fly from **Models** or **Settings**. Automatically passes `--device N` to `tela doctor`, `render`, and `quantize`, and aligns hardware checks, precision recommendations, and VRAM budgets to the selected GPU.
- **Single-Pass Default & Adaptive 6 GB–32 GB+ Block Streaming**: Video generation renders in one continuous pass by default (only splitting into windows when explicit `||` beats are written, avoiding unwanted scene repetition). Adaptive `--vram-budget` 50-layer block streaming protects 6 GB–32 GB+ GPUs (with `--preload-codecs off` on ≤12 GB cards), plus manual **Conservative / Recommended / Aggressive / Custom GB** VRAM safety lines in **Settings**.
- **Character Swap & Viggle Remake Editing**: Supports both **Ref2VA Classic Swap** and **Viggle Remake 6-step Swap / Video Edit** (`--remake on`, `--pins`, `--keyframe-until`, `0.38/0.57 MP` ladder, `0.28 MP` guide speedup), frame-locked side-by-side and draggable curtain comparison, aspect-preserving center crop, 5-second preview or unlimited full-length output, and anti-bleed controls.
- **Video Generation**: Standard T2V/I2V, Multi-Reference (`≤9 images + 1 video + 1 audio`), and First/Last Frame (FL2VA). Official `0.4 / 0.5 / 0.7 / 0.98 / 1.5 / 2.0 MP` resolution ladder, fractional durations (e.g. `2.5s`) snapping to `17k+5` frames, prompt-driven `||` Context Window beat sizing, and `v0.4.21` `--ref-cache`, `attn=fp4`, feathered `vae-video-dec=int8|int8:bf16`, `--crf`, `--pix-fmt`, and `--cuda-graph` controls.
- **Sampling Recipes, ComfyUI Importer & Official H3 AI Prompting**: Interactive SVG `--knots` Sigmas editor, ComfyUI JSON parameter extractor (ignoring bypassed `strength=0` nodes), and optional OpenAI-compatible AI prompt assistant following official MiniMax-H3 formatting (`[Shot 1]`, verbatim `<d>` dialogue, `N/A` default music).
- **16 MP Still Images & AI High-Res Upscaling**: Uses native **H3-Image** by default (6-step PDD with `--audio none` and Ostris 2D Image VAE), gracefully falling back to single-frame video checkpoints only if H3-Image is absent; supports `4 MP / 8 MP / 16 MP` grids, `4:3` framing, and one-click handoff to Swap, Video, or **AI Upscale** (**RelayVSR** & **SeedVR2** 3B/7B via `--upscaler`, standalone or chained).
- **Host RAM Budget & NVMe Spill**: Configure `--ram-budget` and `--spill-dir` right inside **Settings** alongside per-GPU VRAM safety presets, multi-GPU selection, and one-click CUDA 12/13 runtime repair.

Generated outputs are saved under `outputs/` alongside `.meta.json` parameter snapshots for one-click gallery playback and parameter reuse.

## Acknowledgments

Thank you to the community members and upstream authors who helped shape Tela Studio:

- **[@fivemz](https://github.com/fivemz)** — Contributed `1MP–16MP` & source aspect/pixel follow-reference, upscale comparison & lightbox zoom, dialogue highlighting, image caption language sync, steps/elapsed readout, and Model Manager dependency highlighting landed in `v0.5.3` ([PR #54](https://github.com/panxxpan/Tela-H3-Studio/pull/54)–[#59](https://github.com/panxxpan/Tela-H3-Studio/pull/59)).
- **[@jqiris](https://github.com/jqiris)** — Contributed `hybrid (fl2va+ref2va)` checkpoint & `ref2v_turbo_8step/4step` accelerator LoRA detection fixes landed in `v0.5.3` ([PR #63](https://github.com/panxxpan/Tela-H3-Studio/pull/63) / [Issue #61](https://github.com/panxxpan/Tela-H3-Studio/issues/61)).
- **[@kumo-31](https://github.com/kumo-31)** — Reported built-in Turbo/distilled checkpoints being blocked by L3 at 6 steps without external LoRAs, resolved in `v0.5.3` ([Issue #64](https://github.com/panxxpan/Tela-H3-Studio/issues/64)).

- **[@98jinshanshan](https://github.com/98jinshanshan)** — Contributed Model Manager calibration/scan separation and per-mode Model Readiness status strips integrated in `v0.4.12` ([PR #31](https://github.com/panxxpan/Tela-H3-Studio/pull/31), [PR #32](https://github.com/panxxpan/Tela-H3-Studio/pull/32)).
- **[@wangqianreally](https://github.com/wangqianreally)** — Contributed the Swap Onion Skin overlay comparison mode and trilingual translations integrated in `v0.4.12` ([PR #33](https://github.com/panxxpan/Tela-H3-Studio/pull/33)).
- **[@jerryYuX](https://github.com/jerryYuX)** — Proposed configurable multi-directory extra model roots (`extra_model_dirs`) landed in `v0.4.12` ([Issue #34](https://github.com/panxxpan/Tela-H3-Studio/issues/34)).
- **[@chenfanjey](https://github.com/chenfanjey)** — Reported duplicate upload/output storage growth, leading to SHA-256 upload deduplication & cleanup landed in `v0.4.12` ([Issue #30](https://github.com/panxxpan/Tela-H3-Studio/issues/30)).
- **WeChat Community Workbench Contributor** — Shared community workbench enhancements & UX ideas adapted in `v0.4.12` (real-time hardware monitor HUD, log auto-collapse, Swap Watch-Prompt, hard-cut detection, H3 prompt reference guide, Reinhard color transfer).
- **[@pokedo0](https://github.com/pokedo0)** — Contributed `21:9` ultrawide aspect ratio support landed in `v0.4.11` ([PR #28](https://github.com/panxxpan/Tela-H3-Studio/pull/28)).
- **[@jovanyGao](https://github.com/jovanyGao)** — Reported Windows GBK/UTF-8 prompt encoding errors resolved in `v0.4.11` ([Issue #27](https://github.com/panxxpan/Tela-H3-Studio/issues/27)).
- **[@MarsSovereign](https://github.com/MarsSovereign)** — Contributed UX feedback driving scheduler presets, persistent expert mode, custom recipe fidelity, and mode hints in `v0.4.11` ([Issue #26](https://github.com/panxxpan/Tela-H3-Studio/issues/26)).
- **[@Ning-987](https://github.com/Ning-987)** — Requested unlimited single-task multi-LoRA stacking landed in `v0.4.11` ([Issue #23](https://github.com/panxxpan/Tela-H3-Studio/issues/23)).
- **[@yishiqwq](https://github.com/yishiqwq)** — Contributed detailed diagnostics, root-cause writeups, and test criteria for multi-GPU `CUDA_DEVICE_ORDER=PCI_BUS_ID` ordering, pip official PyPI fallback on HTTP 403, and vertical aspect auto-detection & gallery layout fixed in `v0.4.5` ([Issues #18](https://github.com/panxxpan/Tela-H3-Studio/issues/18), [#19](https://github.com/panxxpan/Tela-H3-Studio/issues/19), [#20](https://github.com/panxxpan/Tela-H3-Studio/issues/20)), and proposed integrating the official MiniMax-H3 prompt-writing skill in `v0.4.11` ([Issue #25](https://github.com/panxxpan/Tela-H3-Studio/issues/25)).
- **[@vstone2024](https://github.com/vstone2024)** — Proposed drag-and-drop reference image reordering to keep `<Picture N>` indices intact ([Issue #22](https://github.com/panxxpan/Tela-H3-Studio/issues/22)).
- **[@madisonTc](https://github.com/madisonTc)** — Reported `hf-mirror.com` download failures and logs, leading to direct HuggingFace fallback and clearer SSL/proxy guidance ([Issue #21](https://github.com/panxxpan/Tela-H3-Studio/issues/21)).
- **[@dj1394](https://github.com/dj1394)** — Requested highlighting and auto-expanding required bundle models in Model Manager for local weight reuse ([Issue #14](https://github.com/panxxpan/Tela-H3-Studio/issues/14)).
- **[@eokoo](https://github.com/eokoo)** — Reported the global drag-and-drop browser navigation bug fixed in `v0.4.1` ([Issue #12](https://github.com/panxxpan/Tela-H3-Studio/issues/12)) and the ComfyUI `loras/` root hardlink duplication bug fixed in `v0.4.5` ([Issue #16](https://github.com/panxxpan/Tela-H3-Studio/issues/16)).
- **[@BIGWOO](https://github.com/BIGWOO)** — Contributed Traditional Chinese (`繁體中文`) localization support ([PR #11](https://github.com/panxxpan/Tela-H3-Studio/pull/11)).
- **爱鼓捣的大白（微信一群）** — Contributed real-world stability and UX improvements adopted in `v0.3.5` and `v0.3.7`: `run_tela.py` ComfyUI `python_embeded` (`._pth`) fix, SSE log auto-reconnect & smart scrolling, elapsed timer, `is_accel_lora` & `runtime_mixed` guards, empty-description swap prompt hardening, horizontal Pro pipeline rail, `@` reference autocomplete, Lightbox preview, and per-tab gallery filtering.
- **[@xiyunyun](https://github.com/xiyunyun)** — Fixed Windows `ffprobe` / `tela` path issues with non-ASCII / Chinese uploaded filenames ([PR #3](https://github.com/panxxpan/Tela-H3-Studio/pull/3)).
- **[@aigc-unclejoel](https://github.com/aigc-unclejoel)** — Contributed the full Simplified Chinese / English bilingual UI, automated localization tests, and `tools/audit_i18n.py` ([PR #2](https://github.com/panxxpan/Tela-H3-Studio/pull/2)).
- **[@jammyjaccy](https://github.com/jammyjaccy)** — Proposed and detailed the multi-GPU device selection (`--device`) and `CUDA_VISIBLE_DEVICES` workflow ([Issue #1](https://github.com/panxxpan/Tela-H3-Studio/issues/1)).
- **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)** — Built the upstream native C++/CUDA inference engine powering MiniMax-H3 and Viggle Remake.

## License

[Source-Available Community License v1.0](./LICENSE). Free for personal, non-commercial use. Organizations at or above USD 1 million in annual revenue or cumulative funding require a commercial license. Redistributions must retain the license and document modifications.
