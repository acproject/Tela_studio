# -*- coding: utf-8 -*-
"""Model registry, safetensors compatibility inspector, and bundle resolver for Tela Studio (tela v0.5.20+ / RelayVSR x4, SeedVR2, LatentUpscaler, ControlNet, Dials)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import struct
from typing import Any

# Complete verified model catalog with ModelScope priority + HF-Mirror fallback.
# Core base stack (4 files, ~18.7-19.7 GB with v0.5.1 4-bit Qwen3-VL, or ~31.1 GB with INT8):
# video_vae_int8_convrot bundles full FP16/F32 encoder weights, so video_vae_fp16 (4.8 GB) is optional.
MODEL_CATALOG: list[dict[str, Any]] = [
    # ---------- CORE BASE STACK (Text Encoders & VAEs) ----------
    {
        "id": "qwen3vl_int4",
        "name": "Qwen3-VL 32B 文本编码器 (INT4 W4A8 · 轻量首推)",
        "category": "text_encoders",
        "filename": "qwen3vl_32b_minimax_h3_int4.safetensors",
        "alt_filenames": [],
        "size_gb": 14.73,
        "group": "core",
        "precision": "int4",
        "badge": "轻量首推",
        "desc": "tela v0.5.1+ 官方 4-bit (W4A8) 编码器，体积相比 INT8 减半且 RTX 30/40/50 全卡通用。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-INT4",
        "hf_path": "text_encoders/qwen3vl_32b_minimax_h3_int4.safetensors",
    },
    {
        "id": "qwen3vl_nvfp4_awq",
        "name": "Qwen3-VL 32B 文本编码器 (NVFP4 AWQ · 50系极速)",
        "category": "text_encoders",
        "filename": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "alt_filenames": ["qwen3vl_32b_minimax_h3_nvfp4.safetensors"],
        "size_gb": 15.69,
        "group": "core",
        "precision": "nvfp4",
        "badge": "50系极速",
        "desc": "Qwen3-VL 32B NVFP4-AWQ 编码器（RTX 50 系跑 nvfp4a8 约快 2 倍；在 tela v0.5.11+ 下也已解锁 RTX 30/40 系使用）。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
    },
    {
        "id": "qwen3vl_int8",
        "name": "Qwen3-VL 32B 多模态文本编码器 (INT8 ConvRot)",
        "category": "text_encoders",
        "filename": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 27.1,
        "group": "core",
        "precision": "int8",
        "badge": "经典全卡",
        "desc": "经典 27.1 GB INT8 ConvRot 编码器；v0.5.1+ 更建议用体积减半的 INT4 W4A8 或 50 系 NVFP4 AWQ，也可在模型管家本地量化减半。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
    },
    {
        "id": "video_vae_int8",
        "name": "3D 视频编解码器 VAE (INT8 · 无缝羽化)",
        "category": "vae",
        "filename": "minimax_h3_video_vae_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 2.4,
        "group": "core",
        "badge": "必装核心",
        "desc": "默认 2D 像素无缝羽化解码，并内置完整 FP16/F32 编码权重（可省去 4.8 GB FP16 VAE）。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "vae/minimax_h3_video_vae_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "vae/minimax_h3_video_vae_int8_convrot.safetensors",
    },
    {
        "id": "video_vae_fp16",
        "name": "3D 视频独立编码器 VAE (FP16 · 可选)",
        "category": "vae",
        "filename": "minimax_h3_video_vae_fp16.safetensors",
        "alt_filenames": [],
        "size_gb": 4.8,
        "group": "optional",
        "badge": "可选画质",
        "desc": "可选独立 FP16 编码覆盖权重；未安装时 tela 自动复用 INT8 ConvRot 内置编码权重。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "vae/minimax_h3_video_vae_fp16.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "vae/minimax_h3_video_vae_fp16.safetensors",
    },
    {
        "id": "audio_vae_fp32",
        "name": "BigVGAN 32kHz 立体声音频 VAE",
        "category": "vae",
        "filename": "minimax_h3_audio_vae_fp32.safetensors",
        "alt_filenames": [],
        "size_gb": 0.5,
        "group": "core",
        "badge": "必装核心",
        "desc": "原生同步生成立体声环境音、音乐与人物口型语音。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "vae/minimax_h3_audio_vae_fp32.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "vae/minimax_h3_audio_vae_fp32.safetensors",
    },
    {
        "id": "image_vae_2d",
        "name": "Ostris 2D 高清生图专用 VAE",
        "category": "vae",
        "filename": "ostris_h3_image_vae_fp16.safetensors",
        "alt_filenames": ["minimax_h3_image_vae_fp16.safetensors"],
        "size_gb": 1.11,
        "group": "core",
        "badge": "生图首选",
        "desc": "4MP–16MP 静态图自动启用，消除 16px 网格纹且解码快 8 倍。",
        "ms_repo": "ostris/ostris_h3_image_vae",
        "ms_path": "ostris_h3_image_vae_fp16.safetensors",
        "hf_repo": "ostris/ostris_h3_image_vae",
        "hf_path": "ostris_h3_image_vae_fp16.safetensors",
    },
    # ---------- NVFP4 BLACKWELL DIT (sm_120 / sm_121) ----------
    {
        "id": "dit_ref2va_nvfp4",
        "name": "Ref2VA 换人/多参主模型 (Blackwell NVFP4)",
        "category": "diffusion_models",
        "filename": "minimax-h3-ref2va-nvfp4.safetensors",
        "alt_filenames": [],
        "size_gb": 12.83,
        "group": "dit_nvfp4",
        "role": "ref2va",
        "precision": "nvfp4",
        "badge": "50系首选",
        "desc": "RTX 50 系原生 FP4 Tensor Core 校准版（24.7–25.4 dB PSNR），比 INT8 省 ~8 GB 显存。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-NVFP4",
        "hf_path": "dit/minimax-h3-ref2va-nvfp4.safetensors",
    },
    {
        "id": "dit_fl2va_nvfp4",
        "name": "FL2VA 文生/首尾帧主模型 (Blackwell NVFP4)",
        "category": "diffusion_models",
        "filename": "minimax-h3-fl2va-nvfp4.safetensors",
        "alt_filenames": [],
        "size_gb": 12.83,
        "group": "dit_nvfp4",
        "role": "fl2va",
        "precision": "nvfp4",
        "badge": "50系首选",
        "desc": "专攻纯文生视频、首尾帧过渡、口型说话与 CZX 15步渐进流（50 系原生 FP4）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-NVFP4",
        "hf_path": "dit/minimax-h3-fl2va-nvfp4.safetensors",
    },
    {
        "id": "dit_image_nvfp4",
        "name": "H3-Image 原生 16MP 生图底座 (Blackwell NVFP4)",
        "category": "diffusion_models",
        "filename": "minimax-h3-image-nvfp4.safetensors",
        "alt_filenames": [],
        "size_gb": 12.84,
        "group": "dit_nvfp4",
        "role": "image",
        "precision": "nvfp4",
        "badge": "50系16MP专用",
        "desc": "原生 6 步 PDD 极速直出 4MP–16.8MP 商业级超清大图（免 LoRA，50 系 ~8 秒出图）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-NVFP4",
        "hf_path": "dit/minimax-h3-image-nvfp4.safetensors",
    },
    # ---------- INT4 UNIVERSAL DIT (sm_86 / sm_89 / sm_120 / sm_121) ----------
    {
        "id": "dit_ref2va_int4",
        "name": "Ref2VA 换人/多参主模型 (通用 INT4 · W4A8)",
        "category": "diffusion_models",
        "filename": "minimax-h3-ref2va-int4.safetensors",
        "alt_filenames": ["minimax-h3-ref2va-v1.3-int4.safetensors"],
        "size_gb": 11.77,
        "group": "dit_int4",
        "role": "ref2va",
        "precision": "int4",
        "badge": "30/40系推荐",
        "desc": "校准 W4A8 通用版，6G–24G 显卡均适用，1.1 秒极速加载。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-INT4",
        "hf_path": "dit/minimax-h3-ref2va-int4.safetensors",
    },
    {
        "id": "dit_fl2va_int4",
        "name": "FL2VA 文生/首尾帧主模型 (通用 INT4 · W4A8)",
        "category": "diffusion_models",
        "filename": "minimax-h3-fl2va-int4.safetensors",
        "alt_filenames": [],
        "size_gb": 11.78,
        "group": "dit_int4",
        "role": "fl2va",
        "precision": "int4",
        "badge": "30/40系推荐",
        "desc": "专攻纯文生、首尾帧、口型说话与 CZX 15步渐进流，24G 卡可单次直出 15–25s。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-INT4",
        "hf_path": "dit/minimax-h3-fl2va-int4.safetensors",
    },
    {
        "id": "dit_image_int8",
        "name": "H3-Image 原生 16MP 生图底座 (INT8 ConvRot)",
        "category": "diffusion_models",
        "filename": "minimax_h3_image_pruned_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 19.54,
        "group": "dit_int8",
        "role": "image",
        "precision": "int8",
        "badge": "V100/全卡 INT8",
        "desc": "原生 H3-Image 6 步 PDD 生图底座；INT8 适用于 V100 的实验性 sm_70 后端及其他受支持 NVIDIA GPU。",
        "ms_repo": "Comfy-Org/MiniMax-H3-Image",
        "ms_path": "diffusion_models/minimax_h3_image_pruned_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3-Image",
        "hf_path": "diffusion_models/minimax_h3_image_pruned_int8_convrot.safetensors",
    },
    {
        "id": "dit_image_int4",
        "name": "H3-Image 原生 16MP 生图底座 (通用 INT4 · W4A8)",
        "category": "diffusion_models",
        "filename": "minimax-h3-image-int4.safetensors",
        "alt_filenames": [],
        "size_gb": 11.79,
        "group": "dit_int4",
        "role": "image",
        "precision": "int4",
        "badge": "16MP超清专用",
        "desc": "原生 6 步 PDD 极速直出 4MP–16.8MP 商业级超清大图，支持单图与多图合拍。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-INT4",
        "hf_path": "dit/minimax-h3-image-int4.safetensors",
    },
    # ---------- INT8 ORACLE / FULL DIT (Block-streaming supported on ALL 30/40/50 GPUs) ----------
    {
        "id": "dit_singularity_int8",
        "name": "Singularity v1.3 换人增强底座 (INT8 · 魔搭直连)",
        "category": "diffusion_models",
        "filename": "Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors",
        "alt_filenames": [],
        "size_gb": 21.0,
        "group": "dit_int8",
        "role": "ref2va",
        "precision": "int8",
        "badge": "换人满血神卡",
        "desc": "魔搭阿里云直连！远景人脸与动态还原极强；小显存亦可通过 Tela 分块流式运行（需足额内存）。",
        "ms_repo": "zhouwenbin1994/Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8",
        "ms_path": "Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors",
        "hf_repo": None,
        "hf_path": None,
    },
    {
        "id": "dit_ref2va_int8",
        "name": "官方 Ref2VA 剪枝原版底座 (INT8 · 魔搭直连)",
        "category": "diffusion_models",
        "filename": "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 21.0,
        "group": "dit_int8",
        "role": "ref2va",
        "precision": "int8",
        "badge": "官方原版",
        "desc": "官方剪枝满血版，可在本机 20 秒自压出 INT4 或 50 系 NVFP4。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors",
    },
    {
        "id": "dit_fl2va_int8",
        "name": "官方 FL2VA 剪枝原版底座 (INT8 · 魔搭直连)",
        "category": "diffusion_models",
        "filename": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 21.0,
        "group": "dit_int8",
        "role": "fl2va",
        "precision": "int8",
        "badge": "满血/pi-H3必选",
        "desc": "官方剪枝满血文生/首尾帧底座，同时支持 LightX2V、Pika、CZX 15步及 pi-H3 1.5。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
    },
    {
        "id": "dit_fasth3_omni_int8",
        "name": "FastH3 Omni 8步 PDD 全能底座 (INT8)",
        "category": "diffusion_models",
        "filename": "fasth3_omniref_8step_pruned_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 20.69,
        "group": "dit_int8",
        "role": "ref2va",
        "precision": "int8",
        "badge": "Omni 8步PDD",
        "desc": "内置 32-bin PDD 音视频双头蒸馏底座（tela v0.5.4+ 自动识别为 euler + 8步 + CFG=1.0，免挂 LoRA）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "FastVideo/FastH3-Omni-Comfy",
        "hf_path": "diffusion_models/fasth3_omniref_8step_pruned_int8_convrot.safetensors",
    },
    # ---------- VIGGLE REMAKE DIT (tela v0.4.19+ INT8 & v0.5.1+ INT4/NVFP4) ----------
    {
        "id": "dit_viggle_remake_swap_int4",
        "name": "Viggle Remake 6步换人底座 (INT4 · 全通用轻量)",
        "category": "diffusion_models",
        "filename": "viggle-remake-swap-int4.safetensors",
        "alt_filenames": [],
        "size_gb": 11.78,
        "group": "remake",
        "role": "remake_swap",
        "precision": "int4",
        "badge": "换人轻量",
        "desc": "v0.5.1 新增！官方 W4A8/INT4 Viggle Remake 换人底座（11.8 GB，RTX 30/40/50 全通用）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/Viggle-Remake-INT4",
        "hf_path": "dit/viggle-remake-swap-int4.safetensors",
    },
    {
        "id": "dit_viggle_remake_edit_int4",
        "name": "Viggle Remake 6步视频编辑底座 (INT4 · 全通用轻量)",
        "category": "diffusion_models",
        "filename": "viggle-remake-edit-int4.safetensors",
        "alt_filenames": [],
        "size_gb": 11.78,
        "group": "remake",
        "role": "remake_edit",
        "precision": "int4",
        "badge": "编辑轻量",
        "desc": "v0.5.1 新增！官方 W4A8/INT4 Viggle Remake 视频编辑底座（11.8 GB，支持 --pins 锚定重绘）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/Viggle-Remake-INT4",
        "hf_path": "dit/viggle-remake-edit-int4.safetensors",
    },
    {
        "id": "dit_viggle_remake_swap_nvfp4",
        "name": "Viggle Remake 6步换人底座 (NVFP4 · 50系极速)",
        "category": "diffusion_models",
        "filename": "viggle-remake-swap-nvfp4.safetensors",
        "alt_filenames": [],
        "size_gb": 12.83,
        "group": "remake",
        "role": "remake_swap",
        "precision": "nvfp4",
        "badge": "50系换人",
        "desc": "v0.5.1 新增！Blackwell RTX 50 系专属 NVFP4 换人底座（12.8 GB，无需额外 LoRA）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/Viggle-Remake-NVFP4",
        "hf_path": "dit/viggle-remake-swap-nvfp4.safetensors",
    },
    {
        "id": "dit_viggle_remake_edit_nvfp4",
        "name": "Viggle Remake 6步视频编辑底座 (NVFP4 · 50系极速)",
        "category": "diffusion_models",
        "filename": "viggle-remake-edit-nvfp4.safetensors",
        "alt_filenames": [],
        "size_gb": 12.83,
        "group": "remake",
        "role": "remake_edit",
        "precision": "nvfp4",
        "badge": "50系编辑",
        "desc": "v0.5.1 新增！Blackwell RTX 50 系专属 NVFP4 视频编辑底座（12.8 GB，支持 --pins 锚定重绘）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/Viggle-Remake-NVFP4",
        "hf_path": "dit/viggle-remake-edit-nvfp4.safetensors",
    },
    {
        "id": "dit_viggle_remake_swap_int8",
        "name": "Viggle Remake 6步换人底座 (INT8)",
        "category": "diffusion_models",
        "filename": "viggle_remake_swap_pruned_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 19.53,
        "group": "remake",
        "role": "remake_swap",
        "precision": "int8",
        "badge": "Viggle换人",
        "desc": "官方 Viggle Remake 6 步角色替换底座（支持三视图自由换人与 --pins 关键帧锚定，需 tela v0.4.19+）。",
        "ms_repo": "Viggle/Viggle-Remake",
        "ms_path": "int8/viggle_remake_swap_pruned_int8_convrot.safetensors",
        "hf_repo": "Viggle/Viggle-Remake",
        "hf_path": "int8/viggle_remake_swap_pruned_int8_convrot.safetensors",
    },
    {
        "id": "dit_viggle_remake_edit_int8",
        "name": "Viggle Remake 6步视频编辑底座 (INT8)",
        "category": "diffusion_models",
        "filename": "viggle_remake_edit_pruned_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 19.53,
        "group": "remake",
        "role": "remake_edit",
        "precision": "int8",
        "badge": "Viggle编辑",
        "desc": "官方 Viggle Remake 6 步视频编辑底座（支持 --pins 关键帧锚定去物体/改场景，需 tela v0.4.19+）。",
        "ms_repo": "Viggle/Viggle-Remake",
        "ms_path": "int8/viggle_remake_edit_pruned_int8_convrot.safetensors",
        "hf_repo": "Viggle/Viggle-Remake",
        "hf_path": "int8/viggle_remake_edit_pruned_int8_convrot.safetensors",
    },
    # ---------- LORAS & ADAPTERS ----------
    {
        "id": "lora_pika_ref2va_6step",
        "name": "Pika Flex 6 步极速换人/图生 LoRA",
        "category": "loras",
        "filename": "pika_h3_flex_ref2va_v1_bf16.safetensors",
        "alt_filenames": ["pika_h3_flex_turbo_8step_hd_ref2va.safetensors"],
        "size_gb": 1.96,
        "group": "lora",
        "role": "ref2va",
        "badge": "换人必装",
        "desc": "将 Ref2VA 换人与图生视频压缩至 6 步极速出片，魔搭阿里云直连。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "loras/pika_h3_flex_ref2va_v1_bf16.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "loras/pika_h3_flex_ref2va_v1_bf16.safetensors",
    },
    {
        "id": "lora_lightx2v_fl2va_8step",
        "name": "LightX2V 8 步文生/首尾帧加速 LoRA (官方首推)",
        "category": "loras",
        "filename": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
        "alt_filenames": ["minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors"],
        "size_gb": 1.96,
        "group": "lora",
        "role": "fl2va",
        "badge": "文生首推",
        "desc": "上游官方首选 FL2VA 加速 LoRA，配合 euler + shift 6/3 + 8步官方 Sigmas 画质极稳。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "loras/minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "loras/minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
    },
    {
        "id": "lora_pika_fl2va_6step",
        "name": "Pika Flex 6 步文生视频加速 LoRA",
        "category": "loras",
        "filename": "pika_h3_flex_fl2va_v1_bf16.safetensors",
        "alt_filenames": ["pika_h3_flex_turbo_8step_hd_fl2va.safetensors"],
        "size_gb": 1.96,
        "group": "lora",
        "role": "fl2va",
        "badge": "6步备选",
        "desc": "配合 FL2VA 主模型实现 6 步极速文生有声视频。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "loras/pika_h3_flex_fl2va_v1_bf16.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "loras/pika_h3_flex_fl2va_v1_bf16.safetensors",
    },
    {
        "id": "lora_anyflow2_ref2va_4step",
        "name": "AnyFlow 2.0 4步连续轨 LoRA (Ref2VA · Apache-2.0)",
        "category": "loras",
        "filename": "anyflow2_h3_ref2va_33b_4step_bf16.safetensors",
        "alt_filenames": [],
        "size_gb": 2.59,
        "group": "lora",
        "role": "ref2va",
        "badge": "AnyFlow2 4步",
        "desc": "NVIDIA AnyFlow 2.0 官方 Apache-2.0 4步 Ref2VA 蒸馏基座（euler + 4/6/8步 + shift 12/3，tela v0.5.6+）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/AnyFlow2-H3-safetensors",
        "hf_path": "anyflow2_h3_ref2va_33b_4step_bf16.safetensors",
    },
    {
        "id": "lora_anyflow2_t2va_4step",
        "name": "AnyFlow 2.0 4步连续轨 LoRA (T2VA · Apache-2.0)",
        "category": "loras",
        "filename": "anyflow2_h3_t2va_33b_4step_bf16.safetensors",
        "alt_filenames": [],
        "size_gb": 2.59,
        "group": "lora",
        "role": "fl2va",
        "badge": "AnyFlow2 4步",
        "desc": "NVIDIA AnyFlow 2.0 官方 Apache-2.0 4步纯文生/T2VA 蒸馏基座（euler + 4/6/8步 + shift 12/3，tela v0.5.6+）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/AnyFlow2-H3-safetensors",
        "hf_path": "anyflow2_h3_t2va_33b_4step_bf16.safetensors",
    },
    {
        "id": "lora_codecopsd",
        "name": "CodecOPSD 换人参考 Token 裁剪加速器",
        "category": "loras",
        "filename": "codecopsd_minimax_h3_ref2va.safetensors",
        "alt_filenames": [],
        "size_gb": 2.6,
        "group": "advanced",
        "role": "codecopsd",
        "badge": "进阶提速",
        "desc": "自动剪除 70% 冗余参考 Token，让单次前向换人去噪提速约 1.8 倍。",
        "ms_repo": "HikariDawn/CodecOPSD-H3-Ref2VA",
        "ms_path": "codecopsd_minimax_h3_ref2va.safetensors",
        "hf_repo": "HikariDawn/CodecOPSD-H3-Ref2VA",
        "hf_path": "codecopsd_minimax_h3_ref2va.safetensors",
    },
    {
        "id": "adapter_pih3_4step_dwd",
        "name": "pi-H3 1.5 4步 DWD 免解码适配器",
        "category": "loras",
        "filename": "pi_h3_1_5_4step_dwd_adapter_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 1.4,
        "group": "advanced",
        "role": "dwd_adapter",
        "badge": "pi-H3 4步",
        "desc": "配合 FL2VA INT8 + piflow 4步极速生成，直接绕过 Video VAE 解码器。",
        "ms_repo": "Lakonik/pi-H3",
        "ms_path": "pi_h3_1_5_4step_dwd_adapter_int8_convrot.safetensors",
        "hf_repo": "Lakonik/pi-H3",
        "hf_path": "pi_h3_1_5_4step_dwd_adapter_int8_convrot.safetensors",
    },
    # ---------- NATIVE 2D/3D UPSCALERS (RelayVSR & SeedVR2) ----------
    {
        "id": "relayvsr_x2_dit",
        "name": "RelayVSR ×2 极速超分模型 (INT8 ConvRot)",
        "category": "diffusion_models",
        "filename": "relayvsr_x2_lightx2v_int8_convrot.safetensors",
        "alt_filenames": ["relayvsr_x2_int8_convrot.safetensors", "relayvsr_x2_lightx2v_bf16.safetensors", "relayvsr_x2_lightx2v_fp16.safetensors"],
        "size_gb": 4.81,
        "group": "upscaler",
        "role": "upscaler",
        "upscaler_family": "relayvsr",
        "scale_factor": 2,
        "precision": "int8",
        "badge": "极速超分 · ~3s",
        "desc": "原生 C++/CUDA 2D/3D 2倍超分（73帧 1080p→4K级仅约3秒，最低可压至3GB显存；支持独立超分或直出接力）。",
        "ms_repo": "Comfy-Org/RelayVSR",
        "ms_path": "diffusion_models/relayvsr_x2_lightx2v_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/RelayVSR",
        "hf_path": "diffusion_models/relayvsr_x2_lightx2v_int8_convrot.safetensors",
    },
    {
        "id": "relayvsr_x2_vae",
        "name": "RelayVSR ×2 Flash 解码器 VAE (FP32)",
        "category": "vae",
        "filename": "relayvsr_flash_vae_x2_fp32.safetensors",
        "alt_filenames": [],
        "size_gb": 0.12,
        "group": "upscaler",
        "upscaler_family": "relayvsr",
        "scale_factor": 2,
        "precision": "fp32",
        "badge": "RelayVSR 配套",
        "desc": "RelayVSR ×2 专属轻量 Flash VAE 解码器（仅 122 MB，与 RelayVSR ×2 成套使用）。",
        "ms_repo": "Comfy-Org/RelayVSR",
        "ms_path": "vae/relayvsr_flash_vae_x2_fp32.safetensors",
        "hf_repo": "Comfy-Org/RelayVSR",
        "hf_path": "vae/relayvsr_flash_vae_x2_fp32.safetensors",
    },
    {
        "id": "relayvsr_x4_dit",
        "name": "RelayVSR ×4 原生 4倍超分模型 (INT8 ConvRot)",
        "category": "diffusion_models",
        "filename": "relayvsr_x4_int8_convrot.safetensors",
        "alt_filenames": ["relayvsr_x4_lightx2v_int8_convrot.safetensors", "relayvsr_x4_lightx2v_bf16.safetensors", "relayvsr_x4_lightx2v_fp16.safetensors"],
        "size_gb": 4.81,
        "group": "upscaler",
        "role": "upscaler",
        "upscaler_family": "relayvsr",
        "scale_factor": 4,
        "precision": "int8",
        "badge": "原生 4× 超分 · v0.5.20+",
        "desc": "tela v0.5.20+ 原生 C++/CUDA 4倍超分（一步出 4× 清晰细节，需配套 ×4 Flash VAE）。",
        "ms_repo": "Comfy-Org/RelayVSR",
        "ms_path": "diffusion_models/relayvsr_x4_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/RelayVSR",
        "hf_path": "diffusion_models/relayvsr_x4_int8_convrot.safetensors",
    },
    {
        "id": "relayvsr_x4_vae",
        "name": "RelayVSR ×4 Flash 解码器 VAE (FP32)",
        "category": "vae",
        "filename": "relayvsr_flash_vae_x4_fp32.safetensors",
        "alt_filenames": ["relayvsr_flash_vae_x4_bf16.safetensors", "relayvsr_flash_vae_x4_fp16.safetensors"],
        "size_gb": 0.12,
        "group": "upscaler",
        "upscaler_family": "relayvsr",
        "scale_factor": 4,
        "precision": "fp32",
        "badge": "RelayVSR ×4 配套",
        "desc": "RelayVSR ×4 专属轻量 Flash VAE 解码器（仅 122 MB，与 RelayVSR ×4 成套使用）。",
        "ms_repo": "Comfy-Org/RelayVSR",
        "ms_path": "vae/relayvsr_flash_vae_x4_fp32.safetensors",
        "hf_repo": "Comfy-Org/RelayVSR",
        "hf_path": "vae/relayvsr_flash_vae_x4_fp32.safetensors",
    },
    # ---------- LATENT UPSCALER & CONTROLNET (tela v0.5.20+) ----------
    {
        "id": "latent_upscaler_3d_conv",
        "name": "H3 3D-Conv v1 潜空间二采放大器 (BF16)",
        "category": "latent_upscale_models",
        "filename": "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors",
        "alt_filenames": ["minimax_h3_latent_upscaler_3d_conv_v1_fp16.safetensors"],
        "size_gb": 0.64,
        "group": "advanced",
        "role": "latent_upscaler",
        "variant": "3d_conv_v1",
        "precision": "bf16",
        "badge": "潜空间二采 · 自然通用",
        "desc": "tela v0.5.20+ 原版 3D-Conv 潜空间二采放大器（动态连贯、质感自然稳健；与 LMS v0.1 二选一使用）。",
        "ms_repo": "LBH-123-AI/Minimax_h3_latent_Upscaler",
        "ms_path": "minimax_h3_latent_upscaler_3d_conv_v1/minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors",
        "hf_repo": "LBH-123-AI/Minimax_h3_latent_Upscaler",
        "hf_path": "minimax_h3_latent_upscaler_3d_conv_v1/minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors",
    },
    {
        "id": "latent_upscaler_lms_v01",
        "name": "H3 LMS v0.1 锐度潜空间二采放大器 (FP16)",
        "category": "latent_upscale_models",
        "filename": "h3_upscaler_lms_v0.1.safetensors",
        "alt_filenames": ["h3_upscaler_lms_v0.1_fp32.safetensors"],
        "size_gb": 0.64,
        "group": "advanced",
        "role": "latent_upscaler",
        "variant": "lms_v01",
        "precision": "fp16",
        "badge": "潜空间二采 · 锐度增强",
        "desc": "基于 3D-Conv 用 LMS 锐度集微调 2000 步的社区增强版（边缘更锐利、细节对比度更强；与 3D-Conv v1 二选一使用）。",
        "ms_repo": "Alissonerdx/Minimax-H3-ComfyUI",
        "ms_path": "latent_upscaler/h3_upscaler_lms_v0.1.safetensors",
        "hf_repo": "Alissonerdx/Minimax-H3-ComfyUI",
        "hf_path": "latent_upscaler/h3_upscaler_lms_v0.1.safetensors",
    },
    {
        "id": "controlnet_union_v2_int8",
        "name": "MiniMax-H3 Fun ControlNet-Union v2 剪枝版 (INT8 ConvRot)",
        "category": "model_patches",
        "filename": "minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors",
        "alt_filenames": [
            "minimax_h3_fun_controlnet_union_2.0_pruned_bf16.safetensors",
            "minimax_h3_fun_controlnet_union_pruned_int8_convrot.safetensors",
            "minimax_h3_fun_controlnet_union_pruned_bf16.safetensors",
        ],
        "size_gb": 4.22,
        "group": "advanced",
        "role": "controlnet",
        "precision": "int8",
        "badge": "结构控制 · v0.5.20+",
        "desc": "支持深度图、骨架姿态与边缘结构控制（仅兼容 INT8/BF16 视频底座，需配合控制图/视频）。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "model_patches/minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "model_patches/minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors",
    },
    {
        "id": "seedvr2_3b_dit",
        "name": "SeedVR2 3B 质感超分模型 (INT8 ConvRot)",
        "category": "diffusion_models",
        "filename": "seedvr2_3b_int8_convrot.safetensors",
        "alt_filenames": ["seedvr2_ema_3b_fp16.safetensors"],
        "size_gb": 3.22,
        "group": "upscaler",
        "role": "upscaler",
        "upscaler_family": "seedvr2",
        "precision": "int8",
        "badge": "高质感时序超分",
        "desc": "SeedVR2 3B 2D/3D 超分底座（人物皮肤质感与 3D 时序一致性强），需搭配 SeedVR2 EMA VAE。",
        "ms_repo": "Comfy-Org/SeedVR2",
        "ms_path": "diffusion_models/seedvr2_3b_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/SeedVR2",
        "hf_path": "diffusion_models/seedvr2_3b_int8_convrot.safetensors",
    },
    {
        "id": "seedvr2_7b_sharp_dit",
        "name": "SeedVR2 7B Sharp 旗舰高清超分 (FP16 / 即时 INT8)",
        "category": "diffusion_models",
        "filename": "seedvr2_7b_sharp_fp16.safetensors",
        "alt_filenames": ["seedvr2_7b_sharp_int8_convrot.safetensors", "seedvr2_7b_fp16.safetensors"],
        "size_gb": 15.35,
        "group": "upscaler",
        "role": "upscaler",
        "upscaler_family": "seedvr2",
        "precision": "fp16",
        "badge": "7B 旗舰锐度",
        "desc": "SeedVR2 7B Sharp（Tela 默认自动即时 ConvRot-256 量化为 INT8 运行，也可传 :quant=bf16 跑原精度），需搭配 SeedVR2 EMA VAE。",
        "ms_repo": "Comfy-Org/SeedVR2",
        "ms_path": "diffusion_models/seedvr2_7b_sharp_fp16.safetensors",
        "hf_repo": "Comfy-Org/SeedVR2",
        "hf_path": "diffusion_models/seedvr2_7b_sharp_fp16.safetensors",
    },
    {
        "id": "seedvr2_ema_vae",
        "name": "SeedVR2 3D EMA VAE 解码器 (FP16)",
        "category": "vae",
        "filename": "seedvr2_ema_vae_fp16.safetensors",
        "alt_filenames": ["ema_vae_fp16.safetensors", "seedvr2_ema_vae_bf16.safetensors"],
        "size_gb": 0.48,
        "group": "upscaler",
        "upscaler_family": "seedvr2",
        "precision": "fp16",
        "badge": "SeedVR2 配套",
        "desc": "SeedVR2 3B 与 7B Sharp 共用 3D Causal EMA VAE 解码器。",
        "ms_repo": "Comfy-Org/SeedVR2",
        "ms_path": "vae/seedvr2_ema_vae_fp16.safetensors",
        "hf_repo": "Comfy-Org/SeedVR2",
        "hf_path": "vae/seedvr2_ema_vae_fp16.safetensors",
    },
]

NON_H3_MODEL_KEYWORDS = (
    "flux",
    "klein",
    "wan2",
    "wan_",
    "ltx",
    "hunyuan",
    "qwen_image",
    "qwen-image",
    "qwen2",
    "qwen3.5",
    "z_image",
    "z-image",
    "sdxl",
    "sd3",
    "sd15",
    "cosmos",
    "mochi",
    "cogvideo",
    "ace_step",
    "music3",
    "controlnet",
    "pony",
    "illustrious",
    "relayvsr",
    "seedvr",
    "taeh3",
)

H3_FILENAME_HINTS = (
    "minimax",
    "h3",
    "singularity",
    "pika",
    "ref2v",
    "fl2v",
    "codecopsd",
    "ostris_h3",
    "pi_h3",
    "viggle",
    "remake",
    "anyflow",
    "fasth3",
    "omniref",
)

LEGAL_TELA_LORA_SUFFIXES = (
    ".lora_A.weight",
    ".lora_B.weight",
    ".lora_down.weight",
    ".lora_up.weight",
    ".lokr_w1",
    ".lokr_w2",
    ".alpha",
)


def is_h3_related_filename(name_low: str) -> bool:
    if any(kw in name_low for kw in NON_H3_MODEL_KEYWORDS):
        return False
    return any(h in name_low for h in H3_FILENAME_HINTS)


def is_non_h3_safetensors(file_name_low: str, keys: list[str]) -> bool:
    if any(kw in file_name_low for kw in NON_H3_MODEL_KEYWORDS):
        return True
    has_h3_name = any(w in file_name_low for w in H3_FILENAME_HINTS)
    has_h3_keys = any(
        ("adaln_t_table" in k or "audio_proj" in k or "blocks.40." in k or "dwd_pixel_refiner" in k)
        for k in keys
    )
    if has_h3_keys:
        return False
    sample_keys = keys[:80]
    # Note: Diffusers-format H3 LoRAs (including pi-H3) can contain `transformer_blocks.`,
    # so only reject `transformer_blocks.` when filename is NOT clearly H3-family.
    if any(
        ("double_blocks." in k or "single_blocks." in k or "down_blocks." in k or "up_blocks." in k or "input_blocks." in k or "lora_te" in k)
        for k in sample_keys
    ):
        return True
    if not has_h3_name and any("transformer_blocks." in k for k in sample_keys):
        return True
    return not has_h3_name


def _read_safetensors_header(file_path: Path) -> tuple[dict[str, Any] | None, str]:
    try:
        st_size = file_path.stat().st_size
        if st_size < 16:
            return None, "文件损坏或未下载完整"
        with open(file_path, "rb") as f:
            raw_len = f.read(8)
            if len(raw_len) < 8:
                return None, "文件损坏或未下载完整"
            header_len = struct.unpack("<Q", raw_len)[0]
            if header_len <= 0 or header_len > 100 * 1024 * 1024 or 8 + header_len > st_size:
                return None, "safetensors 文件头损坏或下载残缺"
            header = json.loads(f.read(header_len).decode("utf-8", errors="replace"))
        if not isinstance(header, dict):
            return None, "非标准 safetensors 文件头"
        # Quick truncation sanity check on max data_offsets end
        max_end = 0
        for k, meta in header.items():
            if k == "__metadata__" or not isinstance(meta, dict):
                continue
            offs = meta.get("data_offsets")
            if isinstance(offs, list) and len(offs) == 2 and isinstance(offs[1], int):
                if offs[1] > max_end:
                    max_end = offs[1]
        if max_end > 0 and (8 + header_len + max_end) > st_size:
            return None, "文件未下载完整（截断残件，请重新下载）"
        return header, ""
    except Exception as exc:
        return None, f"读取头部失败: {exc}"


def inspect_h3_lora_header(file_path: Path) -> dict[str, Any]:
    """Validates MiniMax-H3 LoRAs and pi-H3 adapters (<2ms)."""
    res = {
        "valid_tela_lora": False,
        "is_dwd_adapter": False,
        "is_h3_family": False,
        "role": "any",
        "reason": "",
    }
    name_low = file_path.name.lower()
    rel_low = str(file_path.parent.name).lower() + "/" + name_low

    header, err = _read_safetensors_header(file_path)
    if header is None:
        if is_h3_related_filename(rel_low):
            res["is_h3_family"] = True
            res["reason"] = err
        return res

    keys = [k for k in header.keys() if k != "__metadata__"]
    if not keys:
        return res

    # Detect pi-H3 1.5 DWD adapter (544 tensors + dwd_pixel_refiner)
    if "dwd_adapter" in name_low or any("dwd_pixel_refiner" in k for k in keys[:120]):
        res["is_h3_family"] = True
        res["is_dwd_adapter"] = True
        res["role"] = "dwd_adapter"
        # Tela v0.4.2+ also allows loading DWD adapter via --lora in Video VAE mode!
        res["valid_tela_lora"] = True
        return res

    # Detect pi-H3 1.5 standalone Video VAE adapter (e.g. pi_h3_1_5_4step_adapter/diffusion_pytorch_model.safetensors)
    if "pi_h3" in rel_low or "pih3" in rel_low:
        res["is_h3_family"] = True
        res["role"] = "fl2va"
        res["valid_tela_lora"] = True
        return res

    if is_non_h3_safetensors(name_low, keys):
        return res
    res["is_h3_family"] = True

    bad_keys = [
        k for k in keys
        if not k.endswith(LEGAL_TELA_LORA_SUFFIXES)
        and not re.search(r"\.(?:lora_A|lora_B|lora_down|lora_up|lora_mid)\.[^.]+\.weight$", k)
    ]
    if bad_keys:
        res["reason"] = f"含非标准 LoRA 权重层 ({bad_keys[0]})，属 ComfyUI 专属 Patch，Tela 暂不支持"
        return res

    if "codecopsd" in name_low:
        res["role"] = "codecopsd"
    elif "fl2v" in name_low or ("anyflow" in name_low and "t2v" in name_low):
        res["role"] = "fl2va"
    elif "ref2v" in name_low:
        res["role"] = "ref2va"
    else:
        res["role"] = "any"
    res["valid_tela_lora"] = True
    return res


def inspect_safetensors_header(file_path: Path, gpu_cc: int = 0, *, tela_version: str = "") -> dict[str, Any]:
    """Reads safetensors JSON header (<2ms) to check completeness, format, and Tela compatibility."""
    info: dict[str, Any] = {
        "valid": False,
        "is_tela_compatible": False,
        "is_h3_family": False,
        "has_adaln_table": False,
        "precision": "other",
        "is_pdd_image": False,
        "reason": "",
    }
    name_low = file_path.name.lower()
    header, err = _read_safetensors_header(file_path)
    if header is None:
        info["is_h3_family"] = is_h3_related_filename(name_low)
        info["reason"] = err
        return info

    info["valid"] = True
    keys = [k for k in header.keys() if k != "__metadata__"]
    meta = header.get("__metadata__") if isinstance(header.get("__metadata__"), dict) else {}
    info["is_h3_family"] = not is_non_h3_safetensors(name_low, keys)
    if not info["is_h3_family"]:
        return info

    has_adaln_table = any(("adaln_t_table" in k or "time_embedder.table" in k) for k in keys)
    has_time_embedder = any(("time_embedder." in k and "time_embedder.table" not in k) for k in keys)
    can_synthesize_adaln = any("time_embedder.proj_in.weight" in k for k in keys)
    has_nvfp4_scales = any("weight_scale_2" in k for k in keys[:150])
    has_int4_qweight = any(("q_weight" in k or "qweight" in k) for k in keys[:150])
    has_audio_proj = any("audio_proj" in k or "audio_out" in k for k in keys)
    pdd_steps = int(meta.get("pdd_steps") or 0) if str(meta.get("pdd_steps", "")).isdigit() else 0

    info["has_adaln_table"] = has_adaln_table
    info["is_pdd_image"] = (pdd_steps > 1 and not has_audio_proj) or ("image" in name_low and not has_audio_proj)

    # Determine quantization precision
    if "fp8" in name_low:
        precision = "fp8"
    elif "nvfp4" in name_low or has_nvfp4_scales:
        precision = "nvfp4"
    elif "int4" in name_low or "w4a4" in name_low or "w4a8" in name_low or has_int4_qweight:
        precision = "int4"
    elif "int8" in name_low or "convrot" in name_low:
        precision = "int8"
    elif "bf16" in name_low:
        precision = "bf16"
    else:
        precision = "other"
    info["precision"] = precision

    if precision == "fp8":
        info["reason"] = "ComfyUI FP8 格式，Tela 引擎不支持（请用同底座 NVFP4 / INT4 / INT8）"
        return info

    if precision in ("int4", "nvfp4") and not has_adaln_table:
        info["reason"] = "仅含 Block Sidecar（缺 adaln_t_table），非自包含权重；请下载完整版或用 tela quantize 导出"
        return info

    if (
        has_time_embedder
        and not has_adaln_table
        and precision not in ("int4", "nvfp4")
        and not (can_synthesize_adaln and _tela_supports_unpruned_adaln(tela_version))
    ):
        info["reason"] = (
            "未剪枝原版（缺 adaln_t_table）：tela < 0.5.20 不支持；"
            "请升级 0.5.20+ 或使用带 pruned / int4 / nvfp4 的权重"
        )
        return info

    if precision == "nvfp4" and gpu_cc > 0 and gpu_cc < 120:
        info["reason"] = f"Blackwell RTX 50 系专属 (sm_120+)，当前显卡 (sm_{gpu_cc}) 无法运行，请用 INT4 或 INT8"
        return info

    if precision not in ("nvfp4", "int4", "int8", "bf16"):
        info["reason"] = "未知量化格式，Tela 仅支持 NVFP4 / INT4 / INT8 / BF16"
        return info

    info["is_tela_compatible"] = True
    return info


def inspect_upscaler_header(file_path: Path) -> dict[str, Any]:
    """Inspects a safetensors checkpoint for native RelayVSR or SeedVR2 compatibility."""
    import math

    name_low = file_path.name.lower()
    res: dict[str, Any] = {
        "valid": False,
        "is_upscaler": False,
        "family": "",
        "variant": "",
        "scale_factor": 2,
        "precision": "other",
        "supports_bf16_optout": False,
        "reason": "",
    }
    header, err = _read_safetensors_header(file_path)
    if header is None:
        if "relayvsr" in name_low or "seedvr" in name_low:
            res["is_upscaler"] = True
            res["reason"] = err
        return res

    # Detect RelayVSR DiT
    relay_pfx = None
    for pfx in ("", "model.diffusion_model.", "diffusion_model."):
        if (
            f"{pfx}lq_proj_in.conv1.weight" in header
            and f"{pfx}positive_conditioning" in header
            and f"{pfx}patch_embedding.weight" in header
            and f"{pfx}blocks.0.self_attn.q.weight" in header
        ):
            relay_pfx = pfx
            break

    if relay_pfx is not None:
        res["is_upscaler"] = True
        res["family"] = "relayvsr"
        conv1 = header.get(f"{relay_pfx}lq_proj_in.conv1.weight") or {}
        shape = conv1.get("shape") or []
        scale_factor = 2
        if len(shape) == 4 and int(shape[1]) > 0 and int(shape[1]) % 3 == 0:
            unshuffle = math.isqrt(int(shape[1]) // 3)
            if unshuffle * unshuffle == int(shape[1]) // 3 and unshuffle % 4 == 0:
                scale_factor = unshuffle // 4
        res["scale_factor"] = scale_factor
        q0 = header.get(f"{relay_pfx}blocks.0.self_attn.q.weight") or {}
        dt = str(q0.get("dtype") or "").upper()
        if dt == "I8":
            res["precision"] = "int8"
        elif dt in ("BF16", "F16", "F32"):
            res["precision"] = "bf16" if dt == "BF16" else "fp16"
            res["supports_bf16_optout"] = True
        else:
            res["precision"] = dt.lower() or "other"
            res["reason"] = f"RelayVSR 不支持权重类型 {dt or 'unknown'}（仅支持 INT8 / BF16 / FP16）"
            return res
        if scale_factor not in (2, 4):
            res["reason"] = f"RelayVSR 仅支持 ×2 / ×4，检测到 ×{scale_factor} 暂未受支持"
            return res
        res["variant"] = f"x{scale_factor}"
        res["valid"] = True
        return res

    # Detect SeedVR2 DiT
    svr_pfx = None
    for pfx in ("", "model.diffusion_model.", "diffusion_model."):
        has_core = (
            f"{pfx}vid_in.proj.weight" in header
            and f"{pfx}positive_conditioning" in header
            and f"{pfx}negative_conditioning" in header
        )
        has_blk0 = (
            f"{pfx}blocks.0.attn.proj_qkv.vid.weight" in header
            or f"{pfx}blocks.0.attn.proj_qkv.all.weight" in header
        )
        if has_core and has_blk0:
            svr_pfx = pfx
            break

    if svr_pfx is not None:
        res["is_upscaler"] = True
        res["family"] = "seedvr2"
        vid_in = header.get(f"{svr_pfx}vid_in.proj.weight") or {}
        vshape = vid_in.get("shape") or []
        dim = int(vshape[0]) if vshape else 0
        res["variant"] = "7b" if dim >= 3000 else "3b"
        b0_br = "vid" if f"{svr_pfx}blocks.0.attn.proj_qkv.vid.weight" in header else "all"
        qkv0 = header.get(f"{svr_pfx}blocks.0.attn.proj_qkv.{b0_br}.weight") or {}
        dt = str(qkv0.get("dtype") or "").upper()
        if dt == "I8":
            res["precision"] = "int8"
        elif dt in ("BF16", "F16", "F32"):
            res["precision"] = "bf16" if dt in ("BF16", "F32") else "fp16"
            res["supports_bf16_optout"] = True
        else:
            res["precision"] = "fp8" if dt == "F8_E4M3" else (dt.lower() or "other")
            res["reason"] = f"SeedVR2 暂不支持权重类型 {dt or 'unknown'}（仅支持 INT8 ConvRot 或 FP16 / BF16）"
            return res
        res["valid"] = True
        return res

    return res


def inspect_upscaler_vae_header(file_path: Path) -> dict[str, Any]:
    """Inspects a vae/*.safetensors file for RelayVSR Flash VAE or SeedVR2 EMA VAE compatibility."""
    name_low = file_path.name.lower()
    res: dict[str, Any] = {"valid": False, "family": "", "upscale_factor": 2, "reason": ""}
    header, err = _read_safetensors_header(file_path)
    if header is None:
        return res
    if (
        "condition_encoder.projection.weight" in header
        and "backbone.blocks.0.attention.key_norm.weight" in header
    ):
        res["family"] = "relayvsr"
        meta = header.get("__metadata__") if isinstance(header.get("__metadata__"), dict) else {}
        cfg_raw = str(meta.get("config") or "").strip()
        if not cfg_raw:
            res["reason"] = "RelayVSR Flash VAE 缺少必需的 __metadata__.config"
            return res
        try:
            cfg_j = json.loads(cfg_raw)
            uf = int(cfg_j.get("upscale_factor") or 0)
            res["upscale_factor"] = uf
            if uf not in (2, 4):
                res["reason"] = f"Flash VAE 放大倍数 ×{uf} 暂不受支持（当前支持 ×2 / ×4）"
                return res
        except Exception:
            res["reason"] = "RelayVSR Flash VAE 元数据 JSON 解析失败"
            return res
        res["valid"] = True
        return res

    if ("seedvr2" in name_low or "ema_vae" in name_low) and any(
        k in header for k in ("encoder.conv_in.weight", "decoder.conv_in.weight")
    ):
        res["family"] = "seedvr2"
        res["valid"] = True
        return res

    return res


def inspect_latent_upscaler_header(file_path: Path) -> dict[str, Any]:
    """Inspects a latent_upscale_models/*.safetensors file for 3D-Conv H3 Latent Upscaler compatibility."""
    res: dict[str, Any] = {
        "valid": False,
        "is_latent_upscaler": False,
        "channels": 0,
        "precision": "other",
        "reason": "",
    }
    header, err = _read_safetensors_header(file_path)
    if header is None:
        if "upscal" in file_path.name.lower():
            res["is_latent_upscaler"] = True
            res["reason"] = err
        return res

    if "conv_in.weight" in header and "embed.0.weight" in header:
        res["is_latent_upscaler"] = True
    req_keys = (
        "conv_in.weight",
        "conv_in.bias",
        "in_blocks.0.emb_layers.1.weight",
        "in_blocks.1.dwconv.weight",
        "conv_out.weight",
        "conv_out.bias",
        "embed.0.weight",
        "embed.0.bias",
        "embed.2.weight",
        "embed.2.bias",
        "norm_out.weight",
        "norm_out.bias",
    )
    ci = header.get("conv_in.weight") or {}
    cshape = ci.get("shape") or []
    if len(cshape) == 4:
        res["reason"] = "2D-Conv 潜空间超分权重暂不受 Tela 支持，请使用 3D-Conv 版本（如 minimax_h3_latent_upscaler_3d_conv_v1_bf16）"
        return res
    missing = [k for k in req_keys if k not in header]
    if missing:
        if res["is_latent_upscaler"]:
            res["reason"] = f"潜空间超分权重缺少必要张量 {missing[0]}"
        return res

    dt = str(ci.get("dtype") or "").upper()
    if dt not in ("BF16", "F16", "F32"):
        res["reason"] = f"潜空间超分暂不支持权重精度 {dt or 'unknown'}（仅支持 BF16 / F16 / F32）"
        return res
    if len(cshape) != 5 or int(cshape[1]) != 24 or int(cshape[2]) != 3 or int(cshape[3]) != 3 or int(cshape[4]) != 3:
        res["reason"] = f"conv_in.weight 形状无效 ({cshape})，预期为 [C, 24, 3, 3, 3]"
        return res
    ch = int(cshape[0])
    if ch <= 0 or (ch % 32) != 0:
        res["reason"] = f"潜空间超分通道数 {ch} 必须为 32 的正整数倍"
        return res

    res["channels"] = ch
    res["precision"] = "bf16" if dt == "BF16" else ("fp16" if dt == "F16" else "fp32")
    res["valid"] = True
    return res


def inspect_controlnet_header(file_path: Path) -> dict[str, Any]:
    """Inspects a model_patches/*.safetensors file for MiniMax-H3 Fun ControlNet compatibility."""
    res: dict[str, Any] = {
        "valid": False,
        "is_controlnet": False,
        "version": "",
        "blocks": 0,
        "in_channels": 0,
        "precision": "other",
        "reason": "",
    }
    header, err = _read_safetensors_header(file_path)
    if header is None:
        if "controlnet" in file_path.name.lower():
            res["is_controlnet"] = True
            res["reason"] = err
        return res

    if "control_proj_in.weight" not in header and not any(k.startswith("control_blocks.") for k in header if k != "__metadata__"):
        return res
    res["is_controlnet"] = True

    req_keys = (
        "control_proj_in.weight",
        "control_blocks.0.adaln_proj.linear.weight",
        "control_blocks.0.after_proj.weight",
        "control_blocks.0.before_proj.weight",
        "control_blocks.0.attn.qkv_proj.weight",
        "control_blocks.0.attn.q_norm.weight",
        "control_blocks.0.mlp.fc1.weight",
    )
    missing = [k for k in req_keys if k not in header]
    if missing:
        res["reason"] = f"非 MiniMax-H3 Fun ControlNet 权重（缺少 {missing[0]}）"
        return res

    blocks = 0
    while f"control_blocks.{blocks}.after_proj.weight" in header:
        blocks += 1
    res["blocks"] = blocks
    if blocks <= 0 or blocks > 10:
        res["reason"] = f"ControlNet 层数 ({blocks}) 超出支持范围 [1..10]"
        return res

    meta = header.get("__metadata__") if isinstance(header.get("__metadata__"), dict) else {}
    places_raw = str(meta.get("control_blocks_places") or "").strip()
    if places_raw:
        try:
            places = json.loads(places_raw)
            if not isinstance(places, list) or len(places) != blocks or not all(isinstance(x, int) for x in places):
                res["reason"] = "control_blocks_places 元数据格式无效"
                return res
        except Exception:
            res["reason"] = "control_blocks_places 元数据 JSON 解析失败"
            return res

    proj = header.get("control_proj_in.weight") or {}
    pshape = proj.get("shape") or []
    if len(pshape) != 2 or int(pshape[0]) != 5376 or int(pshape[1]) % 4 != 0 or int(pshape[1]) // 4 < 24:
        res["reason"] = f"control_proj_in.weight 形状无效 ({pshape})，需匹配 H3 hidden=5376"
        return res
    res["in_channels"] = int(pshape[1]) // 4

    adaln = header.get("control_blocks.0.adaln_proj.linear.weight") or {}
    ashape = adaln.get("shape") or []
    adaln_form = str(meta.get("minimax_h3_fun_controlnet") or "").strip()
    if len(ashape) != 2 or int(ashape[0]) != 96768 or int(ashape[1]) != 8 or (adaln_form and adaln_form != "adaln_basis"):
        res["reason"] = "未剪枝原版 ControlNet 暂不受支持；请使用带 _pruned_ (adaln_basis) 的权重文件"
        return res

    qkv = header.get("control_blocks.0.attn.qkv_proj.weight") or {}
    dt = str(qkv.get("dtype") or "").upper()
    if dt == "I8":
        res["precision"] = "int8"
    elif dt in ("BF16", "F16", "F32"):
        res["precision"] = "bf16"
    else:
        res["reason"] = f"ControlNet 暂不支持权重类型 {dt or 'unknown'}（仅支持 INT8 / BF16）"
        return res

    res["version"] = "v2" if blocks >= 10 else "v1"
    res["valid"] = True
    return res


def inspect_dial_header(file_path: Path) -> dict[str, Any]:
    """Inspects a dials/*.safetensors or loras/dials/*.safetensors steering vector for MiniMax-H3 compatibility."""
    res: dict[str, Any] = {
        "valid": False,
        "is_dial": False,
        "has_shift": False,
        "has_bias": False,
        "reason": "",
    }
    header, err = _read_safetensors_header(file_path)
    if header is None:
        return res

    shift_keys = ("diffusion_model.token_refiner.dials_shift", "token_refiner.dials_shift")
    bias_keys = ("diffusion_model.condition_proj.diff_b", "condition_proj.diff_b")
    shift_k = next((k for k in shift_keys if k in header), "")
    bias_k = next((k for k in bias_keys if k in header), "")
    if not shift_k and not bias_k:
        return res
    res["is_dial"] = True

    meta = header.get("__metadata__") if isinstance(header.get("__metadata__"), dict) else {}
    fam = meta.get("model_family") if "model_family" in meta else meta.get("__metadata__.model_family")
    if isinstance(fam, str) and fam.strip():
        norm_fam = re.sub(r"[-_]", " ", fam.strip().lower())
        if norm_fam != "minimax h3":
            res["reason"] = f"Dial 声明模型族为 '{fam}'，仅支持 minimax_h3"
            return res

    for key in (shift_k, bias_k):
        if not key:
            continue
        tv = header.get(key) or {}
        if str(tv.get("dtype") or "").upper() != "BF16":
            res["reason"] = f"Dial 张量 {key} 必须为 BF16"
            return res
        sh = tv.get("shape") or []
        valid_shape = (len(sh) == 1 and int(sh[0]) == 5376) or (
            len(sh) == 2 and sorted(int(x) for x in sh) == [1, 5376]
        )
        if not valid_shape:
            res["reason"] = f"Dial 张量 {key} 形状无效 ({sh})，预期为 [5376]"
            return res

    res["has_shift"] = bool(shift_k)
    res["has_bias"] = bool(bias_k)
    res["valid"] = True
    return res


def _parse_ver_tuple(ver: str) -> tuple[int, int, int] | None:
    raw = (ver or "").strip().lstrip("vV")
    if not raw:
        return None
    nums: list[int] = []
    for part in raw.split("-", 1)[0].split("+")[0].split(".")[:3]:
        digits = ""
        for ch in part:
            if ch.isdigit():
                digits += ch
            else:
                break
        if not digits:
            break
        nums.append(int(digits))
    if not nums:
        return None
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def _tela_supports_ampere_nvfp4(tela_version: str) -> bool:
    parsed = _parse_ver_tuple(tela_version)
    return parsed is not None and parsed >= (0, 5, 11)


def _tela_supports_unpruned_adaln(tela_version: str) -> bool:
    parsed = _parse_ver_tuple(tela_version)
    return parsed is None or parsed >= (0, 5, 20)


def inspect_text_encoder_header(
    file_path: Path,
    gpu_cc: int = 0,
    *,
    allow_ampere_nvfp4: bool = False,
) -> dict[str, Any]:
    """Checks if a text_encoders/*.safetensors file is a compatible H3 Qwen3-VL encoder (INT8/W4A8/NVFP4)."""
    name_low = file_path.name.lower()
    res: dict[str, Any] = {"valid": False, "is_h3": False, "precision": "other", "reason": ""}
    if not ("qwen3" in name_low and ("h3" in name_low or "minimax" in name_low)):
        return res
    res["is_h3"] = True
    if "8b" in name_low or "recovered" in name_low:
        res["reason"] = "ComfyUI 魔改 8B 编码器，纯 C++ 引擎 Tela 不支持"
        return res
    header, err = _read_safetensors_header(file_path)
    if header is None:
        res["reason"] = err
        return res

    keys = [k for k in header.keys() if k != "__metadata__"]
    is_nvfp4 = (
        "nvfp4" in name_low
        or "awq" in name_low
        or any("weight_scale_2" in k or ".qzeros" in k for k in keys)
    )
    is_w4a8 = (not is_nvfp4) and (
        "int4" in name_low
        or "w4a8" in name_low
        or any(("q_weight" in k or "qweight" in k) for k in keys)
    )
    if is_nvfp4:
        res["precision"] = "nvfp4_awq" if "awq" in name_low else "nvfp4"
        min_cc = 86 if allow_ampere_nvfp4 else 120
        if gpu_cc > 0 and gpu_cc < min_cc:
            if allow_ampere_nvfp4:
                res["reason"] = f"NVFP4 文本编码器需 RTX 30/40/50 系 (sm_86+)，当前显卡为 sm_{gpu_cc}，请改用 INT4 W4A8 或 INT8"
            else:
                res["reason"] = f"Blackwell RTX 50 系专属 (sm_120+)，当前显卡 (sm_{gpu_cc}) 无法运行 NVFP4 文本编码器，请改用 INT4 W4A8 或 INT8（或升级 tela v0.5.11+）"
            return res
    elif is_w4a8:
        res["precision"] = "w4a8"
    else:
        # BF16 Qwen3-VL encoders are valid (`--quant text=bf16`, h3/options.cpp) — classify
        # honestly by inspecting ALL tensor dtypes: quantized int8/fp8 markers anywhere win,
        # otherwise BF16/F16 weights (real BF16 encoders commonly mix in F32 norm/scale
        # tensors, so an exact {BF16}-only sample set would misclassify them as int8).
        all_dtypes = {
            str((header.get(k) or {}).get("dtype") or "").upper()
            for k in keys
        }
        if "int8" in name_low or "convrot" in name_low or bool(all_dtypes & {"I8", "U8", "F8_E4M3", "F8_E5M2"}):
            res["precision"] = "int8"
        elif "bf16" in name_low or bool(all_dtypes & {"BF16", "F16"}):
            res["precision"] = "bf16"
        else:
            res["precision"] = "int8"

    res["valid"] = True
    return res


def flatten_subfolders_with_hardlinks(models_dir: Path) -> list[str]:
    """Safely maps ONLY MiniMax-H3 .safetensors inside nested subfolders to category root via 0-byte hardlinks.
    Never touches Flux/Wan/SDXL/Qwen-Image files and never copies multi-GB files on hardlink failure.
    """
    linked: list[str] = []
    for sub in ("vae", "loras", "diffusion_models", "text_encoders", "refmods"):
        cat_dir = models_dir / sub
        if not cat_dir.is_dir():
            continue
        for p in cat_dir.rglob("*.safetensors"):
            if p.parent == cat_dir:
                continue
            rel_low = str(p.relative_to(cat_dir)).lower()
            # Preserve pi-H3 adapter subfolder intact (tela loads it via relative path)
            if "pi_h3" in rel_low and p.name.lower() == "diffusion_pytorch_model.safetensors":
                continue
            if sub != "refmods" and not is_h3_related_filename(rel_low):
                continue
            dst = cat_dir / p.name
            if dst.exists():
                continue
            try:
                os.link(str(p), str(dst))
                linked.append(f"{sub}/{p.name} <- {p.relative_to(cat_dir)}")
            except OSError:
                pass
    return linked


def build_bundle_model_ids(precision: str, playstyles: list[str], gpu_cc: int = 0) -> list[str]:
    """Resolves user-selected playstyles (swap/image/video/remake) + precision (nvfp4/int4/int8) to catalog IDs."""
    prec = precision.lower().strip()
    if prec == "nvfp4" and gpu_cc > 0 and gpu_cc < 120:
        prec = "int4"
    if prec not in ("nvfp4", "int4", "int8"):
        prec = "nvfp4" if gpu_cc >= 120 else "int4"

    if prec == "nvfp4":
        text_enc_id = "qwen3vl_nvfp4_awq"
    elif prec == "int4":
        text_enc_id = "qwen3vl_int4"
    else:
        text_enc_id = "qwen3vl_int8"

    chosen = {str(p).lower().strip() for p in (playstyles or []) if str(p).strip()}
    base_playstyles = chosen & {"swap", "image", "video", "remake"}
    upscale_playstyles = chosen & {
        "upscale",
        "upscale_relayvsr",
        "upscale_relayvsr_x4",
        "upscale_seedvr2_3b",
        "upscale_seedvr2_7b",
    }
    addon_playstyles = chosen & {"latent_upscaler", "latent_upscaler_lms", "controlnet_v2"}
    if not base_playstyles and not upscale_playstyles and not addon_playstyles:
        base_playstyles = {"swap"}

    ids: list[str] = []
    if base_playstyles:
        ids.extend([
            text_enc_id,
            "video_vae_int8",
            "audio_vae_fp32",
            "image_vae_2d",
        ])

    if "swap" in base_playstyles:
        if prec == "nvfp4":
            ids.append("dit_ref2va_nvfp4")
        elif prec == "int8":
            ids.append("dit_singularity_int8")
        else:
            ids.append("dit_ref2va_int4")
        ids.append("lora_pika_ref2va_6step")

    if "image" in base_playstyles:
        if prec == "nvfp4" and (gpu_cc == 0 or gpu_cc >= 120):
            ids.append("dit_image_nvfp4")
        elif prec == "int8":
            ids.append("dit_image_int8")
        else:
            ids.append("dit_image_int4")

    if "video" in base_playstyles:
        if prec == "nvfp4":
            ids.append("dit_fl2va_nvfp4")
        elif prec == "int8":
            ids.append("dit_fl2va_int8")
        else:
            ids.append("dit_fl2va_int4")
        ids.append("lora_lightx2v_fl2va_8step")

    if "remake" in base_playstyles:
        if prec == "nvfp4":
            ids.extend(["dit_viggle_remake_swap_nvfp4", "dit_viggle_remake_edit_nvfp4"])
        elif prec == "int4":
            ids.extend(["dit_viggle_remake_swap_int4", "dit_viggle_remake_edit_int4"])
        else:
            ids.extend(["dit_viggle_remake_swap_int8", "dit_viggle_remake_edit_int8"])

    if "upscale" in upscale_playstyles or "upscale_relayvsr" in upscale_playstyles:
        ids.extend(["relayvsr_x2_dit", "relayvsr_x2_vae"])
    if "upscale_relayvsr_x4" in upscale_playstyles:
        ids.extend(["relayvsr_x4_dit", "relayvsr_x4_vae"])
    if "upscale_seedvr2_3b" in upscale_playstyles:
        ids.extend(["seedvr2_3b_dit", "seedvr2_ema_vae"])
    if "upscale_seedvr2_7b" in upscale_playstyles:
        ids.extend(["seedvr2_7b_sharp_dit", "seedvr2_ema_vae"])
    if "latent_upscaler" in addon_playstyles:
        ids.append("latent_upscaler_3d_conv")
    if "latent_upscaler_lms" in addon_playstyles:
        ids.append("latent_upscaler_lms_v01")
    if "controlnet_v2" in addon_playstyles:
        ids.append("controlnet_union_v2_int8")

    # Deduplicate preserving order
    seen: set[str] = set()
    out: list[str] = []
    for mid in ids:
        if mid not in seen:
            seen.add(mid)
            out.append(mid)
    return out


def _collect_search_roots(models_dir: Path | None, extra_roots: list[Path] | None = None) -> list[tuple[Path, bool]]:
    roots: list[tuple[Path, bool]] = []
    seen: set[str] = set()
    if models_dir and models_dir.is_dir():
        norm = os.path.normcase(str(models_dir.resolve()))
        seen.add(norm)
        roots.append((models_dir, False))
    for r in extra_roots or []:
        if not r or not r.is_dir():
            continue
        try:
            norm = os.path.normcase(str(r.resolve()))
        except OSError:
            norm = os.path.normcase(str(r))
        if norm not in seen:
            seen.add(norm)
            roots.append((r, True))
    return roots


def _iter_category_safetensors(cat_dir: Path) -> list[Path]:
    """Lists `.safetensors` files under a model category directory, top-level first then subfolders cleanly."""
    if not cat_dir.is_dir():
        return []
    found: list[tuple[int, str, Path]] = []
    for p in cat_dir.rglob("*.safetensors"):
        try:
            rel_parts = p.relative_to(cat_dir).parts
        except ValueError:
            continue
        if any(part.startswith(".") or part == "_studio_dl_tmp" for part in rel_parts[:-1]):
            continue
        found.append((len(rel_parts), str(p.relative_to(cat_dir)).lower(), p))
    found.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in found]


def resolve_model_cli_spec(name_or_rel: str, records: list[dict[str, Any]]) -> str:
    """Returns bare filename for top-level models, or absolute path for nested subfolder models (avoiding hardlink copies)."""
    raw = (name_or_rel or "").strip()
    if not raw or raw.lower() in ("auto", "none", "off"):
        return raw
    if Path(raw).is_absolute():
        return raw
    low = raw.replace("\\", "/").lower()
    base_low = Path(raw).name.lower()
    for rec in records or []:
        fname = str(rec.get("filename") or "").replace("\\", "/")
        abs_p = str(rec.get("abs_path") or "").strip()
        if not fname:
            continue
        if fname.lower() == low or (low != "diffusion_pytorch_model.safetensors" and Path(fname).name.lower() == base_low):
            if ("/" in fname or rec.get("from_fallback")) and abs_p:
                return abs_p
            return fname
    return raw


def scan_models_directory(
    models_dir: Path | None,
    gpu_cc: int = 0,
    extra_roots: list[Path] | None = None,
    *,
    tela_version: str = "",
) -> dict[str, Any]:
    """Scans primary + read-only fallback roots recursively for valid H3 checkpoints, LoRAs, RefMods, Text Encoders, and VAEs."""
    ampere_nvfp4_ok = _tela_supports_ampere_nvfp4(tela_version)
    search_roots = _collect_search_roots(models_dir, extra_roots)
    result: dict[str, Any] = {
        "models_dir": str(models_dir) if models_dir else "",
        "exists": bool(models_dir and models_dir.is_dir()),
        "search_roots": [{"path": str(r), "fallback": fb} for r, fb in search_roots],
        "catalog": [],
        "available_dit": [],
        "incompatible_dit": [],
        "available_loras": [],
        "available_dwd_adapters": [],
        "available_text_encoders": [],
        "available_image_vaes": [],
        "available_upscalers": [],
        "available_upscaler_vaes": [],
        "available_latent_upscalers": [],
        "available_controlnets": [],
        "available_dials": [],
        "available_refmods": [],
        "core_ready": False,
        "ready_for_image": False,
        "ready_for_video": False,
        "ready_for_swap": False,
        "ready_for_relayvsr": False,
        "ready_for_relayvsr_x2": False,
        "ready_for_relayvsr_x4": False,
        "ready_for_seedvr2_3b": False,
        "ready_for_seedvr2_7b": False,
        "ready_for_upscale": False,
        "ready_for_latent_upscaler": False,
        "ready_for_controlnet": False,
        "has_h3_image_dit": False,
        "has_viggle_remake_swap": False,
        "has_viggle_remake_edit": False,
    }
    if not search_roots:
        for item in MODEL_CATALOG:
            entry = dict(item)
            entry["installed"] = False
            entry["matched_file"] = ""
            entry["from_fallback"] = False
            result["catalog"].append(entry)
        return result

    # 1. Inspect catalog entries across primary + fallback roots (top-level first, then subfolders read-only)
    cat_files_cache: dict[tuple[str, str], list[Path]] = {}

    def _root_cat_files(root: Path, category: str) -> list[Path]:
        ck = (os.path.normcase(str(root)), category)
        if ck not in cat_files_cache:
            cat_files_cache[ck] = _iter_category_safetensors(root / category)
        return cat_files_cache[ck]

    for item in MODEL_CATALOG:
        candidates = [item["filename"]] + list(item.get("alt_filenames", []))
        cand_set = {c.lower() for c in candidates}
        matched = ""
        matched_abs = ""
        matched_fb = False
        cat_folders = ("diffusion_models", "upscale_models") if item.get("role") == "upscaler" else (item["category"],)
        for root, is_fb in search_roots:
            for folder in cat_folders:
                cat_dir = root / folder
                direct_cands = [cat_dir / c for c in candidates if (cat_dir / c).is_file()]
                nested_cands = [p for p in _root_cat_files(root, folder) if p.name.lower() in cand_set and p not in direct_cands]
                for p in direct_cands + nested_cands:
                    if item.get("role") == "upscaler":
                        uh = inspect_upscaler_header(p)
                        if not uh["valid"]:
                            continue
                        if item.get("upscaler_family") == "relayvsr" and item.get("scale_factor"):
                            if int(uh.get("scale_factor") or 2) != int(item["scale_factor"]):
                                continue
                    elif item.get("role") == "latent_upscaler":
                        lh = inspect_latent_upscaler_header(p)
                        if not lh["valid"]:
                            continue
                    elif item.get("role") == "controlnet":
                        ch = inspect_controlnet_header(p)
                        if not ch["valid"]:
                            continue
                    elif item["category"] == "diffusion_models":
                        h = inspect_safetensors_header(p, gpu_cc=gpu_cc, tela_version=tela_version)
                        if not h["is_tela_compatible"]:
                            continue
                    elif item["category"] == "text_encoders":
                        th = inspect_text_encoder_header(p, gpu_cc=gpu_cc, allow_ampere_nvfp4=ampere_nvfp4_ok)
                        if not th["valid"]:
                            continue
                    elif item.get("upscaler_family"):
                        uv = inspect_upscaler_vae_header(p)
                        if not uv["valid"] or uv["family"] != item.get("upscaler_family"):
                            continue
                        if item.get("upscaler_family") == "relayvsr" and item.get("scale_factor"):
                            if int(uv.get("upscale_factor") or 2) != int(item["scale_factor"]):
                                continue
                    else:
                        hdr, _ = _read_safetensors_header(p)
                        if hdr is None:
                            continue
                    matched = p.name
                    matched_abs = str(p)
                    matched_fb = is_fb
                    break
                if matched:
                    break
            if matched:
                break
        entry = dict(item)
        entry["installed"] = bool(matched)
        entry["matched_file"] = matched
        entry["abs_path"] = matched_abs
        entry["from_fallback"] = matched_fb
        result["catalog"].append(entry)

    # 2. Scan diffusion_models across roots recursively (no hardlink flattening required)
    seen_dit: set[str] = set()
    for root, is_fb in search_roots:
        dit_dir = root / "diffusion_models"
        for p in _root_cat_files(root, "diffusion_models"):
            key_name = p.name.lower()
            if key_name in seen_dit or p.stat().st_size < 10 * 1024 * 1024:
                continue
            h = inspect_safetensors_header(p, gpu_cc=gpu_cc, tela_version=tela_version)
            if not h.get("is_h3_family", False):
                continue
            rel_name = p.name if p.parent == dit_dir else str(p.relative_to(dit_dir)).replace("\\", "/")
            if "viggle" in key_name or "remake" in key_name:
                role = "remake_edit" if "edit" in key_name else "remake_swap"
            elif "ref2va" in key_name or "singularity" in key_name or "omniref" in key_name or "fasth3" in key_name:
                role = "ref2va"
            elif "fl2va" in key_name:
                role = "fl2va"
            elif h.get("is_pdd_image") or "image" in key_name:
                role = "image"
            else:
                role = "general"
            if "runtime_mixed" in key_name and h.get("is_tela_compatible", False):
                h = dict(h)
                h["is_tela_compatible"] = False
                h["reason"] = "混合 runtime 量化底模：comfy_quant 布局与 Tela 不兼容，加载会直接退出"
            rec = {
                "filename": rel_name,
                "abs_path": str(p),
                "size_gb": round(p.stat().st_size / (1024**3), 2),
                "role": role,
                "precision": h["precision"],
                "has_adaln_table": h.get("has_adaln_table", False),
                "compatible": h["is_tela_compatible"],
                "reason": h["reason"],
                "from_fallback": is_fb,
                "source_root": str(root),
            }
            if rec["compatible"]:
                seen_dit.add(key_name)
                result["available_dit"].append(rec)
            else:
                result["incompatible_dit"].append(rec)

    prec_order = {"nvfp4": 0, "int4": 1, "int8": 2, "bf16": 3} if gpu_cc >= 120 else {"int4": 0, "int8": 1, "bf16": 2, "nvfp4": 9}
    role_order = {"ref2va": 0, "fl2va": 1, "remake_swap": 2, "remake_edit": 3, "general": 4, "image": 5}
    result["available_dit"].sort(
        key=lambda d: (role_order.get(d["role"], 9), prec_order.get(d["precision"], 9), d["filename"].lower())
    )

    # 3. Scan loras/ recursively across nested subfolders without writing hardlinks into ComfyUI loras/ root
    seen_loras: set[str] = set()
    for root, is_fb in search_roots:
        lora_dir = root / "loras"
        for p in _root_cat_files(root, "loras"):
            rel_name = str(p.relative_to(lora_dir)).replace("\\", "/")
            dedupe_key = rel_name.lower() if p.name.lower() == "diffusion_pytorch_model.safetensors" else p.name.lower()
            if dedupe_key in seen_loras or p.stat().st_size <= 1024 * 1024:
                continue
            lh = inspect_h3_lora_header(p)
            if lh["valid_tela_lora"]:
                seen_loras.add(dedupe_key)
                rec = {
                    "filename": rel_name,
                    "abs_path": str(p),
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "role": lh["role"],
                    "is_dwd_adapter": lh["is_dwd_adapter"],
                    "from_fallback": is_fb,
                }
                result["available_loras"].append(rec)
                if lh["is_dwd_adapter"]:
                    result["available_dwd_adapters"].append(rec)
            elif lh["is_h3_family"] and lh["reason"]:
                result["incompatible_dit"].append({
                    "filename": f"loras/{rel_name}",
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "role": "lora",
                    "precision": "other",
                    "compatible": False,
                    "reason": lh["reason"],
                })
    result["available_loras"].sort(
        key=lambda x: (
            0 if "pika_h3_flex" in x["filename"].lower() else (
                1 if "fl2v_turbo_8step" in x["filename"].lower() else (
                    2 if "anyflow2" in x["filename"].lower() else 3
                )
            ),
            x["filename"].lower(),
        )
    )

    # 4. Scan text_encoders/ recursively (v0.5.11+ unlocks NVFP4_AWQ on Ampere/Ada sm_86+)
    seen_te: set[str] = set()
    te_labels = {
        "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors": "官方 Qwen3-VL 32B NVFP4 AWQ (50系极速 · 30/40可用)",
        "qwen3vl_32b_minimax_h3_nvfp4.safetensors": "Qwen3-VL 32B NVFP4 (本地量化)",
        "qwen3vl_32b_minimax_h3_int4.safetensors": "官方 Qwen3-VL 32B INT4 W4A8 (轻量首推)",
        "qwen3vl_32b_minimax_h3_int8_convrot.safetensors": "官方 Qwen3-VL 32B INT8",
    }
    te_prec_order = (
        {"nvfp4_awq": 0, "nvfp4": 1, "w4a8": 2, "int8": 3}
        if gpu_cc >= 120
        else (
            {"w4a8": 0, "nvfp4_awq": 1, "nvfp4": 2, "int8": 3}
            if ampere_nvfp4_ok
            else {"w4a8": 0, "int8": 1, "nvfp4_awq": 9, "nvfp4": 9}
        )
    )
    for root, is_fb in search_roots:
        te_dir = root / "text_encoders"
        for p in _root_cat_files(root, "text_encoders"):
            te_key = p.name.lower()
            if te_key in seen_te or p.stat().st_size < 100 * 1024 * 1024:
                continue
            th = inspect_text_encoder_header(p, gpu_cc=gpu_cc, allow_ampere_nvfp4=ampere_nvfp4_ok)
            if th["valid"]:
                seen_te.add(te_key)
                rel_te = p.name if p.parent == te_dir else str(p.relative_to(te_dir)).replace("\\", "/")
                is_official = te_key in te_labels and te_key != "qwen3vl_32b_minimax_h3_nvfp4.safetensors"
                result["available_text_encoders"].append({
                    "filename": rel_te,
                    "abs_path": str(p),
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "precision": th["precision"],
                    "is_official": is_official,
                    "label": te_labels.get(te_key, rel_te),
                    "from_fallback": is_fb,
                })
            elif th["is_h3"] and th["reason"]:
                result["incompatible_dit"].append({
                    "filename": f"text_encoders/{p.name}",
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "role": "text_encoder",
                    "precision": th.get("precision", "other"),
                    "compatible": False,
                    "reason": th["reason"],
                })
    result["available_text_encoders"].sort(
        key=lambda x: (te_prec_order.get(x["precision"], 8), 0 if x["is_official"] else 1, x["filename"].lower())
    )

    # 5. Scan 2D Image VAEs & optional Audio/Video VAE abs paths
    seen_vaes: set[str] = set()
    for root, is_fb in search_roots:
        vae_dir = root / "vae"
        for fname, label in (
            ("ostris_h3_image_vae_fp16.safetensors", "Ostris 2D Image VAE (推荐去网格)"),
            ("minimax_h3_image_vae_fp16.safetensors", "官方 MiniMax H3 Image 2D VAE"),
        ):
            if fname in seen_vaes:
                continue
            direct_p = vae_dir / fname
            cands = [direct_p] if direct_p.is_file() else [x for x in _root_cat_files(root, "vae") if x.name.lower() == fname.lower()]
            for p in cands:
                if _read_safetensors_header(p)[0] is not None:
                    seen_vaes.add(fname)
                    rel_vae = p.name if p.parent == vae_dir else str(p.relative_to(vae_dir)).replace("\\", "/")
                    result["available_image_vaes"].append({
                        "filename": rel_vae,
                        "abs_path": str(p),
                        "label": label,
                        "size_gb": round(p.stat().st_size / (1024**3), 2),
                        "from_fallback": is_fb,
                    })
                    break

    # 5b. Scan RelayVSR & SeedVR2 upscaler checkpoints (diffusion_models/ and upscale_models/) and upscaler VAEs (vae/)
    seen_upscalers: set[str] = set()
    for root, is_fb in search_roots:
        for folder in ("diffusion_models", "upscale_models"):
            cat_dir = root / folder
            for p in _root_cat_files(root, folder):
                ukey = p.name.lower()
                if ukey in seen_upscalers or p.stat().st_size < 10 * 1024 * 1024:
                    continue
                uh = inspect_upscaler_header(p)
                if not uh.get("is_upscaler"):
                    continue
                rel_up = p.name if p.parent == cat_dir else str(p.relative_to(cat_dir)).replace("\\", "/")
                rec = {
                    "filename": rel_up,
                    "abs_path": str(p),
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "family": uh["family"],
                    "variant": uh["variant"],
                    "scale_factor": uh["scale_factor"],
                    "precision": uh["precision"],
                    "supports_bf16_optout": uh["supports_bf16_optout"],
                    "compatible": uh["valid"],
                    "reason": uh["reason"],
                    "from_fallback": is_fb,
                    "source_root": str(root),
                    "folder": folder,
                }
                if rec["compatible"]:
                    seen_upscalers.add(ukey)
                    result["available_upscalers"].append(rec)
                else:
                    result["incompatible_dit"].append({
                        "filename": f"{folder}/{rel_up}",
                        "size_gb": rec["size_gb"],
                        "role": "upscaler",
                        "precision": uh["precision"],
                        "compatible": False,
                        "reason": uh["reason"],
                    })

    seen_up_vaes: set[str] = set()
    for root, is_fb in search_roots:
        vae_dir = root / "vae"
        for p in _root_cat_files(root, "vae"):
            vkey = p.name.lower()
            if vkey in seen_up_vaes:
                continue
            uv = inspect_upscaler_vae_header(p)
            if not uv.get("family"):
                continue
            if uv["valid"]:
                seen_up_vaes.add(vkey)
                rel_uv = p.name if p.parent == vae_dir else str(p.relative_to(vae_dir)).replace("\\", "/")
                result["available_upscaler_vaes"].append({
                    "filename": rel_uv,
                    "abs_path": str(p),
                    "family": uv["family"],
                    "upscale_factor": uv["upscale_factor"],
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "from_fallback": is_fb,
                })

    # 5c. Scan latent_upscale_models/ (tela v0.5.20+ 3D-Conv latent upscalers)
    seen_lu: set[str] = set()
    for root, is_fb in search_roots:
        lu_dir = root / "latent_upscale_models"
        for p in _root_cat_files(root, "latent_upscale_models"):
            lkey = p.name.lower()
            if lkey in seen_lu or p.stat().st_size < 1024 * 1024:
                continue
            lh = inspect_latent_upscaler_header(p)
            if not lh.get("is_latent_upscaler"):
                continue
            rel_lu = p.name if p.parent == lu_dir else str(p.relative_to(lu_dir)).replace("\\", "/")
            if lh["valid"]:
                seen_lu.add(lkey)
                is_lms = "lms" in rel_lu.lower()
                result["available_latent_upscalers"].append({
                    "filename": rel_lu,
                    "abs_path": str(p),
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "channels": lh["channels"],
                    "precision": lh["precision"],
                    "variant": "lms_v01" if is_lms else "3d_conv_v1",
                    "label": "H3 LMS v0.1 (锐度增强)" if is_lms else "H3 3D-Conv v1 (自然通用)",
                    "from_fallback": is_fb,
                    "source_root": str(root),
                })
            elif lh["reason"]:
                result["incompatible_dit"].append({
                    "filename": f"latent_upscale_models/{rel_lu}",
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "role": "latent_upscaler",
                    "precision": lh["precision"],
                    "compatible": False,
                    "reason": lh["reason"],
                })

    # 5d. Scan model_patches/ (tela v0.5.20+ Fun ControlNet-Union v1/v2)
    seen_cn: set[str] = set()
    for root, is_fb in search_roots:
        mp_dir = root / "model_patches"
        for p in _root_cat_files(root, "model_patches"):
            ckey = p.name.lower()
            if ckey in seen_cn or p.stat().st_size < 10 * 1024 * 1024:
                continue
            ch = inspect_controlnet_header(p)
            if not ch.get("is_controlnet"):
                continue
            rel_cn = p.name if p.parent == mp_dir else str(p.relative_to(mp_dir)).replace("\\", "/")
            if ch["valid"]:
                seen_cn.add(ckey)
                result["available_controlnets"].append({
                    "filename": rel_cn,
                    "abs_path": str(p),
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "version": ch["version"],
                    "blocks": ch["blocks"],
                    "in_channels": ch["in_channels"],
                    "precision": ch["precision"],
                    "from_fallback": is_fb,
                    "source_root": str(root),
                })
            elif ch["reason"]:
                result["incompatible_dit"].append({
                    "filename": f"model_patches/{rel_cn}",
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "role": "controlnet",
                    "precision": ch["precision"],
                    "compatible": False,
                    "reason": ch["reason"],
                })

    # 5e. Scan dials/ and loras/dials/ (tela v0.5.20+ steering vectors)
    seen_dials: set[str] = set()
    for root, is_fb in search_roots:
        for folder in ("dials", "loras/dials"):
            d_dir = root / Path(folder)
            for p in _root_cat_files(root, folder):
                rel_d = p.name if p.parent == d_dir else str(p.relative_to(d_dir)).replace("\\", "/")
                dkey = rel_d.lower()
                if dkey in seen_dials or p.stat().st_size < 16:
                    continue
                dh = inspect_dial_header(p)
                if not dh.get("is_dial"):
                    continue
                if dh["valid"]:
                    seen_dials.add(dkey)
                    stem = rel_d[:-len(".safetensors")] if rel_d.lower().endswith(".safetensors") else rel_d
                    result["available_dials"].append({
                        "name": stem,
                        "filename": rel_d,
                        "abs_path": str(p),
                        "size_kb": round(p.stat().st_size / 1024.0, 1),
                        "has_shift": dh["has_shift"],
                        "has_bias": dh["has_bias"],
                        "from_fallback": is_fb,
                        "source_root": str(root),
                        "folder": folder,
                    })
                elif dh["reason"]:
                    result["incompatible_dit"].append({
                        "filename": f"{folder}/{rel_d}",
                        "size_gb": round(p.stat().st_size / (1024**3), 4),
                        "role": "dial",
                        "precision": "bf16",
                        "compatible": False,
                        "reason": dh["reason"],
                    })

    # 6. Scan refmods/ (tela v0.5.1+ reusable latent RefMod modules)
    seen_refmods: set[str] = set()
    for root, is_fb in search_roots:
        rm_dir = root / "refmods"
        for p in _root_cat_files(root, "refmods"):
            rel_rm = p.name if p.parent == rm_dir else str(p.relative_to(rm_dir)).replace("\\", "/")
            rel_stem = rel_rm[:-len(".safetensors")] if rel_rm.lower().endswith(".safetensors") else p.stem
            rm_key = rel_stem.lower()
            if rm_key in seen_refmods:
                continue
            hdr, _ = _read_safetensors_header(p)
            if hdr is None:
                continue
            seen_refmods.add(rm_key)
            meta = hdr.get("__metadata__") if isinstance(hdr.get("__metadata__"), dict) else {}
            # tela writes structured refmod info as a JSON string under refmod_meta /
            # audio_refmod_meta (h3/refmod.cpp) — parse it with legacy top-key fallback.
            rm_meta: dict[str, Any] = {}
            for meta_key in ("refmod_meta", "audio_refmod_meta"):
                raw_rm = meta.get(meta_key)
                if isinstance(raw_rm, str) and raw_rm.strip():
                    try:
                        parsed_rm = json.loads(raw_rm)
                    except (ValueError, TypeError):
                        parsed_rm = None
                    if isinstance(parsed_rm, dict):
                        rm_meta.update(parsed_rm)
                        break
                elif isinstance(raw_rm, dict):
                    rm_meta.update(raw_rm)
                    break

            def _rm_field(*names: str) -> str:
                for src in (rm_meta, meta):
                    for n in names:
                        val = src.get(n)
                        if val is not None and str(val).strip():
                            return str(val).strip()
                return ""

            keys = [k.lower() for k in hdr.keys() if k != "__metadata__"]
            has_audio = any("audio" in k for k in keys) or str(meta.get("has_audio", "")).lower() in ("1", "true")
            has_visual = any(("image" in k or "video" in k or "visual" in k or "latent" in k) for k in keys) or not has_audio
            result["available_refmods"].append({
                "name": rel_stem,
                "filename": rel_rm,
                "abs_path": str(p),
                "size_mb": round(p.stat().st_size / (1024**2), 2),
                "concept": _rm_field("concept"),
                "retention": _rm_field("retention"),
                "label": _rm_field("name", "label") or p.stem,
                "description": _rm_field("description", "desc"),
                "has_audio": has_audio,
                "has_visual": has_visual,
                "from_fallback": is_fb,
                "source_root": str(root),
            })

    cat_map = {c["id"]: c["installed"] for c in result["catalog"]}
    qwen_ok = len(result["available_text_encoders"]) > 0
    # tela v0.4.6+/v0.5.1 bundles full FP16/F32 encoder inside video_vae_int8_convrot (saves 4.8 GB)
    vid_vae_ok = cat_map.get("video_vae_int8", False)
    audio_vae_ok = cat_map.get("audio_vae_fp32", False)
    core_ready = qwen_ok and vid_vae_ok and audio_vae_ok

    has_any_dit = len(result["available_dit"]) > 0
    has_ref2va_dit = any(d["role"] in ("ref2va", "general", "remake_swap", "remake_edit") for d in result["available_dit"])
    has_h3_image = any(d["role"] == "image" for d in result["available_dit"])
    has_viggle_swap = any(d["role"] == "remake_swap" for d in result["available_dit"])
    has_viggle_edit = any(d["role"] == "remake_edit" for d in result["available_dit"])

    has_relayvsr_x2_ckpt = any(u["family"] == "relayvsr" and int(u.get("scale_factor") or 2) == 2 for u in result["available_upscalers"])
    has_relayvsr_x2_vae = any(v["family"] == "relayvsr" and int(v.get("upscale_factor") or 2) == 2 for v in result["available_upscaler_vaes"])
    has_relayvsr_x4_ckpt = any(u["family"] == "relayvsr" and int(u.get("scale_factor") or 2) == 4 for u in result["available_upscalers"])
    has_relayvsr_x4_vae = any(v["family"] == "relayvsr" and int(v.get("upscale_factor") or 2) == 4 for v in result["available_upscaler_vaes"])
    has_seedvr2_3b_ckpt = any(u["family"] == "seedvr2" and u["variant"] == "3b" for u in result["available_upscalers"])
    has_seedvr2_7b_ckpt = any(u["family"] == "seedvr2" and u["variant"] == "7b" for u in result["available_upscalers"])
    has_seedvr2_vae = any(v["family"] == "seedvr2" for v in result["available_upscaler_vaes"])
    ready_relayvsr_x2 = has_relayvsr_x2_ckpt and has_relayvsr_x2_vae
    ready_relayvsr_x4 = has_relayvsr_x4_ckpt and has_relayvsr_x4_vae
    ready_relayvsr = ready_relayvsr_x2 or ready_relayvsr_x4
    ready_seedvr2_3b = has_seedvr2_3b_ckpt and has_seedvr2_vae
    ready_seedvr2_7b = has_seedvr2_7b_ckpt and has_seedvr2_vae

    result["core_ready"] = core_ready
    result["has_h3_image_dit"] = has_h3_image
    result["has_viggle_remake_swap"] = has_viggle_swap
    result["has_viggle_remake_edit"] = has_viggle_edit
    result["ready_for_relayvsr_x2"] = ready_relayvsr_x2
    result["ready_for_relayvsr_x4"] = ready_relayvsr_x4
    result["ready_for_relayvsr"] = ready_relayvsr
    result["ready_for_seedvr2_3b"] = ready_seedvr2_3b
    result["ready_for_seedvr2_7b"] = ready_seedvr2_7b
    result["ready_for_upscale"] = ready_relayvsr or ready_seedvr2_3b or ready_seedvr2_7b
    result["ready_for_latent_upscaler"] = len(result["available_latent_upscalers"]) > 0
    result["ready_for_controlnet"] = len(result["available_controlnets"]) > 0
    # tela Codecs constructor always validates video_vae + audio_vae even for stills!
    result["ready_for_image"] = core_ready and has_any_dit
    result["ready_for_video"] = core_ready and has_any_dit
    result["ready_for_swap"] = core_ready and has_ref2va_dit
    return result
