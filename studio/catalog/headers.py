# -*- coding: utf-8 -*-
"""Safetensors header inspection and Tela compatibility validators."""

from __future__ import annotations

import json
from pathlib import Path
import re
import struct
from typing import Any

from studio.catalog.definitions import (
    H3_FILENAME_HINTS,
    LEGAL_TELA_LORA_SUFFIXES,
    NON_H3_MODEL_KEYWORDS,
)


def is_h3_related_filename(name_low: str) -> bool:
    if any(kw in name_low for kw in NON_H3_MODEL_KEYWORDS):
        return False
    return any(h in name_low for h in H3_FILENAME_HINTS)


_KOHYA_H3_KEY_RE = re.compile(
    r"^lora_unet_(?:diffusion_model_)?(?:blocks_\d+_(?:attn_qkv_proj|attn_out_proj|mlp_fc[12])|audio_patch_proj)\."
)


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
    if any(_KOHYA_H3_KEY_RE.match(k) for k in list(keys)[:200]):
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

    # Detect TaoMate-RefVSR Ref2VA adapter (taomate_refvsr_adapter.safetensors / adapter.safetensors)
    is_taomate = "taomate" in rel_low or "refvsr" in rel_low or name_low == "adapter.safetensors"
    if is_taomate and not any(kw in name_low for kw in NON_H3_MODEL_KEYWORDS):
        sample_keys = keys[:80]
        if not any(
            ("double_blocks." in k or "single_blocks." in k or "down_blocks." in k or "up_blocks." in k or "input_blocks." in k or "lora_te" in k)
            for k in sample_keys
        ):
            res["is_h3_family"] = True
            res["role"] = "ref2va"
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
    elif "ref2v" in name_low or "reframe" in name_low:
        res["role"] = "ref2va"
    else:
        res["role"] = "any"
    res["valid_tela_lora"] = True
    return res


def inspect_safetensors_header(
    file_path: Path,
    gpu_cc: int = 0,
    *,
    allow_unpruned_adaln: bool = False,
    tela_version: str = "",
) -> dict[str, Any]:
    """Reads safetensors JSON header (<2ms) to check completeness, format, and Tela compatibility."""
    info: dict[str, Any] = {
        "valid": False,
        "is_tela_compatible": False,
        "is_h3_family": False,
        "has_adaln_table": False,
        "is_unpruned_adaln": False,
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
    can_synthesize_adaln = "time_embedder.proj_in.weight" in keys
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

    if has_time_embedder and not has_adaln_table and precision not in ("int4", "nvfp4"):
        info["is_unpruned_adaln"] = True
        # tela 0.5.20 can synthesize adaln for checkpoints carrying proj_in; 0.5.21+
        # additionally supports truly unpruned checkpoints and host refiner mode.
        parsed_ver = _parse_ver_tuple(tela_version)
        synth_ok = can_synthesize_adaln and parsed_ver is not None and parsed_ver >= (0, 5, 20)
        if not allow_unpruned_adaln and not synth_ok:
            info["reason"] = "未剪枝原版（缺 adaln_t_table），需升级 tela v0.5.21+ 或使用带 pruned / int4 / nvfp4 的权重"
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
    """Inspects a latent_upscale_models/*.safetensors file for 3D-Conv H3 or TaoMate-RefVSR Latent Upscaler compatibility."""
    res: dict[str, Any] = {
        "valid": False,
        "is_latent_upscaler": False,
        "channels": 0,
        "precision": "other",
        "reason": "",
    }
    name_low = file_path.name.lower()
    rel_low = f"{file_path.parent.name.lower()}/{name_low}"
    is_refvsr = (
        "taomate" in rel_low
        or "refvsr" in rel_low
        or name_low == "upsampler.safetensors"
    )
    header, err = _read_safetensors_header(file_path)
    if header is None:
        if "upscal" in name_low or is_refvsr or "upsampler" in name_low:
            res["is_latent_upscaler"] = True
            res["reason"] = err
        return res

    if is_refvsr:
        keys = [k for k in header.keys() if k != "__metadata__"]
        if not keys:
            res["is_latent_upscaler"] = True
            res["reason"] = "TaoMate-RefVSR 潜空间放大器权重为空"
            return res
        res["is_latent_upscaler"] = True
        first_meta = header.get(keys[0]) if isinstance(header.get(keys[0]), dict) else {}
        dt_raw = str((first_meta or {}).get("dtype") or "").upper()
        for cand_k in keys[:20]:
            meta = header.get(cand_k)
            if isinstance(meta, dict) and meta.get("dtype"):
                dt_cand = str(meta.get("dtype") or "").upper()
                if dt_cand in ("BF16", "F16", "F32"):
                    dt_raw = dt_cand
                    break
        res["precision"] = (
            "bf16" if dt_raw == "BF16" else ("fp16" if dt_raw == "F16" else ("fp32" if dt_raw == "F32" else "other"))
        )
        ci = header.get("conv_in.weight") or {}
        cshape = ci.get("shape") or []
        if isinstance(cshape, list) and cshape and isinstance(cshape[0], int):
            res["channels"] = int(cshape[0])
        res["valid"] = True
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
    if any(k.endswith(".weight_s_rel") for k in keys):
        res["precision"] = "w4_grouped"
        res["reason"] = "ComfyUI 分组 w4/w6 编码器（weight_s_rel），Tela 暂不支持这种格式"
        return res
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
