# -*- coding: utf-8 -*-
"""Tests for Standalone Preset Workshop & Universal Preset Protocol v2."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio import app as studio_app
from studio.core.integrity_guard import verify_studio_integrity


class PresetWorkshopTests(unittest.TestCase):
    def test_builtin_czx15_and_v2_fields_present(self):
        client = TestClient(studio_app.app)
        resp = client.get("/api/recipes")
        self.assertEqual(resp.status_code, 200)
        recs = resp.json().get("recipes") or []
        czx = next((r for r in recs if r.get("id") == "builtin_czx15"), None)
        self.assertIsNotNone(czx)
        self.assertEqual(czx["schema_version"], 2)
        self.assertEqual(czx["target_task"], "video")
        self.assertIn("slots", czx)
        p = czx["params"]
        self.assertEqual(p["steps"], 15)
        self.assertEqual(p["sampler"], "euler")
        self.assertEqual(p["cfg"], 1.0)
        self.assertEqual(
            p["knots"],
            "1,0.99,0.975,0.95,0.915,0.87,0.81,0.735,0.645,0.545,0.435,0.325,0.22,0.13,0.055,0",
        )
        self.assertEqual(p["spark_mode"], "on")
        self.assertEqual(p["spark_tau"], 1.3)
        self.assertEqual(p["spark_warmup"], 0.2)
        self.assertEqual(p["spark_min_rows"], 12288)
        self.assertEqual(p["step_cache"], "off")

    def test_v2_recipe_roundtrip_and_v1_backward_compatibility(self):
        client = TestClient(studio_app.app)
        with TemporaryDirectory() as td:
            recipes_file = Path(td) / "studio_recipes.json"
            with patch.object(studio_app, "RECIPES_FILE", recipes_file):
                # 1. Backward-compatible v1 payload (no schema_version / slots)
                r1 = client.post(
                    "/api/recipes",
                    json={"name": "Legacy V1 Recipe", "params": {"sampler": "euler", "steps": 8}},
                )
                self.assertEqual(r1.status_code, 200, r1.text)
                rec1 = r1.json()["recipe"]
                self.assertEqual(rec1["name"], "Legacy V1 Recipe")
                self.assertEqual(rec1["schema_version"], 2)
                self.assertEqual(rec1["target_task"], "video")

                # 2. Full v2 workshop payload
                r2 = client.post(
                    "/api/recipes",
                    json={
                        "name": "Workshop 5090 Cinema",
                        "desc": "CZX 15-step + RelayVSR x2",
                        "author": "panxxpan",
                        "origin": "pro_capture",
                        "required_models": ["relayvsr_x2_dit"],
                        "schema_version": 2,
                        "target_task": "video",
                        "recommended_vram_gb": 24,
                        "scene_tags": ["cinema", "15step"],
                        "slots": {
                            "base": {"target_task": "video", "submode": "fl2va"},
                            "upscale": {"latent": "off", "pixel": "relayvsr"},
                        },
                        "params": {"sampler": "euler", "steps": 15, "upscaler": "relayvsr"},
                    },
                )
                self.assertEqual(r2.status_code, 200, r2.text)
                rec2 = r2.json()["recipe"]
                self.assertEqual(rec2["recommended_vram_gb"], 24)
                self.assertEqual(rec2["author"], "panxxpan")
                self.assertEqual(rec2["origin"], "pro_capture")
                self.assertEqual(rec2["required_models"], ["relayvsr_x2_dit"])
                self.assertEqual(rec2["scene_tags"], ["cinema", "15step"])
                self.assertEqual(rec2["slots"]["upscale"]["pixel"], "relayvsr")
                self.assertEqual(rec2["params"]["upscaler"], "relayvsr")

                # 3. Delete round-trip
                d2 = client.delete(f"/api/recipes/{rec2['id']}")
                self.assertEqual(d2.status_code, 200)
                ids = [x["id"] for x in d2.json()["recipes"]]
                self.assertNotIn(rec2["id"], ids)
                self.assertIn(rec1["id"], ids)

    def test_comfy_parser_extracts_multi_lora_and_upscalers(self):
        import json
        wf = json.dumps({
            "1": {"class_type": "ManualSigmas", "inputs": {"sigmas": "1,0.9,0.7,0.4,0"}},
            "2": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "turbo_a.safetensors", "strength_model": 1.0}},
            "3": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "style_b.safetensors", "strength_model": 0.75}},
            "4": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "detail_c.safetensors", "strength_model": 0.5}},
            "5": {"class_type": "LatentUpscaleModelLoader", "inputs": {"model_name": "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors"}},
            "6": {"class_type": "RelayVSRUpscale", "inputs": {"model": "relayvsr_x2.safetensors"}},
        })
        with TemporaryDirectory() as td:
            parsed = studio_app._parse_comfy_workflow_json(wf, td, 120)
        p = parsed["params"]
        self.assertEqual(p["lora2"], "style_b.safetensors")
        self.assertEqual(p["lora2_strength"], 0.75)
        self.assertEqual(len(p["extra_loras"]), 1)
        self.assertEqual(p["extra_loras"][0]["file"], "detail_c.safetensors")
        self.assertEqual(p["latent_upscaler"], "3d_conv_v1")
        self.assertEqual(p["upscaler"], "relayvsr")
        self.assertIn("turbo_a.safetensors", p["referenced_models"])

    def test_workshop_static_assets_and_integrity_ok(self):
        client = TestClient(studio_app.app)
        for path in ("/static/js/workspaces/preset-workshop.js", "/static/css/preset-workshop.css"):
            resp = client.get(path)
            self.assertEqual(resp.status_code, 200, path)
            self.assertEqual(resp.headers.get("cache-control"), "no-cache")
        st = verify_studio_integrity(trigger="startup")
        self.assertTrue(st.get("ok"), st)
        self.assertEqual(st.get("stage"), "local")

    def test_lora_step_variant_resolution_and_ref2va_role(self):
        from studio.compilers.specs_features import resolve_auto_checkpoint_and_lora
        fake_scan = {
            "available_dit": [
                {"filename": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "role": "fl2va", "precision": "int8"},
                {"filename": "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "role": "ref2va", "precision": "int8"},
            ],
            "available_loras": [
                {"filename": "pika_h3_flex_fl2va_v1_bf16.safetensors", "role": "fl2va"},
                {"filename": "pika_h3_flex_turbo_8step_hd_fl2va.safetensors", "role": "fl2va"},
                {"filename": "pika_h3_flex_ref2va_v1_bf16.safetensors", "role": "ref2va"},
                {"filename": "pika_h3_flex_turbo_8step_hd_ref2va.safetensors", "role": "ref2va"},
                {"filename": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", "role": "fl2va"},
                {"filename": "minimax_h3_fl2v_turbo_4step_v0.1.safetensors", "role": "fl2va"},
                {"filename": "minimax_h3_ref2v_turbo_8step_v1.0.safetensors", "role": "ref2va"},
            ],
        }
        with patch("studio.app.scan_models_directory", return_value=fake_scan):
            _, l_p6_fl = resolve_auto_checkpoint_and_lora("", "auto", "auto_pika", "fl2va")
            _, l_p8_fl = resolve_auto_checkpoint_and_lora("", "auto", "auto_pika_8step", "fl2va")
            _, l_p6_ref = resolve_auto_checkpoint_and_lora("", "auto", "auto_pika", "ref2va")
            _, l_p8_ref = resolve_auto_checkpoint_and_lora("", "auto", "auto_pika_8step", "ref2va")
            _, l_lx4_fl = resolve_auto_checkpoint_and_lora("", "auto", "auto_lightx2v_4step", "fl2va")
            _, l_lx8_ref = resolve_auto_checkpoint_and_lora("", "auto", "auto_lightx2v", "ref2va")
        self.assertEqual(l_p6_fl, "pika_h3_flex_fl2va_v1_bf16.safetensors")
        self.assertEqual(l_p8_fl, "pika_h3_flex_turbo_8step_hd_fl2va.safetensors")
        self.assertEqual(l_p6_ref, "pika_h3_flex_ref2va_v1_bf16.safetensors")
        self.assertEqual(l_p8_ref, "pika_h3_flex_turbo_8step_hd_ref2va.safetensors")
        self.assertEqual(l_lx4_fl, "minimax_h3_fl2v_turbo_4step_v0.1.safetensors")
        self.assertEqual(l_lx8_ref, "minimax_h3_ref2v_turbo_8step_v1.0.safetensors")

    def test_config_center_video_categories_and_no_fasth3_or_lockface_plugin(self):
        root = Path(__file__).resolve().parents[1]
        pw_src = (root / "studio" / "static" / "js" / "workspaces" / "preset-workshop.js").read_text(encoding="utf-8")
        bw_src = (root / "studio" / "static" / "js" / "workspaces" / "beginner-wizard.js").read_text(encoding="utf-8")
        pq_src = (root / "studio" / "static" / "js" / "workspaces" / "preflight-queue.js").read_text(encoding="utf-8")
        for cat in ("id: 'original'", "id: 'cinema'", "id: 'mainstream'", "id: 'fast'", "id: 'modes'"):
            self.assertIn(cat, pw_src)
        self.assertNotIn("id: 'extend'", pw_src)
        for card in (
            "id: 'scene_native25'",
            "id: 'scene_czx15'",
            "id: 'scene_pika'",
            "id: 'scene_lightx2v'",
            "id: 'scene_anyflow'",
            "id: 'scene_pih3'",
            "id: 'scene_lowvram'",
            "id: 'scene_multiref'",
            "id: 'scene_extend'",
        ):
            self.assertIn(card, pw_src)
        self.assertNotIn("fasth3", pw_src.lower())
        self.assertNotIn("lockface_mounted", pw_src)
        self.assertNotIn("pwToggleBonus('lockface')", pw_src)
        self.assertNotIn("non_lockface_submode", pw_src)
        self.assertIn("pwToggleAllowVariants", pw_src)
        self.assertIn("bwPickBegVariant", bw_src)
        self.assertIn("_bwRenderMpGroup", bw_src)
        self.assertIn("_bwRenderSizePreview", bw_src)
        self.assertIn("pwBegSetField('${t}','mp'", bw_src)
        self.assertIn("pwBegSetField('image','mp'", bw_src)
        self.assertIn("if (p.mp && !out.mp) out.mp = String(p.mp);", pq_src)
        self.assertIn("if (p.megapixels && !out.megapixels) out.megapixels = String(p.megapixels);", pq_src)
        self.assertNotIn("暂不用锁脸", bw_src)
        self.assertNotIn("lockfaceActive", bw_src)
        self.assertNotIn("lockfaceMounted", pq_src)
        self.assertNotIn("bp.lockface", pq_src)

    def test_beginner_persistence_fl2va_continuation_and_meta_reuse(self):
        root = Path(__file__).resolve().parents[1]
        bw_src = (root / "studio" / "static" / "js" / "workspaces" / "beginner-wizard.js").read_text(encoding="utf-8")
        pq_src = (root / "studio" / "static" / "js" / "workspaces" / "preflight-queue.js").read_text(encoding="utf-8")
        sg_src = (root / "studio" / "static" / "js" / "components" / "stage-gallery.js").read_text(encoding="utf-8")
        ss_src = (root / "studio" / "static" / "js" / "core" / "store-schema.js").read_text(encoding="utf-8")
        self.assertIn("tela_beginner_last_v1", bw_src)
        self.assertIn("tela_beginner_last_v1", ss_src)
        self.assertIn("_bwRestoreSavedTask", bw_src)
        self.assertIn("_bwSaveLast", bw_src)
        self.assertIn("bwOnLastFrameMounted", bw_src)
        self.assertIn("bwClearAttachedFrame", bw_src)
        self.assertIn("bwHandoffLbImage", bw_src)
        self.assertIn("bVidPromptContext", bw_src)
        self.assertIn("applyMetaParamsToWorkspace(kind, rawParams)", bw_src)
        self.assertNotIn("applyMetaParamsToWorkspace(it.kind, it.meta)", bw_src)
        self.assertIn("_pqInferVideoOverlayRole", pq_src)
        self.assertIn("setVidSubmode('fl2va')", sg_src)
        self.assertIn("bwOnLastFrameMounted", sg_src)

    def test_config_center_dual_zones_no_eiga_and_attention_controls(self):
        root = Path(__file__).resolve().parents[1]
        pw_src = (root / "studio" / "static" / "js" / "workspaces" / "preset-workshop.js").read_text(encoding="utf-8")
        pq_src = (root / "studio" / "static" / "js" / "workspaces" / "preflight-queue.js").read_text(encoding="utf-8")
        self.assertNotIn("pwHandoffToEiga", pw_src)
        self.assertNotIn("pw-btn-eiga", pw_src)
        for marker in (
            "pw-dual-layout",
            "pw-zone-mine",
            "pw-zone-official",
            "pw-accel-bar",
            "attn_quant",
            "vae_dec_quant",
            "spark_mode",
            "spark_reblock_reuse",
            "ref_cache",
        ):
            self.assertIn(marker, pw_src)
        for overlay_key in ("p.attn_quant", "p.vae_dec_quant", "p.spark_reblock_reuse", "p.ref_cache"):
            self.assertIn(overlay_key, pq_src)

    def test_auto_lora_never_crosses_ref2va_fl2va_roles_and_frontend_syncs(self):
        from studio.compilers.specs_features import resolve_auto_checkpoint_and_lora
        # Only FL2VA LoRAs installed while REF2VA checkpoint is needed -> must return 'none', NEVER cross-role FL2VA LoRA
        fl_only_scan = {
            "available_dit": [
                {"filename": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "role": "fl2va", "precision": "int8"},
                {"filename": "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "role": "ref2va", "precision": "int8"},
            ],
            "available_loras": [
                {"filename": "pika_h3_flex_fl2va_v1_bf16.safetensors", "role": "fl2va"},
                {"filename": "pika_h3_flex_turbo_8step_hd_fl2va.safetensors", "role": "fl2va"},
                {"filename": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", "role": "fl2va"},
                {"filename": "minimax_h3_fl2v_turbo_4step_v0.1.safetensors", "role": "fl2va"},
                {"filename": "anyflow2_h3_t2va_33b_4step_bf16.safetensors", "role": "fl2va"},
            ],
        }
        with patch("studio.app.scan_models_directory", return_value=fl_only_scan):
            for tok in ("auto_pika", "auto_pika_8step", "auto_lightx2v", "auto_lightx2v_4step", "auto_anyflow2"):
                ckpt, lora = resolve_auto_checkpoint_and_lora("", "auto", tok, "ref2va")
                self.assertIn("ref2va", ckpt.lower())
                self.assertEqual(lora, "none", f"{tok} must not cross-assign FL2VA LoRA to REF2VA")

        root = Path(__file__).resolve().parents[1]
        pq_src = (root / "studio" / "static" / "js" / "workspaces" / "preflight-queue.js").read_text(encoding="utf-8")
        mp_src = (root / "studio" / "static" / "js" / "components" / "media-prompt.js").read_text(encoding="utf-8")
        sp_src = (root / "studio" / "static" / "js" / "components" / "shared-panels.js").read_text(encoding="utf-8")
        sg_src = (root / "studio" / "static" / "js" / "components" / "stage-gallery.js").read_text(encoding="utf-8")
        self.assertIn("l.role === 'any' || l.role === 'general'", pq_src)
        self.assertIn("_findSameFamilyLoraForRole(rawLora, preferRole)", pq_src)
        self.assertIn("if (sub === 'multiref' || sub === 'inpaint') return 'ref2va';", sp_src)
        self.assertIn("invokeAction('_findSameFamilyLoraForRole', wantVidLora, vidRole)", sp_src)
        self.assertIn("invokeAction('renderBeginnerPresetDocks');\n    invokeAction('schedulePreview', true);", mp_src)
        self.assertNotIn("bwOnVideoMediaHandoff', 'standard'", sg_src)


if __name__ == "__main__":
    unittest.main()
