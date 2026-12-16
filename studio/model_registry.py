# -*- coding: utf-8 -*-
"""Backward-compatible facade re-exporting catalog definitions, inspectors, and scanners."""

from __future__ import annotations

from studio.catalog import (
    H3_FILENAME_HINTS,
    LEGAL_TELA_LORA_SUFFIXES,
    MODEL_CATALOG,
    NON_H3_MODEL_KEYWORDS,
    build_bundle_model_ids,
    flatten_subfolders_with_hardlinks,
    inspect_controlnet_header,
    inspect_dial_header,
    inspect_h3_lora_header,
    inspect_latent_upscaler_header,
    inspect_safetensors_header,
    inspect_text_encoder_header,
    inspect_upscaler_header,
    inspect_upscaler_vae_header,
    is_h3_related_filename,
    is_non_h3_safetensors,
    resolve_model_cli_spec,
    scan_models_directory,
)
from studio.catalog.headers import (
    _parse_ver_tuple,
    _read_safetensors_header,
    _tela_supports_ampere_nvfp4,
)
from studio.catalog.scanner import (
    _collect_search_roots,
    _iter_category_safetensors,
)

__all__ = [
    "H3_FILENAME_HINTS",
    "LEGAL_TELA_LORA_SUFFIXES",
    "MODEL_CATALOG",
    "NON_H3_MODEL_KEYWORDS",
    "_collect_search_roots",
    "_iter_category_safetensors",
    "_parse_ver_tuple",
    "_read_safetensors_header",
    "_tela_supports_ampere_nvfp4",
    "build_bundle_model_ids",
    "flatten_subfolders_with_hardlinks",
    "inspect_controlnet_header",
    "inspect_dial_header",
    "inspect_h3_lora_header",
    "inspect_latent_upscaler_header",
    "inspect_safetensors_header",
    "inspect_text_encoder_header",
    "inspect_upscaler_header",
    "inspect_upscaler_vae_header",
    "is_h3_related_filename",
    "is_non_h3_safetensors",
    "resolve_model_cli_spec",
    "scan_models_directory",
]
