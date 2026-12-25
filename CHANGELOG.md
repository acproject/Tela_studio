# Changelog

[简体中文](./CHANGELOG.zh-CN.md) | **English**

All notable changes to **Tela Studio** are documented in this file.

---

## v0.5.9 (2026-12-24)

### Infinite Canvas Upgraded to `v1.0.12`
- **Built-in Infinite Canvas Synced to `v1.0.12` (thanks [@Alice414](https://github.com/Alice414))**:
  - Pulled SHA-256 verified Infinite Canvas `v1.0.12` from `Alice414/tela-infinite-canvas` after security & Studio integration audits, preserving `resumeRunningNodes()` (Issue #87) and `flex-shrink` scroll hardening (Issue #88).
  - Added **Free Canvas / Config Center dual mode**, **JSON preset import** (`.tela-preset.json` / bundle / ComfyUI workflow), and **missing model & LoRA red-text diagnostics** with a direct jump to Tela Model Manager.
  - Foolproof mode now exposes only core generation controls (aspect, MP, duration, count, seed, seed mode); fixed zoom percentage display, `Ctrl+Z` undo, Config Center highlight cleanup on cancel, preset LoRA / Dual-Pass Pass-2 mapping, and batch node creation speed.
  - Multi-image inpaint picker list, local mask save & auto-backfill, multi-select node alignment & grouping, and node title / group rename fixes.

### Deep Reliability & Correctness Audit Fixes (16 Items + 7-Round Verification)
- **Startup & Transactional Settings Persistence**:
  - Fixed cold-start `NameError` (`apply_tela_bin_dir`) when a custom `tela_bin_dir` is saved; unified atomic config, process env, and Windows registry (`TELA_MODELS`) persistence with rollback across Settings, `/api/setup-comfyui`, `/api/setup-newbie`, and `/api/download-bundle`.
- **Stage-2 Media Integrity & RelayVSR Chunking Protection**:
  - Replaced `-shortest` with video-timeline audio capping so short audio tracks never truncate RelayVSR chunked video; added frame-accurate zero-overlap & custom-overlap chunk splitting with explicit 5% tail-tolerance logging and compiler-annotated standalone upscale detection (`pixel_upscale_meta`).
  - Hardened Stage-2 output verification with actual decoded-frame & display-timestamp (PTS) coverage checks (VFR-safe; intercepts faststart-truncated MP4s and dropped leading keyframes) and per-track multi-audio validation aligned to the chunked video-duration intersection (preventing false rejection when source audio exceeds video length on legacy chunked engines while rejecting real truncation/dropped tracks).
  - Preserves completed Stage-1 outputs under collision-free `*_stage1_saved.mp4` paths on Stage-2 failure, unverified probe, or manual cancellation, with distinct status badges and direct History view / send-to-upscale actions.
- **Queue Concurrency, Auto-Shutdown & Batch Seed Fidelity**:
  - Decoupled worker completion from task-history persistence and locked worker handoff/cleanup so history I/O errors or thread exit races can never stall or overlap serial queue execution.
  - Separated "disable future auto-shutdown" from "cancel active OS shutdown" with visible failure/retry prompts when OS cancellation fails, and saved per-item incrementing batch seeds for accurate History reruns.
- **Preflight Isolation, Parameter Replay & UI Polish**:
  - Froze task/mode/payload epochs during preflight so switching workspaces mid-check cancels stale submissions; fixed Storyboard global reference/audio replay (`shotsRefs`) and full-parameter replay for ReFrame outpaint/erase, Dual-Pass (steps/knots/split step), SeedVR2 vs RelayVSR upscaler slots, and RelayVSR chunk settings across Pro and Beginner modes.
  - Fixed `#` and space handling in task output URLs and Canvas asset export; fixed Image Inpaint mask editor modal visibility (`.mask`), stale Upscale input thumbnails, out-of-order History filter responses, Beginner ReFrame aspect summary sync, and 1280×720 hardware dock auto-collapse.

---

## v0.5.8 (2026-12-23)

### Native Video Outpaint (ReFrame), Dual-Pass Handoff & Preset Workshop
- **Clean-Room Video Outpaint (ReFrame) & Local Erase/Replace Rescue**:
  - Added a dedicated **ReFrame** workspace supporting multi-aspect outpainting (16:9 / 9:16 / 1:1 / 21:9, etc.), free canvas offsets, local mask erase/replace rescue, automatic 32px alignment, and on-demand `H3-ReFrame` LoRA downloads via ModelScope / HuggingFace.
- **Same-Resolution Dual-Pass Handoff**:
  - Added native same-resolution handoff from Pass 1 (`--stop-after-step`) into Pass 2 (`--canvas` + `--resume-step`), and wired ReFrame hooks & preset import/export enhancements into Preset Workshop.

### Multi-Image AI Prompt Expansion Fix & `tela v0.5.26` Adaptation
- **Full-Stack Multi-Image AI Expansion Fix + Doubao & WorkBuddy Local AI Agents**:
  - Fixed AI prompt expansion reading only Reference Image 1 across local AI Agents, OpenAI-compatible APIs, and Infinite Canvas, so every reference image plus first/last frames participate together.
  - Added **Doubao (`doubao` CLI)** auto-discovery and short/long/multi-image `prompt.txt` adapter, and expanded **WorkBuddy / CodeBuddy** (`workbuddy` / `codebuddy` / `cbc`) paths, `~/.codebuddy` / `~/Doubao` desktop hints, and CLI `install_hint` guidance.
- **`sfumato-ai/tela v0.5.26` Baseline & Manual Kernel Directory (`tela_bin_dir`)**:
  - Updated `BEST_TELA_VERSION` to `"0.5.26"`; added a Settings control to manually point Studio at a custom local `tela` folder (with native folder browse, reset to built-in `bin/`, and hot-reload that preserves built-in FFmpeg discovery).

### Unified Native Save As & Reveal File
- **Stage, Lightbox & History Save/Reveal**:
  - Connected Stage (Video / Image / Swap / ReFrame), Beginner Lightbox, and Task History to native OS **Save As** (`/api/media/save-as`) and file-manager **Reveal** (`/api/media/reveal`) dialogs, with automatic browser attachment download fallback (`/api/media/download`) for LAN/headless sessions and fixed URL encoding for filenames containing `#` or spaces.

### Community Issue Fixes & Frontend Slimming
- **Storyboard Single-Shot Reference Preservation ([Issue #99](https://github.com/panxxpan/Tela-H3-Studio/issues/99), thanks [@LQRIDGE](https://github.com/LQRIDGE))**:
  - Fixed single-shot Storyboard rendering dropping per-shot references (`sh.ref`) and global references (`shotsRefs`), and added `ref ×N` badges on shot cards.
- **RelayVSR Native `O(1)` Streaming Bypass & Chunk Controls ([Issue #97](https://github.com/panxxpan/Tela-H3-Studio/issues/97), thanks [@Ehustein](https://github.com/Ehustein))**:
  - Automatically routes RelayVSR directly through native `O(1)` streaming on `tela >= 0.5.26` (zero seam flicker), and adds chunk mode (`auto` / `custom` / `off`), chunk duration, and `0–24` overlap frame trimming controls.
- **Visual Inpaint Mask Brush Editor ([Issue #60](https://github.com/panxxpan/Tela-H3-Studio/issues/60), thanks [@aije](https://github.com/aije))**:
  - Added an interactive brush / rectangle / eraser / undo / invert / clear / upload mask editor modal for Image Inpaint mode.
- **4-bit Text Guard Message Fix & Host RAM Risk Warning ([Issue #96](https://github.com/panxxpan/Tela-H3-Studio/issues/96), thanks [@gensou747](https://github.com/gensou747))**:
  - Fixed `commit_tight` erroneously suggesting `text=int4` when 4-bit text encoding is already enabled, and added a preflight warning when custom host RAM budgets approach physical RAM (Windows TDR risk).
- **GTX 10 / Pascal `sm_61` Unsupported Banner ([Issue #98](https://github.com/panxxpan/Tela-H3-Studio/issues/98), thanks [@Douglas198196](https://github.com/Douglas198196))**:
  - Added a prominent top-bar banner for unsupported legacy GPUs (GTX 10 / Pascal `sm_61`) and explicit requirements notes in English and Chinese docs.
- **18-Module Frontend Split, Preset Center IO Fix & Upstream Notice Files**:
  - Split `video-storyboard.js`, `task-drawer.js`, and `preset-workshop-io.js` keeping all 18 frontend modules under 1,800 lines; added the static `preset-workshop-io.js` import in `main.js` plus a permanent browser-reachability guard (restoring Preset Center Import/Export/Apply and Pro preset bars); added 4-segment hotfix semver support in updaters; and added `LICENSE.LGPL-2.1` and `THIRD_PARTY_NOTICES.txt`.

---

## v0.5.7 (2026-12-20)

### Experimental Preset Center & Guided Beginner Mode Redesign
- **Experimental Full-Screen Preset Center (`⚡ 配置中心 [实验]`)**:
  - Added a dedicated dual-column color-coded Preset Center (purple **My Presets** vs sky-blue 3×3 **Official Presets**) with 5-slot pipeline editing, live GPU VRAM & model readiness diagnostics, universal `.tela-preset.json` / `.tela-presets-bundle.json` / ComfyUI workflow import, and direct **1-click single & bundle export** buttons across cards, list toolbar, and editor topbar.
  - Exposed low-level **Spark Sparse Attention (`--spark off|auto|on`)**, **Attention Precision (`--quant attn=fp8|int8|fp4`)**, **Spark Reblock Reuse**, **VAE Decode Precision (`int8|int8:bf16|fp16|int4`)**, **Spark Tau / Warmup / Min Rows**, and **DnA Ref Cache** controls in Slot 2 and wired them cleanly into both Beginner and Pro payloads.
- **Guided Beginner Mode & Result Lightbox**:
  - Replaced the crowded Beginner form with a step-by-step left-rail wizard, per-task `localStorage` persistence (preset, step variant, plugins, aspect, resolution, duration), plain-language resolution & live output-size preview pills, true `FL2VA` tail-frame continuation with an attached-media context bar, fixed Lightbox `Reuse Params` (`it.meta.params`), and image-to-video / image-to-swap quick handoffs.

### Local AI Agents & Local LLM VRAM Release
- **Zero-Config Local AI Agent Discovery**:
  - Widened the Settings modal to `860px` and added automatic local AI discovery & chat adapters for **Antigravity (`agy`)**, **ZCode**, **WorkBuddy/CodeBuddy**, **DeepSeek Harness**, **Gemini CLI**, **Qwen Code**, **Claude Code**, **Codex**, **Ollama**, and **LM Studio**, plus 8 one-click manual API provider presets.
- **Local LLM VRAM Auto-Unload & One-Click Release ([Issue #92](https://github.com/panxxpan/Tela-H3-Studio/issues/92), thanks [@244972866](https://github.com/244972866))**:
  - Added `POST /api/llm/unload-local`, a Settings toggle (`llm_auto_unload`) to automatically unload local **LM Studio** / **Ollama** models right after AI prompt/vision calls, and quick `🧹 Free VRAM` buttons beside AI prompt controls.

### Long-Video RelayVSR Stability & Stage-1 Protection
- **Preserve Completed Stage-1 Output on Chained Upscale Failure ([Issue #94](https://github.com/panxxpan/Tela-H3-Studio/issues/94), thanks [@jakeuj](https://github.com/jakeuj))**:
  - Updated `_execute_planned_tela_cmds` so that when Stage 1 finishes successfully and Stage 2 chained pixel upscaling fails, the finished Stage 1 intermediate video is moved to `*_stage1_saved.mp4` and reported in logs/errors instead of deleted.
- **RelayVSR Long-Video Automatic Chunking & Lossless Concat ([Issue #95](https://github.com/panxxpan/Tela-H3-Studio/issues/95), thanks [@Ehustein](https://github.com/Ehustein))**:
  - Added `_run_tela_cmd_with_relayvsr_chunking`: videos longer than `45s` processed by RelayVSR (standalone or chained Stage 2) are automatically segmented into `30s` chunks, upscaled sequentially, and losslessly concatenated with original audio preserved.

### Infinite Canvas v1.0.11 & Community PRs
- **Infinite Canvas Upgraded to `v1.0.11` & Multi-Mirror Startup Patch Recovery ([PR #90](https://github.com/panxxpan/Tela-H3-Studio/pull/90), thanks [@Alice414](https://github.com/Alice414))**:
  - Pulled SHA-256 verified Infinite Canvas `v1.0.11` from `Alice414/tela-infinite-canvas` and preserved Studio `v0.5.6`'s `resumeRunningNodes()` (Issue #87) and `flex-shrink` scroll hardening (Issue #88).
  - Merged PR #90 background startup patch check and `raw GitHub → jsDelivr → statically` mirror fallback, hardened with HTTPS domain allowlist validation on manifest mirror URLs.
- **Ref Modifier Replay & Secondary/Extra LoRA Stage Params ([PR #91](https://github.com/panxxpan/Tela-H3-Studio/pull/91), thanks [@pokedo0](https://github.com/pokedo0))**:
  - Merged PR #91 fixing `:match` / `:max` / `:prompt` suffix parsing on workspace replay & backend validation, and displaying secondary/extra LoRAs in the Stage Generation Parameters fold.

---

## v0.5.6 (2026-12-19)

### UI Flex-Shrink Scroll Audit & Searchable LoRA Dropdown Fixes
- **LoRA Dropdown Multi-Item Clipping Fix ([Issue #88](https://github.com/panxxpan/Tela-H3-Studio/issues/88), thanks [@244972866](https://github.com/244972866))**:
  - Fixed vertical crushing / garbled appearance of `.ss-opt` rows when 11+ LoRAs exceed `.ss-list`'s `320px` scroll height by adding `flex: 0 0 auto; flex-shrink: 0;` and `min-height: 32px`.
  - Added bottom-of-viewport upward flipping (`.ss-menu.ss-align-top`), dynamic horizontal/vertical max-dimension clamping, internal `list.scrollTop` navigation without outer page jumps, flush `37px` button alignment with adjacent inputs, and `MutationObserver` `characterData` + `label` mirroring for instant `EN` / `zh-TW` switching.
  - Defined missing `--blue-bg` and `--mono` CSS variables in `base-layout.css`, restoring Light Mode selected-option highlighting, drag-over backgrounds, and monospace metadata pills.
- **Full-Codebase Scrollable Flex-Column Hardening**:
  - Added `flex-shrink: 0` / `min-height: 0` guards across 10 additional scrollable vertical flex containers in `components.css` (`.ph-body`, `.stage-card`), `modals-workspaces.css` (`.modal-h`, `.modal-f`, `.modal-b`, `.cfg-pane`, `.td-head`, `.td-body`, `#tdQueueList`, `#tdHistoryList`), and `tela-canvas.css` (non-video `.tc-node-body`, `.tc-node-top`, `.tc-node-scroll`, `.tc-script-table` / `.tc-shot`, `.tc-ref-list` / `.tc-ref-item`, `.tc-asset-grid`), plus RefMod row filename ellipsis and `@` popover empty-state wrapping.

### Storyboard Global Audio References & Session Reconnect Recovery
- **Storyboard Global Audio Voice-Consistency References ([Issue #85](https://github.com/panxxpan/Tela-H3-Studio/issues/85), thanks [@jerryYuX](https://github.com/jerryYuX))**:
  - Added `+ Add Global Audio` (`+ 添加全局音色`) and drag-and-drop audio upload support in Storyboard Global References (Beginner & Pro), displaying `<Audio 1..N>` chips, offering `<Audio N>` in per-shot `@` autocomplete, and automatically selecting `Ref2VA` checkpoints when global audio refs are present.
- **Single-Instance Backend Reconnect & Infinite Canvas Running-Node Recovery ([Issue #87](https://github.com/panxxpan/Tela-H3-Studio/issues/87), thanks [@lshilin447-art](https://github.com/lshilin447-art))**:
  - Updated `run_tela.py` to probe `17860..17889` for an already-running Tela Studio instance (`/api/integrity/status` schema check) and re-open the workbench window directly to that live port instead of spawning a blank duplicate server on `17861`.
  - Added `resumeRunningNodes()` in Infinite Canvas (`openCanvas()`) to automatically reconcile persisted `running` / `queued` nodes against `/api/queue` and `/api/history` and resume live polling.

### Engine Compatibility Sync
- **Best Compatible Engine -> `sfumato-ai/tela v0.5.25`**:
  - Updated `BEST_TELA_VERSION` to `"0.5.25"` (tracking `cu134`/`cu128` builds, Spark + Spectral chunked audio fix, runtime hot-path fixes, and read-only HuggingFace Hub cache fallback).

---

## v0.5.5 (2026-12-18)

### Windows Long-Prompt `WinError 206` Guard & Sidecar Handling
- **Automatic `--metadata sidecar` Switch ([Issue #80](https://github.com/panxxpan/Tela-H3-Studio/issues/80), thanks [@mytoop](https://github.com/mytoop))**:
  - Automatically switches `--metadata embed` to standalone `.json` (`--metadata sidecar`) on Windows when long prompts or storyboard scripts risk overflowing FFmpeg's command-line limit (`WinError 206`) during final MP4 muxing, with clean staged/temp `.json` sidecar handling and localized preflight notice.

### Experimental Infinite Canvas Enhancements & Fixes
- **Light-Theme Dark Controls & AI Prompt Expansion State ([PR #79](https://github.com/panxxpan/Tela-H3-Studio/pull/79), [PR #81](https://github.com/panxxpan/Tela-H3-Studio/pull/81), thanks [@Alice414](https://github.com/Alice414))**:
  - Fixed Infinite Canvas dark form control colors being overridden when the main workbench uses Light Theme.
  - Exposed `globalThis.__telaState` so Infinite Canvas AI prompt expansion reads active workspace state reliably.
- **Author Attribution Badge & Non-Commercial Notice ([PR #83](https://github.com/panxxpan/Tela-H3-Studio/pull/83), thanks [@Alice414](https://github.com/Alice414))**:
  - Added the Infinite Canvas author attribution badge and non-commercial notice (`Tela无限画布由抖音@筑梦空间 开发，禁止商用或倒卖！`).
- **Experimental Infinite Canvas Patch Checker, Verified Updater & One-Click Rollback ([PR #84](https://github.com/panxxpan/Tela-H3-Studio/pull/84), thanks [@Alice414](https://github.com/Alice414))**:
  - Added an experimental Infinite Canvas independent patch checker, SHA-256 verified updater, automatic backup, and one-click rollback — hardened in Studio to write strictly under `studio/static/canvas/` (skipping core `studio/static/js/modals/` files, enforcing an official GitHub HTTPS host allowlist, and using dynamic asset cache-busting stamps).

### Stage Privacy Collapse, Searchable LoRA Dropdowns & Doc Sync
- **Persistent Collapse & Viewport-Clamped Wide LoRA Dropdowns ([Issue #77](https://github.com/panxxpan/Tela-H3-Studio/issues/77), thanks [@244972866](https://github.com/244972866))**:
  - Added persistent collapse/expand toggles for Stage Preview and Recent Gallery (remembered across launches for privacy).
  - Upgraded searchable LoRA dropdowns to wide single-line layout with viewport-clamped floating menu positioning.
- **README Button Label Sync ([Issue #78](https://github.com/panxxpan/Tela-H3-Studio/issues/78), thanks [@omnipotence0101](https://github.com/omnipotence0101))**:
  - Fixed stale multi-LoRA button wording in `README.zh-CN.md` (`「+ 追加更多 LoRA」` -> `「+ 添加 LoRA」`).

---

## v0.5.4 (2026-12-18)

### Full `sfumato-ai/tela v0.5.23–0.5.24` Engine Adaptation (`BEST_TELA_VERSION = "0.5.24"`)
- **Spectral Trajectory Cache (`--spectral off|on|speed`) & LiteCa Step Cache (`--step-cache liteca`)**:
  - Added Spectral trajectory prediction cache (`--spectral off|on|speed`, with automatic `speed` downgrade on `v0.5.23` and L2/L3 sampler and upstream-feature mutex guards).
  - Added LiteCa step cache (`--step-cache liteca` on `v0.5.24+`, with automatic bypass diagnostics when steps < 10 or using an incompatible sampler).
- **Windows `codec_gazer` Dynamic Unlock, `TaoMate-RefVSR` 2K Upscaling & Optional NVENC Encoding**:
  - Probed `tela doctor --json` (`media.codec_gazer`) to dynamically unlock built-in Windows `codec_gazer` analysis instead of unconditionally blocking it.
  - Added native **TaoMate-RefVSR** 2K latent upscaler catalog entry (`taomate_refvsr_upsampler.safetensors`) and companion Ref2VA Adapter LoRA (`taomate_refvsr_adapter.safetensors`) with 1–2 `--latent-upscaler-steps` controls and L0/L1/L3 adapter checks.
  - Added optional NVENC hardware video encoding (`--video-codec libx264|auto|h264_nvenc` and `--video-preset`) in Settings for `tela v0.5.24+`.

### Linux Support (Public Beta) ([PR #9](https://github.com/panxxpan/Tela-H3-Studio/pull/9), thanks [@helloHub1212](https://github.com/helloHub1212))
- **Cross-Platform Launcher, Discovery & Unified Single Release Archive**:
  - Added `启动Tela创作中台.sh` and `studio/bootstrap.sh` with automatic Python 3.9+ detection, dependency installation into `.deps/` or `.venv/`, and POSIX `tela` binary/library discovery (`bin/tela`, `tela-linux-x86_64-*`, `PATH`, `TELA_ROOT` / `TELA_EXE`, and automatic `LD_LIBRARY_PATH` setup).
  - Added `/proc/meminfo` available-memory telemetry, `zenity`/`kdialog`/`yad` native folder/file dialogs, `xdg-open` folder opening, POSIX `no_window_flags` subprocess handling, and system package manager FFmpeg guidance.
  - Updated `tools/build_release.py` and `studio/core/integrity_guard.py` so a single unified Windows + Linux release zip ships with `0o100755` executable bits on `.sh` launchers and full RSA-2048/SHA-256 integrity coverage.

### Experimental Infinite Canvas (Beta) ([PR #69](https://github.com/panxxpan/Tela-H3-Studio/pull/69), thanks [@Alice414](https://github.com/Alice414))
- **Lazy-Loaded Isolated Workspace & Security-Hardened Media Export (`studio/static/canvas/*`, `studio/routes/canvas_routes.py`, `docs/infinite-canvas.md`)**:
  - Added a lazy-loaded `∞ 无限画布 [实验]` (`∞ Infinite Canvas [Beta]`) entry in the top-right bar with a Beta notice banner and zero impact on main-stage initial load.
  - Added `/canvas/choose-export-location` and `/canvas/export-assets` routes restricted strictly to validated media file extensions inside `OUTPUT_DIR` / `UPLOAD_DIR`.

### Main Stage & Gallery Polish ([PR #73](https://github.com/panxxpan/Tela-H3-Studio/pull/73), thanks [@pokedo0](https://github.com/pokedo0))
- **Collapsible Stage Prompt, Compact Parameter Grid & SVG Star Badge**:
  - Added a collapsible top prompt bar on the stage with persistent collapse state.
  - Redesigned the stage parameter details into a compact 2-tier grid with `<wbr>` wrapping and localized elapsed-time formatting.
  - Upgraded gallery card starring to a `19x19` circular SVG star button alongside a star count badge.

### Community Fixes & Enhancements
- **Multi-Reference FL2VA Base & Optional First/Last Frame Anchors ([Issue #66](https://github.com/panxxpan/Tela-H3-Studio/issues/66), thanks [@Weller2018](https://github.com/Weller2018))**:
  - Allowed selecting FL2VA checkpoints in Multi-Reference mode with an optional collapsible First/Last Frame anchor section and informational consistency guidance.
- **Swap Background Reference Anti-`<Subject 2>` Isolation ([Issue #70](https://github.com/panxxpan/Tela-H3-Studio/issues/70), thanks [@yangbiaoliu](https://github.com/yangbiaoliu))**:
  - Isolated `bg` role images in Swap AI watch-prompt and polish pipelines so background references never spawn a spurious `<Subject 2>` character.
- **Unlimited VRAM Budget Tier ([Issue #71](https://github.com/panxxpan/Tela-H3-Studio/issues/71), thanks [@EclosionY](https://github.com/EclosionY))**:
  - Added an **Unlimited** (`不限制显存`) VRAM budget tier in Settings to omit `--vram-budget` and skip automatic VRAM capping when desired.
- **Swap AI Watch-Prompt Even Scaling & Diagnostics ([Issue #72](https://github.com/panxxpan/Tela-H3-Studio/issues/72), thanks [@kevinegf](https://github.com/kevinegf))**:
  - Forced even `352x198` grid cell sizing with `force_divisible_by=2` and surfaced FFmpeg `stderr` diagnostics on frame-extraction failures.
- **FFmpeg `-filter_complex_script` Temp File Dispatch ([Issue #74](https://github.com/panxxpan/Tela-H3-Studio/issues/74), thanks [@mytoop](https://github.com/mytoop))**:
  - Moved long FFmpeg `filter_complex` graphs into temporary `-filter_complex_script` files to eliminate Win32 Error 206 command-line length overflows.

---

## v0.5.3 (2026-12-16)

### Prompt `@` Autocomplete, Global Layout Hardening & Community PR/Issue Integrations
- **Prompt `@` Autocomplete Overhaul & Lightbox Layering**:
  - Fixed active-focus `<Picture N>` insertion failures when clicking autocomplete entries, and raised `.ref-pop` (`z-index: 115`) and lightbox (`z-index: 125`) stacking levels.
  - Added `@` autocomplete to the Expand Prompt modal (`#promptExpandModal`) and Storyboard per-shot cards (`data-shot-idx`), enabled full-width `＠` trigger detection, and added context labels for `inpaint` canvas, `extend` video, `dub`, and Swap references.
- **Long LoRA Name Flex Overflow Fix & Global Grid Hardening**:
  - Fixed long filenames in extra/main LoRA selectors squeezing adjacent strength inputs and delete buttons out of bounds, and hardened `.ss-wrap` and `.g2/.g3/.g4` grid containers against horizontal overflow.
- **`1MP–16MP` Image Resolution Ladder + Source Aspect / Pixels Follow-Reference ([PR #56](https://github.com/panxxpan/Tela-H3-Studio/pull/56), thanks [@fivemz](https://github.com/fivemz))**:
  - Added full `1mp` / `2mp` / `4mp` / `6mp` / `8mp` / `12mp` / `16mp` presets (42 32px-aligned tiers) plus `source` aspect/pixel follow-reference with exact output downscaling to source dimensions (with L1 preflight guard when no reference image is uploaded).
- **Hybrid Base & `ref2v_turbo` LoRA Detection + Built-in Turbo 6-Step Direct Run ([PR #63](https://github.com/panxxpan/Tela-H3-Studio/pull/63) / [Issue #61](https://github.com/panxxpan/Tela-H3-Studio/issues/61), [Issue #64](https://github.com/panxxpan/Tela-H3-Studio/issues/64), thanks [@jqiris](https://github.com/jqiris), [@kumo-31](https://github.com/kumo-31))**:
  - Fixed `hybrid (fl2va+ref2va)` checkpoints with `lora=auto` falling back to 25 steps and `ref2v_turbo_8step/4step` accelerator LoRA recognition.
  - Allowed built-in `Turbo` / `6step` / `4step` / `distill` checkpoints to run low-step passes without external LoRAs without being blocked by L3 guards.
- **Upscale Source/Result Compare & Lightbox Zoom, Dialogue Highlighting, Image Caption Language Sync, Steps/Elapsed Readout & Model Manager Highlight ([PR #54](https://github.com/panxxpan/Tela-H3-Studio/pull/54), [#55](https://github.com/panxxpan/Tela-H3-Studio/pull/55), [#57](https://github.com/panxxpan/Tela-H3-Studio/pull/57), [#58](https://github.com/panxxpan/Tela-H3-Studio/pull/58), [#59](https://github.com/panxxpan/Tela-H3-Studio/pull/59), thanks [@fivemz](https://github.com/fivemz))**:
  - Added Side-by-Side / Curtain / Onion-Skin before/after comparison on the Upscale stage plus scroll-to-zoom, drag-to-pan, and double-click `1:1 / 2×` lightbox controls.
  - Added `+ Dialogue` template insertion, `(S1) says: <d>` syntax highlighting, and unclosed-tag / language-tag / character-budget hints in Video prompts.
  - Aligned H3-Image AI caption/polish output language with the active UI locale, exposed steps and elapsed duration in stage metadata, and added click-to-highlight dependency navigation into Model Manager.

---

## v0.5.2 (2026-12-16)

### Full `sfumato-ai/tela v0.5.22` Engine Adaptation (`BEST_TELA_VERSION = "0.5.22"`)
- **Native FP16 Video VAE Decoding (`--quant vae-video-dec=fp16`)**:
  - Added `--quant vae-video-dec=fp16` support across Pro Video and Swap workspaces, backed by the standalone FP16 3D Video VAE catalog entry (`minimax_h3_video_vae_fp16.safetensors`, 4.8 GB) and L1/L3 readiness guards.
- **`TAEH3` Neural Live Preview & Unified `--preview` Modes**:
  - Added the `TAEH3` 9.9 MB INT8 neural live preview decoder catalog entry (`vae_approx/`) and unified `--preview` modes (`auto` / `taeh3_12` / `taeh3_24` / `linear` / `off`). In `auto` mode, Tela Studio probes local `TAEH3` weights first and falls back to fast `linear` preview when absent to prevent domestic network download stalls.
- **Text Quantization & `tela quantize` v2 Mixed-Precision Flags**:
  - Added `--quant text=int4` prebuilt W4A8 compatibility guard and `--quant text=w4a16` CPU repack option, plus `tela quantize` v2 mixed-precision flags (`--av-lambda`, `--keep-int8-blocks`) in Model Manager.

### Dual-Layer RSA-2048 + SHA-256 Official Integrity & Anti-Resale Guard
- **Cryptographic Verification & Anti-Resale Protection (`studio/core/integrity_guard.py`, `studio/static/js/modals/anti-resale.js`)**:
  - Adopted `Source-Available Community License v1.1` with a strict non-resale clause.
  - Added dual-layer RSA-2048 + SHA-256 official manifest verification, a startup original-author & anti-scam full-refund notice modal (`Official Free · panxxpan` badge), per-task verification gate (`403` intercept), and a non-dismissible offline/tamper lockout alarm modal with online GitHub re-verification.

---

## v0.5.1 (2026-12-15)

### Boot Reliability, ES-Module MIME Hardening & Cache-Busting
- **Windows Registry `.js` MIME Override & Boot Hardening (`studio/app.py`, `studio/static/index.html`, `studio/static/js/*`)**:
  - Overrode Windows Registry `.js` `text/plain` MIME mappings so FastAPI `StaticFiles` always serves native ES modules as `application/javascript`.
  - Added a direct `studio/app.py` `sys.path` guard, older-Chromium polyfills (`Object.hasOwn`, `Array.prototype.at`, `String.prototype.replaceAll`), `?v=0.5.1` cache-busted static asset URLs, resilient modal opening (`openModal` error boundary), and an 8-second boot diagnostic watchdog.

### Stage Memory Optimization, Thumbnails, Auto-Shutdown & Workflow Polish
- **Lightweight JPEG Thumbnail Cache & Stage Video VRAM Release ([PR #50](https://github.com/panxxpan/Tela-H3-Studio/pull/50), thanks [@pokedo0](https://github.com/pokedo0))**:
  - Added `/api/thumb` on-demand JPEG thumbnail caching for gallery cards (`<img loading="lazy">` with zero `<video>` tiles) plus PiP-safe stage `<video>` decoder VRAM release and DOM node reuse.
- **Auto-Shutdown, Unified Notifications, `0.1 MP` Draft, Gallery Starring & Stage Params Panel ([PR #52](https://github.com/panxxpan/Tela-H3-Studio/pull/52), [PR #51](https://github.com/panxxpan/Tela-H3-Studio/pull/51), thanks [@pokedo0](https://github.com/pokedo0), [@chenyufei434-glitch](https://github.com/chenyufei434-glitch))**:
  - Added post-queue auto-shutdown (`studio/services/auto_shutdown.py`) with a live countdown banner and one-click cancel, plus unified Windows WinRT Toast notifications and a 3-note completion chime (`video_done.wav`, using `<audio silent="true"/>` to avoid system sound clashes).
  - Added a `0.1 MP` fast video draft preset, gallery item starring with a `★ Starred Only` (`★ 仅看收藏`) filter, and a collapsible stage parameter details panel.
- **Kohya LoRA Recognition, Extra Model Dirs & Searchable LoRA Dropdowns ([PR #47](https://github.com/panxxpan/Tela-H3-Studio/pull/47), [PR #48](https://github.com/panxxpan/Tela-H3-Studio/pull/48), [PR #49](https://github.com/panxxpan/Tela-H3-Studio/pull/49), thanks [@MarsSovereign](https://github.com/MarsSovereign))**:
  - Added Kohya-format H3 LoRA recognition, explicit ComfyUI grouped `w4/w6` (`weight_s_rel`) text-encoder warning, flat `.safetensors` extra model directory support, searchable LoRA dropdown selectors, and decimal typing preservation (`0.`) in numeric inputs.
- **Video Swap Multi-Image Upload, Role Tags & AI Input Manager ([Issue #53](https://github.com/panxxpan/Tela-H3-Studio/issues/53), thanks [@Jimmy9511](https://github.com/Jimmy9511))**:
  - Added `<Picture 2..7>` drag-and-drop multi-image upload in Video Swap, per-image asset role tags (`outfit`, `prop`, `bg`, `symbol`, `face`, `other`, `custom`), and a pre-AI-write input manager with scene/shot notes.

---

## v0.5.0 (2026-12-15)

### Full `sfumato-ai/tela v0.5.21` Kernel Adaptation (`BEST_TELA_VERSION = "0.5.21"`)
- **Lossless Video-to-Audio Dubbing (`--dub`) & Seamless Video+Audio Extension (`--extend`)**:
  - Added lossless `-c:v copy` Video-to-Audio dubbing (`--dub`) and seamless multi-frame video+audio continuation (`--extend [:frames][:at=idx][:no-audio][:soft]`) submodes in the Video workspace with dedicated L1/L3 capability & mutex guards.
- **Composable Guidance, Host Refiner Residency & Reproducible Metadata**:
  - Added composable base-H3 guidance (`--guidance` & `--slg`), host text-refiner residency (`--refiner-residency host`, saving ~1.5 GiB VRAM on LoRA renders), and reproducible render metadata (`--metadata embed|sidecar|none`).
- **Unpruned Comfy-Org H3 Checkpoints, Diagnostics & Safe-Path Staging**:
  - Enabled direct loading of unpruned Comfy-Org H3 checkpoints (`minimax_h3_{fl2va,ref2va}_{bf16,int8_convrot}`) via load-time rank-8 AdaLN projection, added `tela doctor --json` CUDA kernel-image diagnostics (`kernel_image_ok`), and extended Windows non-ASCII safe-path staging to `--dub`, `--extend`, and `--from`.

### Full-Stack Clean Architecture Refactoring (Backend Layered Architecture & Frontend Native ES Modules)
- **Backend Layered Decomposition (`studio/core`, `studio/catalog`, `studio/schemas`, `studio/runtime`, `studio/compilers`, `studio/services`, `studio/routes`)**:
  - Decomposed the 16,668-line `studio/app.py` monolith into a strictly unidirectional layered architecture while keeping a 199-line backward-compatible `studio/app.py` facade.
  - Introduced composable Pydantic request mixins, a `DEPRECATED_FIELD_ALIASES` schema migrator, and `TASK_REGISTRY` for unified task dispatch.
- **Frontend Native ES Modules (`studio/static/index.html`, `studio/static/css/*`, `studio/static/js/*`)**:
  - Decomposed the 14,065-line HTML monolith into a 3,450-line HTML shell + 3 modular CSS stylesheets + 11 zero-build Native ES Modules (`core`, `components`, `workspaces`, `modals`).
  - Added `StudioStore` transaction batching, a 3-guard `BindingEngine`, keyed `AbortController` preview cancellation, `<script type="importmap">`, and `/static/` `Cache-Control: no-cache`.
- **Self-Updater Atomic Cleanup (`studio/updater.py`)**:
  - Enhanced the self-updater with atomic whitelisted orphan-file and empty-directory pruning across upgrades and rollbacks.

---

## v0.4.15 (2026-12-14)

### Community PR #42 & Multi-Route Fast Downloader, Gallery Pagination, Storyboard Raw Refs, SelfLift Refine, Auto-Save Settings & Prompt Editor
- **Community PR #42 & Concurrent Model Downloader ([PR #42](https://github.com/panxxpan/Tela-H3-Studio/pull/42), thanks [@pokedo0](https://github.com/pokedo0))**:
  - Merged multi-route download source selector (`auto` / `hf_mirror` / `huggingface` / `modelscope`) with persistent config (`model_download_source`), stdlib 8-connection HTTP Range downloader (`studio/fast_hf_downloader.py`) with resume bitmap & same-source SDK fallback, and official HF source for Singularity.
- **Gallery Pagination, Stage Clear Preview & Brand Favicon ([Issue #40](https://github.com/panxxpan/Tela-H3-Studio/issues/40), [#38](https://github.com/panxxpan/Tela-H3-Studio/issues/38), thanks [@YN-WeiWei](https://github.com/YN-WeiWei), [@34262315716](https://github.com/34262315716))**:
  - Removed the 24/40 cap in `GET /api/gallery` (now supporting up to 500 items and optional `page` / `page_size` pagination) and added client-side pagination controls (`12` per page per tab).
  - Added **Clear Preview** across all 4 stages (`swap`, `video`, `image`, `upscale`) to clear media playback and restore empty placeholders without touching files on disk.
  - Added vector favicon (`studio/static/favicon.svg`, `/favicon.ico`) and registered it in updater/release manifests.
- **ComfyUI `unet` / `checkpoints` DiT Scan, Pillow Dependency & Visible VRAM Strategy ([Issue #37](https://github.com/panxxpan/Tela-H3-Studio/issues/37), [#35](https://github.com/panxxpan/Tela-H3-Studio/issues/35), [#39](https://github.com/panxxpan/Tela-H3-Studio/issues/39), thanks [@34262315716](https://github.com/34262315716), [@MarsSovereign](https://github.com/MarsSovereign))**:
  - Scanned `models/unet/` and `models/checkpoints/` alongside `diffusion_models/` with resolved-path deduplication; updated `resolve_model_cli_spec()` to emit absolute paths for non-`diffusion_models/` entries.
  - Added `pillow>=10.0.0` to `requirements.txt` and `studio/bootstrap.ps1`, plus clearer missing-Pillow logging in `_color_match_image()`.
  - Added `_enrich_vram_plan_policy()` to surface exact emitted runtime flags (`--vram-budget`, `--qkv-chunk`, `--preload-codecs`, `--gpu-limit`, auto per-stage offload) directly inside the VRAM status bar in Beginner and Pro modes.
- **Storyboard Raw References, SelfLift `refine` & Built-in Recipe Canvas Preservation ([Issue #44](https://github.com/panxxpan/Tela-H3-Studio/issues/44), [#41](https://github.com/panxxpan/Tela-H3-Studio/issues/41), [#43](https://github.com/panxxpan/Tela-H3-Studio/issues/43), thanks [@MarsSovereign](https://github.com/MarsSovereign), [@wanshengvip-svg](https://github.com/wanshengvip-svg), [@pokedo0](https://github.com/pokedo0))**:
  - Exposed global (`shotsRefs` → `--ref`) and per-shot (`sh.ref[]`) raw reference image uploads in Storyboard (`--shots`) with `ref2va` role routing and full UI removal/preview chips.
  - Unlocked `--shots` + `--latent-upscaler` on `tela v0.5.20+`, added L3 `latent_upscaler_split_window_mutex` guard (with one-click switch to `refine`), omitted `single_pass_lock_wf` when `split` is requested, and computed live Pass-2 Refine step estimates (`max(min(steps, 4), ceil(steps * denoise))`).
  - Built-in Pro recipes (`r.builtin`) now default to `preserveCanvas: true` while custom saved recipes restore saved canvas geometry.
- **Auto-Save Settings on Close, Workspace Persistence & Prompt Expand Editor**:
  - `#settingsModal` now snapshots values on open and auto-saves dirty changes on `×` / backdrop / `Esc` close (with an explicit **Discard** button).
  - Persists reusable workspace tuning parameters in `localStorage` (`tela.ui.workspace_prefs.v1`) across reloads without storing ephemeral uploaded file paths, paired with a **Reset Workspace Defaults** button.
  - Added `#promptExpandModal` (`⤢ Expand`) for all prompt inputs (including dynamic Storyboard shot textareas) with real-time 2-way sync, `@` autocomplete, character/`||` beat counters, and `Ctrl+Enter` shortcut.

---

## v0.4.14 (2026-12-13)

### Exact 5s Reference Video Duration Preservation & True OS CSPRNG Random Seeds
- **5-Second Reference Video Duration Fix (`studio/app.py`, `studio/static/index.html`)**:
  - Updated `SwapGenReq.start_sec`, MCP `run_swap` default, and Beginner/Pro Swap `#bSwapStart`/`#pSwapStart` from `4.0` to `0.0`, with automatic clamping on uploaded `swapVid` assets (`<= 5.5s -> 0.0`, or auto-shifted back when `< 5.17s` remains).
  - Updated Swap `preview_5s` FFmpeg slicing from `-t 5.1` (122–123 frames floored by MiniMax-H3's `17k + 5` grid to `107 frames / 4.46s`) to exact `-frames:v 124 -t 5.18`.
  - Added `_calc_h3_tail_pad_frames()`, `_pad_video_tail_frames()`, and `_trim_video_to_exact_frames()` to temporarily tail-clone non-`17k + 5` sources (e.g., exact `5.00s / 120 frames`) up to `124 frames` across Swap (compatible with `blur_mode`) and Video Inpaint (`canvas_path` + video `mask_path`, preserving native non-24fps FPS), then atomically trim the generated output back to exact `orig_frames` and record real probed `duration`/`frames` in `.meta.json`.
- **True OS CSPRNG Random Seed Resolution (`studio/task_queue.py`, `studio/app.py`, `studio/static/index.html`, `locales/*.json`)**:
  - Replaced hardcoded Swap seed `1489` in UI, payload builder, `SwapGenReq`, and MCP `run_swap` with `-1` (random), and unified `#psSeed` / `#puSeed` labels as `随机种子 (-1随机)`.
  - Replaced stdlib `random.randint` in `expand_batch_seeds()` with `secrets.randbelow` (OS CSPRNG) while preserving its return contract, added `_resolve_runtime_seed()`, resolved distinct positive seeds in `_enqueue_render_batch()` and across all 4 workers (`image`, `video`, `swap`, `upscale` — ensuring standalone SeedVR2 emits `:seed=<N>` while deterministic RelayVSR omits it), assigned distinct per-shot CSPRNG seeds in storyboard `shots.json`, surfaced resolved `seed` in stage metadata bars, and preserved `params["seed"] = -1` for parameter reuse.
- **Verification**:
  - Verified with `SeedAndFiveSecondDurationFixTests` (including real FFmpeg 9.0.2 `120f -> 124f -> 120f` round-trip and blur-filter padding), 150/150 Python unit tests, 16/16 Node UI tests (`tests/i18n.test.cjs`), `tools/audit_i18n.py --json` (0 missing), and headless Chrome UI screenshot inspection.

---

## v0.4.13 (2026-12-12)

### `sfumato-ai/tela v0.5.20` Adaptation, Independent SelfLift Layer (`3D-Conv v1` / `LMS v0.1`) & Sequential Pixel Upscale Chaining
- **Upstream `tela v0.5.20` Capabilities & Diagnostics (`studio/app.py`, `studio/model_registry.py`)**:
  - Updated `STUDIO_VERSION` to **`0.4.13`** and `BEST_TELA_VERSION` to **`0.5.20`**, preserving additive `tela doctor --json` capability flags (`relayvsr_x4`, `latent_upscaler`, `selflift`, `controlnet`, `dial`, `ref_match_max`, `ref_prompt_only`, `spark_reblock_reuse`, `turing_sm75`, `shots_upscaler_fixed`).
  - Enabled Turing (`sm_75`) support on `tela v0.5.20+` while strictly gating `--quant attn=fp8` to Ada+ (`sm_89+`), added **RelayVSR ×4** (`relayvsr-x4`, paired with ×4 Flash VAE inspection), **Fun ControlNet-Union v2** (`--controlnet` + `--control`, block/tensor header validator, NVFP4/Remake/StepCache mutex guards), **Steering Vectors (`--dial`)** multi-item stacking (`strength` + `:hold`), `--ref` modifiers (`:match`, `:max`, `:prompt`), `--spark-reblock-reuse`, unblocked storyboard `--shots --upscaler` on `v0.5.20+`, and Windows ASCII-safe staging for all new `v0.5.20` file paths.
- **Independent SelfLift Latent Upscaler Layer & Strict Two-Pass Execution Pipeline**:
  - Split **`H3 3D-Conv v1`** (`latent_upscaler_3d_conv`) and **`H3 LMS v0.1`** (`latent_upscaler_lms_v01`) into independent pick-one catalog entries, Model Manager packages, and scanner variants (`available_latent_upscalers`).
  - Promoted **Latent Upscaler (`SelfLift`)** to its own default-OFF layer strictly preceding Post-Render Pixel Upscaling in Pro Video (`05` before `06`), Pro Swap (`04` before `05`), and Beginner Video/Swap workspaces, with automatic step splitting (`S1+S2`, `4→3+1`, `6→4+2`, `8→6+2`, `15→10+5`, `25→17+8`) and clear mode labels (`split（换模型二采）`, `refine（同模型二采）`, `upscale_only（纯放大）`).
  - Added automatic **2-pass sequential chaining** (`Pass 1: generate + --latent-upscaler` → VRAM freed on exit → `Pass 2: -i <stage2_tmp.mp4> --upscaler <spec>`) across `compile_video_plan()`, `compile_swap_plan()`, `_worker_gen_video()`, and `_worker_gen_swap()`, including 3-stage resolution previews, non-blocking `>4K` warnings (`chained_lu_upscaler_highres_warn`), and automatic temp file cleanup.
- **UX Polish, Bound-File Hints & Clean Pro Folding (`studio/static/index.html`, `locales/*.json`)**:
  - Kept ControlNet and Steering Vector (`Dial`) controls Pro-only, default-OFF, and folded by default so Beginner workspaces stay clean; auto-selected installed SelfLift variants when toggling on, targeted field error highlights to avoid highlighting `S1`/`S2` on missing checkpoints, and added live bound `.safetensors` filename/size/precision hints (`.pth` unsupported note).
  - Verified with `tests/test_v0520_adaptation.py`, `tests/test_v051_features.py`, `tests/test_i18n.py`, `tests/i18n.test.cjs`, `tools/audit_i18n.py`, and headless Chrome visual checks.

---

## v0.4.12 (2026-12-12)

### Community PRs (#31–#33), Extra Model Dirs (#34), Upload Dedup (#30), Custom W×H, Docked HW HUD & H3-Image Prompt Guide
- **Community PR Integrations & Audit Fixes**:
  - **Model Manager Calibration & Scan Separation ([PR #31](https://github.com/panxxpan/Tela-H3-Studio/pull/31), thanks [@98jinshanshan](https://github.com/98jinshanshan))**: Separated Model Manager calibration (`重新校准`) from local folder scan actions (`关联 / 扫描目录`) with dedicated clear controls and trilingual UI labels.
  - **Per-Mode Model Readiness Strip ([PR #32](https://github.com/panxxpan/Tela-H3-Studio/pull/32), thanks [@98jinshanshan](https://github.com/98jinshanshan))**: Surfaced per-mode checkpoint/encoder/VAE readiness status right above Run & Queue actions, added download result summaries, and covered readiness validation in `tests/test_model_readiness.py`.
  - **Swap Onion Skin Comparison Mode ([PR #33](https://github.com/panxxpan/Tela-H3-Studio/pull/33), thanks [@wangqianreally](https://github.com/wangqianreally))**: Added interactive Onion Skin overlay comparison alongside side-by-side and curtain swipe modes, with dual opacity sliders, synchronized playback controls, and trilingual localization (line-ending normalized and audited for conflict-free integration).
- **Multi-Directory Extra Model Roots ([Issue #34](https://github.com/panxxpan/Tela-H3-Studio/issues/34), thanks [@jerryYuX](https://github.com/jerryYuX))**:
  - Added configurable `extra_model_dirs` list in **Settings** and **Model Manager** (`POST /api/settings`) enabling read-only multi-root weight discovery across external drives and folders without duplicating or hardlinking model files.
- **Upload SHA-256 Deduplication & Storage Cleanup ([Issue #30](https://github.com/panxxpan/Tela-H3-Studio/issues/30), thanks [@chenfanjey](https://github.com/chenfanjey))**:
  - Added SHA-256 content-hash deduplication on uploads (`uploads/`), storage usage audit endpoints, and safe orphan-file cleanup that protects every asset referenced by active queue items or history records.
- **Custom Output Resolution (`W × H`) Across Video, Swap & Image**:
  - Added 32px-aligned custom `width × height` inputs across **Video**, **Character Swap**, and **Still Image** workspaces with instant `⇄` landscape/portrait flip, live MP calculation, L3 extreme-MP guards, MCP schema fields, and `.meta.json` workspace restoration.
- **UI/UX Layout Architecture Overhaul & Community Workflow Tools** *(inspired by WeChat community workbench contributions)*:
  - Locked sticky layout offsets (`--topbar-h`, `--rail-h`, `ResizeObserver`), centered `.task-tabs` permanently via symmetric 3-column CSS Grid, removed `.p-rail` horizontal scrollbars across Chinese & English, and added Light/Dark tinted header & active card highlights for expanded Pro pipeline modules.
  - Added right-docked collapsible **Hardware Monitor HUD (`#hwDock`)** featuring 100% color-coded load bars (`GPU`, `VRAM`, `CPU`, `RAM` with `ok`/`warn`/`hot` heat thresholds) and `localStorage` persistence.
  - Added task log auto-collapse on clean completion, Swap **AI Watch-Prompt (`AI 看片写词`, `/api/swap/watch-prompt`)**, video hard-cut detection (`检测切镜`, `/api/video/detect-cuts`), and **Reinhard Color Transfer (`色彩迁移`)** for Image generation.
- **Prompt Reference Guide, H3-Image-PE Expansion & Smart Submode Templates**:
  - Added top-bar (`#btnPromptGuideTop`) & per-card read-only collapsible **MiniMax H3 Prompt Reference Guide (`#promptGuideModal`)** with context-aware section auto-expansion and a dedicated **Chapter 7: H3-Image Still & Inpaint Prompt Rules**.
  - Upgraded `mode="image"` AI prompt writing & polishing (`_build_h3_image_system_prompt`) to align with **MiniMax-H3-Image-PE** still-image caption rules (strictly isolated from the H3 video skill, handling pure T2I, `<Picture 1..9>` multi-ref, `inpaint`, and `--facefix`).
  - Upgraded `fillImgTemplate()`, `fillVidTemplate()`, and added Pro Swap `结构模板` (`fillSwapTemplate()`) to generate accurate templates per submode/engine, while removing duplicate JS function definitions in `studio/static/index.html`.

---

## v0.4.11 (2026-12-11)

### Official H3 Prompt Skill, GBK↔UTF-8 Fix, 21:9 Aspect, Multi-LoRA, Storyboard Split/Re-Roll, Scheduler Presets & Log Scroll Fix
- **Bundled Official MiniMax-H3 Prompt Skill ([Issue #25](https://github.com/panxxpan/Tela-H3-Studio/issues/25))**:
  - Bundled `studio/skills/h3-prompt-writing/SKILL.md`, `references/base-en.txt`, and `references/ref-en.txt` directly inside the project (loaded strictly relative to `Path(__file__).resolve().parent`, with zero external user-home dependencies).
  - Added unified routing, prompt assembly, validation, and repair in `studio/h3_prompt_skill.py` shared by `/api/ai-write-prompt` and `/api/polish-prompt`:
    - Routes `T2VA`, `I2VA`, `FL2VA`, `L2VA` (including dynamic FL2VA routing by image count and `frame_role`) to `references/base-en.txt` only; routes `video_multiref` and `swap + h3_6section` to `references/ref-en.txt` only; keeps `image`, `viggle_edit`, `swap + concise`, and AI Vision (`analyze_media`) strictly isolated.
    - Enforces `max_tokens=3000`, validates section headers & order, keyframe alignment lines (`0.00` / `{eff_sec:.2f}`), no Markdown fences, and `||` multi-window beat counts, with 1 automatic corrective retry and surfaced UI warning toast if still imperfect.
    - Fails explicitly (HTTP 500) if any skill file is missing/empty/corrupt instead of silently falling back, and returns `skill_id`, `h3_input_mode`, `h3_guide`, and `h3_validation` metadata.
- **Chinese Windows GBK (CP936) ↔ UTF-8 Compatibility ([Issue #27](https://github.com/panxxpan/Tela-H3-Studio/issues/27))**:
  - Enabled `chcp 65001`, `PYTHONUTF8=1`, `PYTHONIOENCODING=utf-8`, and UTF-8 stdio reconfiguration across `启动Tela创作中台.bat`, `studio/bootstrap.ps1`, `run_tela.py`, `studio/updater.py`, and `studio/app.py`.
  - Added UTF-8 → GB18030 safe decoding for user config/recipe/prompt files and PowerShell firewall commands (`studio/mcp_server.py`).
  - Added automatic ASCII-safe temporary staging for non-ASCII CLI inputs (`--ref`, `--first-frame`, `--last-frame`, `--mask`, `--audio`, `--canvas`, `-i`, etc.) and serialized storyboard `@shots` JSON with `ensure_ascii=True` + pure-ASCII UTF-8 `@file` prompt staging, eliminating `No mapping for the Unicode character exists in the target multi-byte code page.` crashes on `tela <= v0.5.18`.
  - Bumped `BEST_TELA_VERSION` to **`0.5.19`** (matching upstream `sfumato-ai/tela` v0.5.19 UTF-8 manifest fix) and added actionable GBK/UTF-8 error diagnostics in `TASKS.last_tela_error()`.
- **21:9 Ultrawide Aspect Ratio Support ([PR #28](https://github.com/panxxpan/Tela-H3-Studio/pull/28))**:
  - Added 32-aligned `21:9` resolution tables across all 8 Video/Swap MP tiers (`0.38`–`2.0`) and 3 Still Image tiers (`4mp`/`8mp`/`16mp`), aspect auto-classification (`ratio >= 2.05`), MCP tool docs, and trilingual UI selectors. Thanks to **[@pokedo0](https://github.com/pokedo0)**.
- **Unlimited Multi-LoRA Stacking ([Issue #23](https://github.com/panxxpan/Tela-H3-Studio/issues/23))**:
  - Added `_normalize_extra_loras()` and repeated `--lora file:strength` compilation across Video, Swap, and Image pipelines, folding legacy `lora2` and preserving full multi-LoRA order and mount modes (`auto`/`branch`/`fold`/`ref`).
  - Added unlimited `+ Additional LoRA` rows (`#pvExtraLorasList`, `#psExtraLorasList`, `#piExtraLorasList`) in the Pro UI with L3 warnings for stacking multiple acceleration LoRAs or folding on quantized DiTs.
- **Storyboard Per-Shot Render, Chaining, Auto-Split & Lossless Concat ([Issue #13](https://github.com/panxxpan/Tela-H3-Studio/issues/13))**:
  - Added per-shot independent **Render / Re-roll Shot** actions, one-click **Chain Prev Last Frame** into the next shot's `first_frame`, and tracked per-shot output clips directly on shot cards.
  - Added `_split_storyboard_video_by_shots()` (controlled by `shots_split_export`) to split rendered multi-shot MP4s along exact 24fps cumulative frame boundaries with `.meta.json` sidecars, plus `POST /api/storyboard/concat` (`api_storyboard_concat`) supporting stream-copy concat with automatic H.264 re-encode fallback.
- **Scheduler Presets, Persistent Expert Mode, Custom Recipe Fidelity & Submode Guidance ([Issue #26](https://github.com/panxxpan/Tela-H3-Studio/issues/26))**:
  - Added `generate_scheduler_knots()` (and JS `computeSchedulerKnots()`) supporting `linear`, `simple`, `sgm_uniform`, `karras`, and `beta` presets compiled into strictly decreasing `--knots` schedules (keeping editable Custom Knots).
  - Persisted **Free Experiment (`expert_override_default`)** across restarts via `POST /api/settings`, updated `applyRecipe()` / `saveCurrentAsRecipe()` to restore exact custom checkpoints, quant/LoRA modes, `extra_loras`, `steps`, and `scheduler_preset`, and added 1-line Video submode guidance banners.
- **Live Log Auto-Scroll & Packaging Integrity Gate**:
  - Fixed live log scroll stagnation and jump-back when revealing `#logPanel` or reparenting `#taskBanner` via `overflow-anchor: none`, user scroll-up auto-pause (`logAutoScroll`), floating `#btnScrollLogBottom` button, `requestAnimationFrame` scroll synchronization, and a 2,000-line DOM node cap (`MAX_TERM_LINES`).
  - Integrated `studio.updater.validate_update_archive()` as a hard post-build gate in `tools/build_release.py` (`--verify <zip>`) and enforced atomic completeness of the 4 H3 skill files (`studio/h3_prompt_skill.py` + `SKILL.md` + `base-en.txt` + `ref-en.txt`).

---

## v0.4.9 (2026-12-10)

### Custom Duration & Comprehensive Studio ↔ `tela` Alignment Audit
- **Video Custom Duration Fix (`durCustomMode`)**:
  - Added an explicit `durCustomMode` state flag and `{ keepCustom: true }` option in `syncVidField('seconds', ...)`, eliminating the regression where choosing `Custom...` or clearing/editing values (including preset-matching numbers or empty intermediate states) snapped `#bVidDurPreset` / `#pVidDurPreset` back to a preset and hid the custom seconds input.
- **Core CLI & Path Resolution Fixes**:
  - **Inpaint `--frames` Auto-Alignment**: Automatically aligns Inpaint generation `--frames` to the uploaded canvas video frame count (`17k+5` / `4k+1` grid) when `--canvas` is probed, instead of defaulting to 5s.
  - **ComfyUI Fallback & Env Forwarding**: Preserved `TELA_MODELS` across subprocess launches (`render`, `quantize`, `refmod`) and omitted `--models <primary>` when external ComfyUI fallback roots exist so upstream multi-root discovery continues working without read/write pollution; passed `--cuda-graph auto` explicitly to match UI defaults.
  - **VAE & Text Encoder Precision Fidelity**: Emitted `--video-vae-decode` before `--quant vae-video-dec=...` so precision overrides never reset nested VAE paths; fixed global `text_quant` / legacy `text_int4` resolution precedence (`_resolve_auto_text_encoder_cli`), added full-key BF16/INT8 text-encoder inspection (`inspect_text_encoder_header`), and forwarded VRAM/RAM budget flags to `_worker_build_refmod()`.
- **Upscale, Storyboard, Swap & Settings Hardening**:
  - **Standalone Upscale Artifacts & Preflight**: Synced finished upscale `output_path` across `task_queue.py`, `mcp_server.py`, and gallery/history "2× Upscale" & last-frame handoffs; aligned SeedVR2 default modifiers (`overlap=2`, `tile-overlap=64`, `noise=1.0`, emitting explicit `0` values cleanly) and F32 checkpoint `quant=bf16` support; cleaned up standalone Upscale preflight summary chips (`openPreflightModal`).
  - **Storyboard & Swap Safety**: Preserved per-shot overrides (`frames`, `seed`, `cfg`, `lora`, `sampler`, `steps`, `knots`, `shift`, `ref`), normalized bare scalar `--shift` (`X → X/3`), validated shot `steps >= 1`, reset trailing `refmod` state between shots, snapped `--pins` bounds to `17k+5` with windowed `keyframe-until` / `--ref-mask` mutex guards, detected nested CodecOPSD LoRAs, strictly validated `pcrg[:drop[:sigma]]`, stripped multi-ref audio `:suffix` tokens, and unlinked temporary blur files on swap failure.
  - **Settings & Multi-GPU Polish**: Fixed `onSwitchGpuDevice` dropdown rollback after failed switches (`active_gpu_device`), clamped stale custom VRAM/RAM budgets on unrelated Settings saves, raised MCP `submit_video` `seconds` bound to `600`, and updated updater core file lists.

---

## v0.4.8 (2026-12-10)

### Pipeline-Integrated Chained Upscaling & Guardrails
- **Dedicated Pro Pipeline Steps (`#pv-5`, `#ps-4`, `#pi-4`)**:
  - Promoted post-render `--upscaler` into first-class Pro pipeline rail & step cards (`05 高清超分` in Video Generation; `04 高清超分` in Character Swap and Still Image), featuring a one-click toggle switch (native zero-stacked-VRAM Hard Deload), live output resolution preview (`W×H → 2W×2H` / `4W×4H`), and full per-engine fine-tuning (**RelayVSR** `detail` + `interval`; **SeedVR2** `color-fix` + `tile`).
  - Added Beginner mode live resolution badges (`#bSwapUpRes`, `#bVidUpRes`, `#bImgUpRes`) synchronized across Pro/Beginner workspaces, workspace preset restoration (`applyMetaParamsToWorkspace`), and quick-fix patching (`applyFixPatch`).
  - Preserved the standalone **AI Upscale (`#tab-upscale`)** tab and stage/history `"2× Upscale"` handoff buttons for rapid cherry-picking workflows.
- **Multi-Shot Storyboard Compound Guard & Output Metadata**:
  - Added L3 hard conflict `shots_chained_upscaler_compound` when enabling chained `--upscaler` on multi-shot `--shots` storyboards (preventing upstream per-shot resolution compounding `2×→4×→8×`).
  - Wired `upscaler_interval` across `ImageGenReq`, `VideoGenReq`, and `SwapGenReq`, and added `_resolve_actual_output_size()` so `.meta.json` and finished task metadata record the actual upscaled dimensions alongside `base_size`.

---

## v0.4.7 (2026-12-10)

### Upstream Engine Adaptation (`sfumato-ai/tela` `main` — RelayVSR & SeedVR2)
- **Native `--upscaler` Support (`RelayVSR` & `SeedVR2`)**:
  - Adapted backend (`studio/app.py`, `studio/model_registry.py`) and UI (`studio/static/index.html`) for upstream `tela` `main` (`v0.5.18`, ABI v5) native super-resolution (`--upscaler`).
  - Added the standalone **AI Upscale (`高清超分`)** workspace tab (`#tab-upscale`), invoking `-i <path> --upscaler ...` directly without spurious `--checkpoint` or `--prompt` flags while preserving original video FPS and audio tracks.
  - Added optional post-render **chained `--upscaler`** controls inside **Video**, **Character Swap**, and **Still Image** workflows, plus one-click `"2× Upscale"` handoff buttons in stage result previews and gallery/history cards.
  - Added **Model Manager** catalog entries, file-header inspectors, and install bundles (`upscale`, `upscale_relayvsr`, `upscale_seedvr2_3b`, `upscale_seedvr2_7b`).
  - Hardened `_build_upscaler_cli_spec()` to emit exact matched `filename` / nested paths (e.g., `relayvsr_x2_int8_convrot.safetensors`) instead of bare aliases that collide with `diffusion_models/relayvsr/` subdirectories, distinguish SeedVR2 `3b` vs `7b` by `family + variant`, handle Windows drive-letter `:vae=` paths safely, and align upstream defaults (`detail=1.0`, `interval=15`).
- **`res_2s` Sampler, `--ram-budget`, `--spill-dir` & `4:3` Image Preset**:
  - Added `res_2s` to the sampler selector with `tela_caps`-backed L0 version/capability validation and beginner preset gating.
  - Added host `--ram-budget` (`auto` / Custom GB) and `--spill-dir` NVMe spill directory settings (`set-general`) plus CLI injection in `select_quant_and_lora_flags()`.
  - Added `4:3` aspect support to `IMAGE_SIZE_MAP` (`4MP / 8MP / 16MP`) and case-insensitive megapixel lookup.

### Settings, Memory Limit & Reference Preview Fixes
- **Custom VRAM Limit & Memory Planner**:
  - Fixed Settings validation (`#cfgVramCustomGb`) rejecting `NaN`, `Infinity`, negative, and out-of-range GB values cleanly; normalized config fields on load (`load_config()`); fixed Multi-GPU selector overwriting unsaved Settings inputs; synced `#mgrDirInput` and persisted `#cfgMcpPort` on Settings save; routed `"Check Updates"` inside `#updateModal` properly via `switchSettingsTab('update')`.
  - Fixed `vram_policy="low_vram"` precedence inverting against explicit `vram_budget_mode`, fixed 16 GB GPUs in `"high"` mode silently clamping to `--vram-budget 12gb`, and eliminated false `commit_tight` warnings on 32 GB RAM hosts caused by passing raw empty `req.text_encoder` instead of the resolved installed text encoder.
- **Full Aspect-Ratio Reference Previews**:
  - Updated `.ref-chip img`, storyboard mini drops (`.drop.shot-mini-drop img`), and queue thumbnails (`.td-thumb`) to `object-fit: contain` so vertical, landscape, and square uploaded references display completely without cropping.

### Stability, CUDA 13, Launcher & Frontend Audit Fixes
- **Launcher, Port Probe & Windows Encoding**:
  - Fixed `studio/bootstrap.ps1` `Install-PortablePython` capturing `get-pip.py` stdout into `$PyExe` on clean Windows PCs with no system Python.
  - Replaced `socket.connect_ex` with real `socket.bind` in `run_tela.py` and `studio/app.py` to avoid selecting Windows excluded/reserved ports.
  - Fixed CP936 mojibake in PowerShell folder picker (`[Console]::OutputEncoding = UTF8`), non-UTF-8 `tela doctor --json` probing with Chinese paths, and non-ASCII temp fallback staging dirs.
- **CUDA 13 & Model Resolution**:
  - Fixed CUDA 13 runtime discovery (`site-packages/nvidia/cu13/bin/x86_64`), version-aware CUDA 12/13 conflict masking, non-destructive `refresh_windows_path()`, and `COMFYUI_MODELS` preservation across `tela` subprocess calls.
  - Fixed nested relative paths for RefMods, non-ASCII RefMod build filename collisions/traversal guards, truncated weight files masking valid fallback copies, `api_download_bundle` & `resolve_dwd_adapter` fallback-root scans, quantizer path-traversal checks, and ComfyUI importer relative-path lookups.
- **Pipeline, Queue, MCP & Frontend Integrity**:
  - Masked `llm_api_key` and `mcp_lan_token` in `/api/settings` responses; added thread locks + unique temp files for JSON persistence; protected oldest backup from pruning during rollback; fixed MCP port-bind failures falsely returning HTTP 200; fixed UAC firewall helper exit codes; aligned MCP `list_history` `"failed"`/`"canceled"` status filter values.
  - Fixed locked `TASKS.history` deque iteration, mid-render `run_tela_doctor()` pollution, atomic `_enqueue_render_batch` pre-checks, Video Inpaint forwarding video/audio `--ref` flags, Swap temp `*_orig_ref.mp4` cleanup & early RefMod validation, Storyboard numeric parsing & negative prompt preservation under `shots_follow_first`.
  - Fixed WebUI non-destructive `loadStatus()` refresh, `_findSameFamilyLoraForRole('auto')`, RefMod `0` strength & Beginner/Pro sync, `buildTaskPayload()` submode & shot-mode isolation, `submitGeneration()` upfront preflight checks, `startTaskWatch()` pause/handoff overlap guards, async `applyFixPatch()` beat-split + `audio_mode` sync, 9-image `vidMulti` cap + Clear controls, `applyMetaParamsToWorkspace()` media restoration, `extractLastFrameToVideo()` dimensions, `invalidateParsedComfy()`, and `#thSelAll` / `#bSwapOptsRow` UI consistency.

---

## v0.4.6 (2026-12-10)

### Fixed & Improved
- **Multi-Item Queue Right-Side Gallery & Stage Refresh**:
  - Added monotonic `completion_seq` and sanitized `last_completed` tracking inside `BatchQueueController` (exposed via `/api/status` and deduplicated SSE `queue_event: "done"` broadcasts) so rapid `<1ms` transitions from item `i` to item `i+1` never hide completed items from listeners.
  - Added `refreshGallerySafe()` and `syncGalleryForCompletedTask()` in the frontend so every intermediate queued completion updates the right-side Gallery, Stage player, and History drawer immediately, while trailing queue failures or cancellations still trigger a fallback Gallery refresh and show a single notification per failed item.
  - Hardened `submitGeneration()` against double-submission and redundant SSE teardown, restarted queue watchers cleanly on `toggleQueuePause()` resume and `loadStatus()` idle-pending detection, and raised the Gallery display limit from `12` to `24` cards.
- **Multi-Item Queue Output Saving, Collision Prevention & Non-ASCII Windows Paths**:
  - Added ASCII-safe temporary staging (`_safe_tela_io_dir`, `_prepare_render_out_path`, `_finalize_render_out_path`) for `tela.exe` outputs, `@shots`, and unique per-task Swap guide videos so Chinese or non-ASCII `out_name` and install directories no longer fail Windows `tela.exe` UTF-8 CLI argument parsing.
  - Extended `resolve_out_path()` `_1`/`_2` collision auto-incrementing to empty `out_name` (`auto_name`) fallbacks while preserving non-matching dot suffixes (such as `hero.v2`).
  - Deep-copied queued batch payloads (`req.model_copy(deep=True)`), reused cached GPU `doctor` metadata when a queued render is active (`QUEUE_CTRL.is_any_busy()`), and preserved continuing batch logs in `latest_debug.log`.

## v0.4.5 (2026-12-09)

### Added & Upgraded
- **Full `tela v0.5.9–v0.5.18` Compatibility**:
  - **Ampere/Ada NVFP4-AWQ Qwen3-VL (`#164`, `tela >= 0.5.11`)**: Unlocked `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` (`text=nvfp4` bf16-dequant) on RTX 30/40 (`sm_86`/`sm_89`) in model inspection, Model Manager bundles, and L0/L6 validators while keeping `text=nvfp4a8` exclusive to RTX 50 Blackwell (`sm_120+`).
  - **Storyboard Shot `--first-frame` / `--last-frame` + `--ref` (`#163`, `tela >= 0.5.13`)**: Lifted the `shot_ref_frame_mutex` hard block on `tela >= 0.5.13` while preserving strict L0/L3 protection for `v0.5.1–v0.5.12`.
- **Multi-Reference Mouse Drag-to-Reorder ([Issue #22](https://github.com/panxxpan/Tela-H3-Studio/issues/22))**:
  - Added unified drag-and-drop sorting (`⋮⋮` handle + `↑`/`↓` buttons, custom drag MIME ignoring OS file drops) across Image Gen refs (`<Picture 1..9>`), Video Multi-Ref items, Swap extra refs, and RefMod compiler draft assets, automatically renumbering `<Picture N>` tags and syncing generated CLI preview.

### Fixed & Improved
- **Storyboard Pika Follow-Shot-1 Lock & Mode 2 Routing**:
  - Routed Storyboard Mode 2 (`RefMod` / `--ref`) to `ref2va` cleanly, added cross-role same-family LoRA preservation (`_findSameFamilyLoraForRole` / `allow_same_family_role_map`) across submode switches and `"Last Frame → Next Clip"`, and added **"Follow Shot 1 sampling settings"** (`shots_follow_first=True`) so Shot 2+ keep Pika 6-step / fast-step sampling instead of falling back to 25-step native denoising.
- **RefMod Disk Deletion & String Normalization**:
  - Added `DELETE /api/refmods/{refmod_name}` and `POST /api/refmods/delete` with strict path-traversal and external-root read-only guards, added RefMod deletion buttons and file management rows inside the RefMod bar & modal, and normalized string-typed `sh.refmod` fields from imported JSON so strengths can be adjusted or removed reliably.
- **Community Issues Resolved (`#14`, `#16`, `#18`, `#19`, `#20`, `#21`, `#22`)**:
  - **[Issue #19](https://github.com/panxxpan/Tela-H3-Studio/issues/19)**: Set `CUDA_DEVICE_ORDER=PCI_BUS_ID` on Studio startup and inside `doctor --json` / `render` subprocesses so `--device` ordinals always align with `nvidia-smi`.
  - **[Issue #18](https://github.com/panxxpan/Tela-H3-Studio/issues/18) & [Issue #21](https://github.com/panxxpan/Tela-H3-Studio/issues/21)**: Added a shared Tsinghua -> official PyPI fallback helper (`_pip_install_with_pypi_fallback`) for download SDK installation and added direct `https://huggingface.co` fallback after `https://hf-mirror.com` failures with SSL/proxy hints.
  - **[Issue #16](https://github.com/panxxpan/Tela-H3-Studio/issues/16)**: Removed automatic `flatten_subfolders_with_hardlinks()` writes from ComfyUI onboarding, settings save, and download completion; replaced with read-only recursive scanning (`scan_models_directory`) and direct nested CLI spec resolution (`resolve_model_cli_spec`).
  - **[Issue #20](https://github.com/panxxpan/Tela-H3-Studio/issues/20)**: Added stdlib image dimension + EXIF rotation probing in `probe_media_file()` + `/api/upload` (with browser `<img onload>` fallback), auto-switched Video aspect ratio on single/first/last image uploads and stage handoffs, eliminated forced landscape cropping on `.drop-thumb` and `.gal-th`, and enriched `/api/gallery` items with orientation/dimensions.
  - **[Issue #14](https://github.com/panxxpan/Tela-H3-Studio/issues/14)**: Sorted current-bundle required models to the top of `mgrCatalogList` with `"Required"` badges and `category/filename` paths, auto-expanding Model Manager details when required files are missing.

### Contributors & Acknowledgments
Special thanks to everyone who contributed issue reports, root-cause diagnostics, feature suggestions, and testing for `v0.4.5`:
- **[@yishiqwq](https://github.com/yishiqwq)** ([Issues #18](https://github.com/panxxpan/Tela-H3-Studio/issues/18), [#19](https://github.com/panxxpan/Tela-H3-Studio/issues/19), [#20](https://github.com/panxxpan/Tela-H3-Studio/issues/20))
- **[@vstone2024](https://github.com/vstone2024)** ([Issue #22](https://github.com/panxxpan/Tela-H3-Studio/issues/22))
- **[@madisonTc](https://github.com/madisonTc)** ([Issue #21](https://github.com/panxxpan/Tela-H3-Studio/issues/21))
- **[@eokoo](https://github.com/eokoo)** ([Issue #16](https://github.com/panxxpan/Tela-H3-Studio/issues/16))
- **[@dj1394](https://github.com/dj1394)** ([Issue #14](https://github.com/panxxpan/Tela-H3-Studio/issues/14))
- And thanks to **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)** for continuous upstream `v0.5.9–v0.5.18` engine improvements.

## v0.4.3 (2026-12-08)

### Added & Upgraded
- **Storyboard Dual-Mode Redesign (`Start/End + Text Cuts` vs `Multi-Image Pack (RefMod)`)**:
  - Split Storyboard across Beginner and Pro workspaces into two clean sub-modes (`state.video.shotsMode`: `frames` vs `refmod`) with zero conflicting UI clutter.
  - **Mode 1 (`Start/End + Text Cuts`)**: Shows clean top opening/closing frames plus per-shot prompt, duration, `chain`, and `+ First Frame` / `+ Last Frame` mini drop-zones while hiding RefMod noise.
  - **Mode 2 (`Multi-Image Pack (RefMod)`)**: Hides frame-lock slots and puts a direct multi-file **`+ Pick Photos → RefMod`** click/drag-and-drop workflow inside every shot card, opening the RefMod compiler pre-loaded with those images and auto-mounting the finished `.safetensors` directly back onto that target shot (while keeping legacy JSON `--shots` imports backward-compatible and fixing a latent `renderRefmodLists` HTML variable bug).
- **Full `tela v0.5.2–v0.5.8 (ABI v5)` Integration (`cu134` / `cu128`)**:
  - **CUDA 13.4 + L2 Cache Hints**: Updated runtime checks (`check_cuda_runtime_details`, `_worker_fix_cublas`) to natively validate and auto-install either `cu13` (`cudart64_13.dll`, `cublasLt64_13.dll`) or `cu12` (`cudart64_12.dll`, `cublas64_12.dll`, `cublasLt64_12.dll`), and parsed `tela doctor --json` ABI v5 `build.cuda_toolkit` and `build.l2_hints`.
  - **9 Flow-Matching Samplers + Multistep Window Guard**: Added `res_multistep` (`v0.5.3+`) and `euler_ancestral`, `dpmpp_2m`, `dpmpp_2m_sde`, `er_sde`, `dpmpp_3m_sde` (`v0.5.5+`) across `VALID_SAMPLERS`, Pro Video UI selector, L0 version gates, ComfyUI `KSamplerSelect` extraction, and hard L4 enforcement of `--window-blend pin` for multistep solvers under context windowing.
  - **NVIDIA AnyFlow 2.0 & FastH3 Omni**: Added `anyflow2_h3_ref2va_33b_4step_bf16.safetensors`, `anyflow2_h3_t2va_33b_4step_bf16.safetensors` (`sfumato-ai/AnyFlow2-H3-safetensors`), and `fasth3_omniref_8step_pruned_int8_convrot.safetensors` (`FastVideo/FastH3-Omni-Comfy`) to `MODEL_CATALOG`, added the **AnyFlow2 4-Step** built-in recipe card in a clean 3×2 grid, and added LyCORIS LoKr (`.lokr_w1`, `.lokr_w2`) inspection support.
  - **Multi-Speaker Audio (`<Audio 1..16>`), Multi-Video Windowing, `:w<spec>`, `--pins none,0` & `3 GB` VRAM Floor**: Lifted `multiref` audio cap from `1` to `16` (auto-switching `--audio forced` → `generate`), enabled windowed multi-video + `:w<spec>` per-window ref scoping on `tela >= 0.5.5`, added `none`/`off`/`-`/`x` token support to `parse_and_validate_pins`, and lowered Settings custom `--vram-budget` floor to `3.0 GB` on `tela >= 0.5.7`.

## v0.4.1 (2026-12-07)

### Fixed & Improved
- **Full-Duration (`5s–120s+`) Multi-Ref Anti-Repetition Fix**:
  - **Root cause**: When `--window-frames` was omitted under `--vram-budget` (either auto-injected on 6–16 GB GPUs or triggered dynamically by 5+ reference images + `15–20s` frames), `tela.exe` silently enabled internal MultiDiffusion context windowing and repeated the single-beat prompt across every window (`using the full prompt for all N windows`).
  - **Fix (`≤22s`)**: Accurately calibrated multi-ref load (`estimate_tela_single_pass_gb`, `resolve_effective_vram_budget_gb`), passed an explicit single-window lock `--window-frames <ceil_17k+5>` whenever block streaming fits safely (eliminating silent engine auto-windowing while preserving `--vram-budget` offloading and keeping multi-video / inpaint / shots untouched), and downgraded optimistic green banners when single-pass VRAM cannot fit.
  - **Fix (`>22s`, `30s–120s+`)**: Updated `_detect_requested_window_beats` & frontend `aiVideoPrompt` to automatically plan progressive `||` beats (`recommend_long_video_beats`, `≤209f` / ~8.7s per window), upgraded L4 `>22s` single-beat renders and oversized windows (`wf > 532f`) to preflight guards with one-click `"AI 按时长自动拆 || 分段"`, and added runtime `TaskManager.log` alerts if `tela.exe` triggers auto-windowing.
- **Beginner Mode Swap Anti-Bleed Softening (`blur_mode`)**: Added the `Source Anti-Bleed Softening` (`原片防残留柔化`) selector into Beginner Mode Swap, kept bidirectionally synchronized with Pro Mode (`syncSwapField`), Ref2VA/Viggle visibility, AI polish payloads, and `.meta.json` preset reuse.
- **Drag-and-Drop Asset Upload Fix ([Issue #12](https://github.com/panxxpan/Tela-H3-Studio/issues/12))**: Prevented global browser `file://` navigation when dragging images, videos, audio, RefMods, or ComfyUI JSON files onto the UI, and bound dashed drop zones directly to `/api/upload` with type validation. Special thanks to **[@eokoo](https://github.com/eokoo)** for reporting Issue #12.

## v0.4.0 (2026-12-07)

- **Full `tela v0.4.22–v0.5.1 (ABI v4)` Feature Integration & Conflict Guards**:
  - **4-bit Qwen3-VL Text Encoders & Local Quantization**: Added `qwen3vl_int4` (14.73 GB W4A8, RTX 30/40/50) and `qwen3vl_nvfp4_awq` (15.69 GB, Blackwell) to **Models**, header inspection (`w4a8`, `nvfp4`, `nvfp4_awq` with `sm_120+` gate), Settings `text_quant` selector (`auto | w4a8 | int4 | int8 | nvfp4a8`), and `text_encoders` support in local INT4/NVFP4 quantization.
  - **Viggle Remake Light Weights & Zero-PNG RefMod**: Added `dit_viggle_remake_swap/edit` `INT4` (`11.78 GB`) and `NVFP4` (`12.83 GB`) checkpoints with automatic precision-matched bundling, and allowed running RefMod (`--refmod`) on Viggle Swap/Edit without raw PNG uploads while enforcing raw-PNG `--pins` count alignment.
  - **Multi-Video Co-Star (`<Video 1..16>`), Video/Still Inpaint + `--facefix` & `--shots` Storyboard**: Added 5-mode Video switcher (`Text/Single`, `Multi-Ref`, `FL2VA`, `Storyboard --shots`, `Inpaint`), 2-mode Image switcher (`Text/Multi-Ref`, `Inpaint / FaceFix`), automatic canvas audio preservation on Video Inpaint, automatic `Ref2VA` + `Pika` routing for Still Inpaint, `warmup[:steps[:carry]]` window blending, and L0–L4 mutual-exclusion checks.
  - **RefMod Module Compiler & ComfyUI Multi-Root Discovery**: Added `POST /api/refmod` modal compiler, `refmods/*.safetensors` scanning, `--gpu-limit` power duty selector, `tela doctor --json` ABI v4 parsing, and MCP schema extensions with bare-name security guards.
- **Latest Full GPL FFmpeg Upgrade & Persistent Windows `PATH`**: Replaced older FFmpeg binaries with the latest `BtbN/FFmpeg-Builds` `win64-gpl` static archive (`ffmpeg`, `ffprobe`, `libx264`, `libx265`, `aac`) via mirrored multi-source streaming extraction and automatic `HKCU\Environment\Path` registration + `WM_SETTINGCHANGE` broadcast.
- **Dark Mode, Tabbed Settings & Traditional Chinese UI ([PR #11](https://github.com/panxxpan/Tela-H3-Studio/pull/11))**: Added an accessible **Light / Dark / Follow System** theme engine with top-bar toggle (`tela.ui.theme`), reorganized the long Global Settings dialog into 4 focused tabs (**Models & VRAM**, **AI & FFmpeg**, **MCP & Theme**, **Updates**), and merged **繁體中文** localization expanded to full `v0.4.0` coverage (`简体 | 繁體 | EN`).
- **Upstream Community Fixes ([Issue #7](https://github.com/panxxpan/Tela-H3-Studio/issues/7), [PR #10](https://github.com/panxxpan/Tela-H3-Studio/pull/10), [PR #11](https://github.com/panxxpan/Tela-H3-Studio/pull/11))**: Fixed `lora_lightx2v_fl2va_8step` primary filename (`minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors`), added `max_completion_tokens` / `temperature` compatibility across all 4 LLM endpoints, ensured Swap AI prompt expansion placement and video autoplay controls, and added Traditional Chinese localization support (`@BIGWOO`).

---

## v0.3.9 (2026-12-06)

- **Two-List Task Center (`Batch Queue` + `History`), Multi-Draw Seed Modes & Custom Output Subfolders**: Added modular `studio/task_queue.py` and a slide-over **Task Center** drawer (`Queue` pill in the top bar) separating active/queued renders (**Batch Queue**: serial single-GPU worker, move up/down, pause/resume subsequent items, stop active, clear pending, `+ Queue` button, `×1..×10` batch draw with **Random / Incremental / Locked Same Seed** strategies, and optional sanitized `out_name` subfolder naming with `_1/_2` auto-increment) from persisted **History** (`studio_task_history.json`, up to 500 atomic records, filter/search, 1-click rerun, unified parameter refill into workspace, batch delete/clear). System maintenance tasks (`download`, `env_fix`, `quantize`, `update`) stay strictly mutually exclusive from renders, and `studio_task_history.json` is protected in `.gitignore`, `studio/updater.py`, and `tools/build_release.py`.
- **1-Click Last Frame → Next Video Continuation ([Issue #6](https://github.com/panxxpan/Tela-H3-Studio/issues/6))**: Added `POST /api/extract-last-frame` (path-scoped to `outputs/videos` & `outputs/swaps`, two-stage FFmpeg `-sseof -1.0` + `reverse` exact tail extraction to ASCII PNG in `outputs/uploads`) and **Last Frame → Next Clip** buttons in the Video stage, Character Swap stage, and completed History entries (plus MCP tool `extract_last_frame`), loading the extracted frame directly into Video Generation (FL2VA first frame or Single-Image).
- **Hardened Opt-In LAN MCP Compute Server (`studio/mcp_server.py`)**: Keeps the WebUI strictly bound to `127.0.0.1` while adding a disabled-by-default dedicated-port **LAN MCP Compute Server** (`Settings`, default port `17890`, zero new pip dependencies) implementing MCP Streamable HTTP (`POST /mcp` JSON-RPC 2.0) with mandatory 256-bit Bearer Token auth + live rotation, Host/Origin anti-DNS-rebinding validation (RFC1918 + Tailscale `100.64.0.0/10`), 10 strictly whitelisted compute-only tools (`get_capabilities`, `upload_media`, `submit_image`, `submit_video`, `submit_swap`, `extract_last_frame`, `list_queue`, `get_task_status`, `cancel_task`, `list_history` — blocking settings, API keys, updates, `extra_args`, and raw disk paths), authenticated `/artifacts/{kind}/{rel_path}` download, opt-in single-port `LocalSubnet` Windows Firewall controls, and ready-to-paste MCP client config JSON.

---

## v0.3.8 (2026-12-06)

- **Fixed Windows CRLF (`\r\n`) Silent Logs & Viggle Remake Live Progress**: Fixed a Windows line-ending bug in `TelaHudParser` where `\r\n` swallowed normal `tela.exe` log lines and wiped HUD rows to blank strings; added deduplicated phase/step milestone logs (`[Tela] loading / encode / step / decode / done`) into `#termBox` and `outputs/latest_debug.log`, auto-opened `#logPanel` when HUD status ticks arrive (making Viggle Remake model loading and sampling visible), and capped SSE replay to the latest 450 lines so HUD frames are never evicted on reconnect.
- **Compact Collapsible Prompt Reuse Library (`Temp` + `Saved`)**: Added a collapsible **Prompt Reuse** panel under every prompt box (Video, Character Swap / Viggle Edit, and High-Resolution Images) with one-click fill (`Fill` or click text). Drafts and submitted/AI-written prompts auto-save in session memory (`Temp`, automatically cleared on next Tela Studio restart), while explicitly saved prompts (`+ Save Current` / `Save`) persist in `studio_prompts.json` (protected from updates and Git commits).
- **Restored Copy Logs, De-duplicated Task Banner & Reopen Log Button**: Restored the 1-click **Copy Logs** button (`GET /api/logs/full` with clipboard fallback), eliminated the duplicate collapse buttons by changing the dismiss control to **Dismiss** (`关闭提示条`), fixed `#btnToggleLog` label sync on error auto-expand, and added a compact **Run Logs** button beside **Open Outputs** to reopen the last task's logs after dismissing the banner.
- **Workbench Audit & Stability Fixes**: Fixed Beginner Viggle Edit `@` reference autocomplete target ID (`bSwapEditPrompt`), Pro Swap `03` summary pill (`durMode`), Pro Video `04` Sigmas step pill (`N steps (Sigmas)`), Swap `applyFixPatch()` missing `steps`, `0`/empty numeric parsing (`crf`, `seed`, `loraStr`, `startSec`), per-folder gallery retention (up to 24 recent items per tab instead of global 40 truncation), FL2VA first/last frame **Clear** buttons, full `reuseActiveStageMeta()` parameter restoration, `Escape` modal dismissal, and `I18n.sourceText()` button restoration.

---

## v0.3.7 (2026-12-06)

- **Restored Live 24-bit TrueColor Denoising Preview HUD**: Restored the full `ansiToHtml()` 24-bit TrueColor (`38;2;R;G;B` / `48;2;R;G;B`) renderer and live `#hudStatusBar` in the log panel (fixing the `v0.3.1` regression that stripped color codes from `▀` half-block frames), set seamless `line-height: 1`, auto-opens the preview panel on render start unless manually collapsed, and replaced the backend HUD capture loop with a stateful `TelaHudParser` virtual screen buffer that handles `tela v0.4.x` in-place single-row patches (`\x1b[NA\r...\x1b[NB\r`) and full-frame redraws without wiping frames.
- **`@` Media Reference Autocomplete & Lightbox Preview**: Typing `@` in Video, Character Swap, or Image prompts pops up a searchable thumbnail picker (`<Picture N>`, `<Video 1>`, `<Audio 1>`) with keyboard navigation (`↑↓`, `Enter`/`Tab`, `Esc`). Uploaded reference images now support 1-click full-size Lightbox inspection and a corner **Replace** pill.
- **Horizontal Pro Pipeline Rail, Collapsible Summary Cards & Per-Tab Gallery**: Moved the Pro Mode pipeline rail into a sticky top horizontal bar for a wider preview stage, made steps `01–04` collapsible with live collapsed summary pills (model, media status, resolution/steps), auto-expands missing required cards on submit, and filters the gallery cleanly per active tab (`swap` / `video` / `image`) via safe `data-*` bindings.
- **Concise Homepage & Dedicated Changelog**: Kept the README homepage focused on the latest 3 highlights and moved full release history into `CHANGELOG.md` / `CHANGELOG.zh-CN.md`.

---

## v0.3.6 (2026-12-06)

- **Verified Self-Updater & 1-Click Rollback**: Added asynchronous startup update check against GitHub Releases (6-hour local cache, offline-safe, toggleable in **Settings**) with a non-intrusive top-bar pill (`↑ vX.Y.Z`). Clicking **Download, Update & Restart** downloads the release archive (with optional mirror prefix), enforces SHA-256 + path-whitelist + Zip-Slip verification, automatically backs up the previous version (keeping 3 backups for 1-click rollback), atomically applies the update via `run_tela.py` supervisor without touching `studio_config.json`, `bin/`, `presets/`, or `outputs/`, and auto-reloads on the exact same port. Automatically protects `.git/` repos and blocks updates during active tasks.
- **Best-Compatible Tela Engine Hint**: Clickable top-bar version tag opens the Updates & Compatibility modal comparing local `bin/tela.exe` against the release's verified best-compatible Tela version (`v0.4.23`, minimum `v0.4.21` for full features).
- **Release Sidecars**: `tools/build_release.py` now generates `SHA256SUMS.txt` and `update-manifest.json` alongside every release zip.

---

## v0.3.5 (2026-12-06)

- **Viggle Remake 6-Step Swap & Video Editing (`tela >= 0.4.19`)**: Added 3-way swap/edit engine switcher (**Ref2VA Classic Swap** / **Viggle Swap (6-Step)** / **Viggle Video Edit**) synced across Beginner and Pro modes, with `--pins`, `--keyframe-until`, automatic `[guide, sheets]` ordering, `0.38 / 0.57 MP` ladder + `0.28 MP` guide speedup, live frame-range validation, and optional 4th **Viggle Remake** card in **Models**.
- **DnA Reference KV Cache (`--ref-cache off | auto | dna`, `tela >= 0.4.9`)**: Stacks with Spark-H3; detects Windows `codec_gazer=false` and offers a 1-click switch from `--ref-tokens codec` to `--ref-cache auto`.
- **Blackwell Native NVFP4 Attention (`--quant attn=fp4`, `tela >= 0.4.11`)**: Exposed RTX 50 series (`sm_120+`) NVFP4 Dense + Spark attention in Pro Video & Pro Swap with strict L0 gating.
- **Feathered Seamless Video VAE + `int8:bf16` + 4-File Core (`tela >= 0.4.16`)**: Default feathered `vae-video-dec=int8`, opt-in `int8:bf16`, hard-block on removed `:tile` flags, and moved `minimax_h3_video_vae_fp16.safetensors` to optional (saves 4.8 GB).
- **Windows ASCII Upload Filenames ([PR #3](https://github.com/panxxpan/Tela-H3-Studio/pull/3))**: Normalizes uploaded media filenames to ASCII + 6-hex nonce to prevent `ffprobe` / `tela` failures on non-ASCII paths.
- **Engine Version Gating & Community Stability Fixes**: Added `run_tela.py` for ComfyUI portable `python_embeded` (`._pth` isolated mode), SSE log auto-reconnect & smart scrolling, task elapsed timer, `is_accel_lora` style-LoRA guard, `runtime_mixed` checkpoint filtering, and empty-description anti-revert swap prompt hardening.

---

## v0.3.4 (2026-12-05)

- **Full English / Simplified Chinese Bilingual UI ([PR #2](https://github.com/panxxpan/Tela-H3-Studio/pull/2))**: Instant language switching in the top bar without restarting, automated localization audit (`tools/audit_i18n.py`), and bilingual test suite.
- **Multi-GPU Device Selection ([Issue #1](https://github.com/panxxpan/Tela-H3-Studio/issues/1))**: `--device N` selection in **Models** and **Settings** with `CUDA_VISIBLE_DEVICES` awareness, aligning hardware checks, precision recommendations, and VRAM budgets to the selected GPU.
- **Reproducible Release Packager**: Added `tools/build_release.py` and English homepage README with main UI screenshot.

---

## v0.3.3 (2026-12-04)

- **L0–L6 Pipeline Conflict Guard & Pre-Flight Check**: Real-time diagnostics with one-click fixes and mandatory pre-flight verification before every render.
- **Single-Pass Default & Adaptive 6 GB–32 GB+ Block Streaming**: Video generation renders in one continuous pass unless explicit `||` beats are written; added manual **Conservative / Recommended / Aggressive / Custom GB** VRAM safety lines in **Settings**.

---

## v0.3.1 (2026-12-05)

- **Dual-Mode Workbench (Beginner + Pro)**: Unified 6-card inference presets, `tela v0.4.7` alignment, fractional duration grid (`17k+5`), real physical + commit memory OOM guard, SVG `--knots` editor, and ComfyUI JSON recipe importer.
