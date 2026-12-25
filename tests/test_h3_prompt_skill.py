"""Unit tests for the bundled official MiniMax-H3 prompt-writing skill (Issue #25).

All LLM HTTP calls are mocked via unittest.mock.patch; zero external API requests are made.
"""

from __future__ import annotations

from pathlib import Path
import json
import shutil
import tempfile
import types
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from studio import app as studio_app
from studio import h3_prompt_skill as h3_skill


# Minimal valid 1x1 PNG bytes for upload-path tests
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _FakeResp:
    def __init__(self, content: str, status_code: int = 200):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.text = content
        self._content = content

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def _mock_cfg() -> dict:
    return {
        "llm_api_base": "https://api.example.test/v1",
        "llm_api_key": "sk-test-mock-key",
        "llm_model": "mock-vision-model",
    }


def _valid_base_prompt(align_line: str = "") -> str:
    prefix = f"{align_line}\n\n" if align_line else ""
    return (
        f"{prefix}"
        "integrated_multimodal_description:\n"
        "[Shot 1] Live-action, cinematic, a medium shot frames a traveler stepping onto a rain-slick platform. "
        "The camera pushes in with small amplitude at slow speed.\n\n"
        "overall_soundscape:\n"
        "Steady rain taps on metal roofing while distant train brakes hiss softly.\n\n"
        "non_diegetic_music:\n"
        "N/A"
    )


def _valid_ref_prompt() -> str:
    return (
        "subject_definitions:\n"
        "<Subject 1> is the woman in <Picture 1>, with short dark hair and a red wool coat.\n"
        "<Video 1> is the source video for the target video edit.\n\n"
        "summary:\n"
        "[video editing + reference generation] The target video is an edited version of <Video 1>. "
        "It replaces the main person with <Subject 1>.\n\n"
        "retention_analysis:\n"
        "<Subject 1> (appears in [Shot 1]): fully_preserved - face, hair, and red coat are retained.\n"
        "<Video 1> (scene and motion): fully_preserved - background, lighting, and camera motion remain intact.\n\n"
        "detailed_description:\n"
        "The target video uses a crisp live-action cinematic look matching <Video 1>.\n"
        "[Shot 1] A medium shot follows <Subject 1> walking smoothly along the street from <Video 1>.\n\n"
        "overall_soundscape:\n"
        "Soft footsteps and light street ambience continue across the scene.\n\n"
        "non_diegetic_music:\n"
        "N/A"
    )


class H3PromptSkillTests(unittest.TestCase):
    def test_route_resolution_and_exclusions(self):
        # Base modes
        r_t2va = h3_skill.resolve_h3_skill_route(mode="video_base", image_count=0)
        self.assertIsNotNone(r_t2va)
        self.assertEqual(r_t2va.h3_input_mode, "T2VA")
        self.assertEqual(r_t2va.h3_guide, h3_skill.BASE_GUIDE)
        self.assertFalse(r_t2va.requires_alignment_line)

        r_i2va = h3_skill.resolve_h3_skill_route(mode="video_standard", image_count=1)
        self.assertEqual(r_i2va.h3_input_mode, "I2VA")
        self.assertEqual(r_i2va.h3_guide, h3_skill.BASE_GUIDE)
        self.assertTrue(r_i2va.requires_alignment_line)

        # FL2VA dynamic routing: 2 images -> FL2VA, 1 first -> I2VA, 1 last -> L2VA, 0 -> T2VA
        self.assertEqual(
            h3_skill.resolve_h3_skill_route(mode="video_fl2va", image_count=2).h3_input_mode,
            "FL2VA",
        )
        self.assertEqual(
            h3_skill.resolve_h3_skill_route(mode="video_fl2va", image_count=1, frame_role="first").h3_input_mode,
            "I2VA",
        )
        self.assertEqual(
            h3_skill.resolve_h3_skill_route(mode="video_fl2va", image_count=1, frame_role="last").h3_input_mode,
            "L2VA",
        )
        self.assertEqual(
            h3_skill.resolve_h3_skill_route(mode="video_fl2va", image_count=0).h3_input_mode,
            "T2VA",
        )

        # Ref2VA modes
        r_multi = h3_skill.resolve_h3_skill_route(mode="video_multiref", image_count=2)
        self.assertEqual(r_multi.h3_input_mode, "Ref2VA")
        self.assertEqual(r_multi.h3_guide, h3_skill.REF_GUIDE)

        r_swap6 = h3_skill.resolve_h3_skill_route(mode="swap", prompt_style="h3_6section")
        self.assertEqual(r_swap6.h3_input_mode, "Ref2VA")
        self.assertEqual(r_swap6.h3_guide, h3_skill.REF_GUIDE)

        # Exclusions
        self.assertIsNone(h3_skill.resolve_h3_skill_route(mode="image", image_count=1))
        self.assertIsNone(h3_skill.resolve_h3_skill_route(mode="viggle_edit"))
        self.assertIsNone(h3_skill.resolve_h3_skill_route(mode="swap", prompt_style="concise"))

    def test_polish_t2va_injects_base_guide_only_and_max_tokens_3000(self):
        captured: list[dict] = []

        def fake_post(url, headers, payload, timeout=60):
            captured.append(payload)
            return _FakeResp(_valid_base_prompt())

        with (
            patch.object(studio_app, "load_config", return_value=_mock_cfg()),
            patch.object(studio_app, "_post_chat_completion", side_effect=fake_post),
        ):
            res = studio_app.api_polish_prompt(
                studio_app.PolishPromptReq(
                    mode="video_base",
                    raw_text="雨夜车站，一位旅人走上月台",
                    seconds=5.0,
                )
            )

        self.assertEqual(len(captured), 1)
        sys_msg = captured[0]["messages"][0]["content"]
        self.assertIn("h3-prompt-writing", sys_msg)
        self.assertIn("Video Prompt Writing Guide (T2VA / I2VA / FL2VA / L2VA)", sys_msg)
        self.assertNotIn("Full-Reference Mode Rewrite Output Format Guide", sys_msg)
        self.assertEqual(captured[0]["max_tokens"], 3000)

        self.assertEqual(res["skill_id"], "h3-prompt-writing")
        self.assertEqual(res["h3_input_mode"], "T2VA")
        self.assertEqual(res["h3_guide"], "references/base-en.txt")
        self.assertTrue(res["h3_validation"]["ok"])
        self.assertFalse(res["h3_validation"]["retried"])

    def test_ai_write_i2va_fl2va_l2va_alignment_and_guides(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            up_dir = out_dir / "uploads"
            up_dir.mkdir(parents=True)
            p1 = up_dir / "first.png"
            p2 = up_dir / "last.png"
            p1.write_bytes(_TINY_PNG)
            p2.write_bytes(_TINY_PNG)

            eff_sec = studio_app.seconds_to_h3_frames(6.0) / 24.0
            cases = [
                (
                    "video_standard",
                    [str(p1)],
                    "",
                    "I2VA",
                    "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.",
                ),
                (
                    "video_fl2va",
                    [str(p1), str(p2)],
                    "",
                    "FL2VA",
                    f"How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; Picture 2 (from Shot 1) aligns with the {eff_sec:.2f}-second mark of the target video.",
                ),
                (
                    "video_fl2va",
                    [str(p1)],
                    "last",
                    "L2VA",
                    f"How the reference pictures align with the target video — <Picture 1> (from [Shot 1]) aligns with the {eff_sec:.2f}-second mark of the target video.",
                ),
            ]

            for mode_name, imgs, role, expected_mode, align_line in cases:
                captured: list[dict] = []

                def fake_post(url, headers, payload, timeout=90, _al=align_line):
                    captured.append(payload)
                    return _FakeResp(_valid_base_prompt(_al))

                with (
                    patch.object(studio_app, "OUTPUT_DIR", out_dir),
                    patch.object(studio_app, "load_config", return_value=_mock_cfg()),
                    patch.object(studio_app, "_post_chat_completion", side_effect=fake_post),
                ):
                    res = studio_app.api_ai_write_prompt(
                        studio_app.AiWritePromptReq(
                            mode=mode_name,
                            images=imgs,
                            frame_role=role,
                            user_text="缓慢推进镜头",
                            seconds=6.0,
                        )
                    )

                self.assertEqual(len(captured), 1, expected_mode)
                sys_msg = captured[0]["messages"][0]["content"]
                self.assertIn("[references/base-en.txt]", sys_msg)
                self.assertIn("# Video Prompt Writing Guide (T2VA / I2VA / FL2VA / L2VA)", sys_msg)
                self.assertNotIn("[references/ref-en.txt]", sys_msg)
                self.assertNotIn("# Full-Reference Mode Rewrite Output Format Guide", sys_msg)
                self.assertEqual(captured[0]["max_tokens"], 3000)
                self.assertEqual(res["h3_input_mode"], expected_mode)
                self.assertEqual(res["h3_guide"], "references/base-en.txt")
                self.assertTrue(res["h3_validation"]["ok"], expected_mode)

    def test_multiref_and_swap_h3_6section_inject_ref_guide_only(self):
        # 1. swap + h3_6section via /api/polish-prompt
        captured: list[dict] = []

        def fake_post(url, headers, payload, timeout=90):
            captured.append(payload)
            return _FakeResp(_valid_ref_prompt())

        with (
            patch.object(studio_app, "load_config", return_value=_mock_cfg()),
            patch.object(studio_app, "_post_chat_completion", side_effect=fake_post),
        ):
            res_swap = studio_app.api_polish_prompt(
                studio_app.PolishPromptReq(
                    mode="swap",
                    prompt_style="h3_6section",
                    raw_text="穿红色大衣的短发女生",
                    target_desc="woman in black coat",
                    seconds=5.0,
                )
            )
            res_multi = studio_app.api_polish_prompt(
                studio_app.PolishPromptReq(
                    mode="video_multiref",
                    raw_text="<Picture 1> 角色在 <Picture 2> 咖啡馆对话",
                    seconds=5.0,
                )
            )

        self.assertEqual(len(captured), 2)
        for payload in captured:
            sys_msg = payload["messages"][0]["content"]
            self.assertIn("[references/ref-en.txt]", sys_msg)
            self.assertIn("# Full-Reference Mode Rewrite Output Format Guide", sys_msg)
            self.assertNotIn("[references/base-en.txt]", sys_msg)
            self.assertNotIn("# Video Prompt Writing Guide (T2VA / I2VA / FL2VA / L2VA)", sys_msg)
            self.assertEqual(payload["max_tokens"], 3000)

        for res in (res_swap, res_multi):
            self.assertEqual(res["skill_id"], "h3-prompt-writing")
            self.assertEqual(res["h3_input_mode"], "Ref2VA")
            self.assertEqual(res["h3_guide"], "references/ref-en.txt")
            self.assertTrue(res["h3_validation"]["ok"])

    def test_non_h3_modes_do_not_load_h3_video_skill(self):
        captured: list[dict] = []

        def fake_post(url, headers, payload, timeout=60):
            captured.append(payload)
            return _FakeResp("Clean concise non-H3 prompt output.")

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            up_dir = out_dir / "uploads"
            up_dir.mkdir(parents=True)
            p1 = up_dir / "ref.png"
            p1.write_bytes(_TINY_PNG)

            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "load_config", return_value=_mock_cfg()),
                patch.object(studio_app, "_post_chat_completion", side_effect=fake_post),
            ):
                r_img_write = studio_app.api_ai_write_prompt(
                    studio_app.AiWritePromptReq(mode="image", images=[str(p1)], user_text="胶片人像")
                )
                r_img_polish = studio_app.api_polish_prompt(
                    studio_app.PolishPromptReq(mode="image", raw_text="胶片人像")
                )
                r_viggle = studio_app.api_polish_prompt(
                    studio_app.PolishPromptReq(mode="viggle_edit", raw_text="把外套改成黑色皮衣")
                )
                r_swap_concise = studio_app.api_polish_prompt(
                    studio_app.PolishPromptReq(mode="swap", prompt_style="concise", raw_text="短发女生")
                )

        self.assertEqual(len(captured), 4)
        for payload in captured:
            sys_msg = payload["messages"][0]["content"]
            self.assertNotIn("h3-prompt-writing", sys_msg)
            self.assertNotIn("Video Prompt Writing Guide (T2VA / I2VA / FL2VA / L2VA)", sys_msg)
            self.assertNotIn("Full-Reference Mode Rewrite Output Format Guide", sys_msg)

        for res in (r_img_write, r_img_polish, r_viggle, r_swap_concise):
            self.assertNotIn("skill_id", res)
            self.assertNotIn("h3_validation", res)

    def test_validation_triggers_single_retry_and_reports_unfixed_errors(self):
        # Case A: First output wrapped in markdown fence & missing section -> retry fixes it
        responses_fix = [
            _FakeResp("```text\nintegrated_multimodal_description:\n[Shot 1] Test.\n```"),
            _FakeResp(_valid_base_prompt()),
        ]
        calls_fix: list[dict] = []

        def fake_post_fix(url, headers, payload, timeout=90):
            calls_fix.append(payload)
            return responses_fix[len(calls_fix) - 1]

        with (
            patch.object(studio_app, "load_config", return_value=_mock_cfg()),
            patch.object(studio_app, "_post_chat_completion", side_effect=fake_post_fix),
        ):
            res_ok = studio_app.api_polish_prompt(
                studio_app.PolishPromptReq(mode="video_base", raw_text="雨夜独行", seconds=5.0)
            )

        self.assertEqual(len(calls_fix), 2)
        self.assertIn("failed strict format validation", calls_fix[1]["messages"][-1]["content"])
        self.assertTrue(res_ok["h3_validation"]["ok"])
        self.assertTrue(res_ok["h3_validation"]["retried"])
        self.assertTrue(len(res_ok["h3_validation"]["initial_errors"]) >= 1)

        # Case B: Both initial and retry still invalid -> returns output with h3_validation.ok == False (no silent accept)
        calls_bad: list[dict] = []

        def fake_post_bad(url, headers, payload, timeout=90):
            calls_bad.append(payload)
            return _FakeResp("non_diegetic_music:\nN/A\nintegrated_multimodal_description:\n[Shot 1] Out of order.")

        with (
            patch.object(studio_app, "load_config", return_value=_mock_cfg()),
            patch.object(studio_app, "_post_chat_completion", side_effect=fake_post_bad),
        ):
            res_bad = studio_app.api_polish_prompt(
                studio_app.PolishPromptReq(mode="video_base", raw_text="雨夜独行", seconds=5.0)
            )

        self.assertEqual(len(calls_bad), 2)  # strictly 1 retry, never loops
        self.assertFalse(res_bad["h3_validation"]["ok"])
        self.assertTrue(res_bad["h3_validation"]["retried"])
        self.assertTrue(len(res_bad["h3_validation"]["errors"]) >= 1)

    def test_multi_window_beat_count_validation(self):
        route = h3_skill.resolve_h3_skill_route(mode="video_base", image_count=0)
        one_block = _valid_base_prompt()
        two_blocks = f"{one_block}\n||\n{one_block}"

        v_ok = h3_skill.validate_h3_prompt_output(two_blocks, route=route, eff_sec=10.0, req_beats=2)
        self.assertTrue(v_ok["ok"], v_ok["errors"])
        self.assertEqual(v_ok["actual_beats"], 2)

        v_short = h3_skill.validate_h3_prompt_output(one_block, route=route, eff_sec=10.0, req_beats=2)
        self.assertFalse(v_short["ok"])

        v_extra = h3_skill.validate_h3_prompt_output(two_blocks, route=route, eff_sec=5.0, req_beats=1)
        self.assertFalse(v_extra["ok"])

    def test_missing_or_empty_skill_file_raises_explicit_error(self):
        for rel in h3_skill.REQUIRED_SKILL_RELPATHS:
            with tempfile.TemporaryDirectory() as td:
                tmp_skill = Path(td) / "h3-prompt-writing"
                shutil.copytree(h3_skill.H3_SKILL_DIR, tmp_skill)
                (tmp_skill / rel).unlink()

                with (
                    patch.object(h3_skill, "H3_SKILL_DIR", tmp_skill),
                    patch.object(studio_app, "load_config", return_value=_mock_cfg()),
                ):
                    with self.assertRaises(HTTPException) as ctx:
                        studio_app.api_polish_prompt(
                            studio_app.PolishPromptReq(mode="video_base", raw_text="测试缺失文件", seconds=5.0)
                        )
                    self.assertEqual(ctx.exception.status_code, 500)
                    self.assertIn(rel, ctx.exception.detail)

    def test_h3_image_pe_prompt_rules_and_submode_isolation(self):
        captured: list[dict] = []

        def fake_post(url, headers, payload, timeout=90):
            captured.append(payload)
            return _FakeResp(
                'A clean editorial café facade in sunlit alley with "欢迎光临" hand-painted on the wooden signboard.'
            )

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            up_dir = out_dir / "uploads"
            up_dir.mkdir(parents=True)
            p1 = up_dir / "role.png"
            p2 = up_dir / "cafe.png"
            p1.write_bytes(_TINY_PNG)
            p2.write_bytes(_TINY_PNG)

            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "load_config", return_value=_mock_cfg()),
                patch.object(studio_app, "_post_chat_completion", side_effect=fake_post),
            ):
                r_t2i = studio_app.api_polish_prompt(
                    studio_app.PolishPromptReq(
                        mode="image",
                        raw_text='海报主标题"欢迎光临"，极简咖啡馆外墙',
                        aspect="3:4",
                    )
                )
                r_multi = studio_app.api_ai_write_prompt(
                    studio_app.AiWritePromptReq(
                        mode="image",
                        images=[str(p1), str(p2)],
                        aspect="16:9",
                        user_text="双人咖啡馆合影",
                    )
                )
                r_facefix = studio_app.api_polish_prompt(
                    studio_app.PolishPromptReq(
                        mode="image",
                        raw_text="清晰眼神与自然肤质",
                        image_submode="inpaint",
                        facefix=True,
                    )
                )
                r_inpaint = studio_app.api_polish_prompt(
                    studio_app.PolishPromptReq(
                        mode="image",
                        raw_text="替换为亚麻西装外套",
                        image_submode="inpaint",
                        facefix=False,
                        image_count=1,
                    )
                )

        self.assertEqual(len(captured), 4)
        for p in captured:
            sys_msg = p["messages"][0]["content"]
            self.assertIn("MiniMax-H3-Image-PE", sys_msg)
            self.assertIn("integrated_multimodal_description:", sys_msg)
            self.assertNotIn("h3-prompt-writing", sys_msg)
            self.assertNotIn("Video Prompt Writing Guide (T2VA / I2VA / FL2VA / L2VA)", sys_msg)
            self.assertNotIn("Full-Reference Mode Rewrite Output Format Guide", sys_msg)
            self.assertGreaterEqual(p.get("max_tokens", 0), 1500)

        self.assertIn("3:4 canvas", captured[0]["messages"][0]["content"])
        self.assertIn("<Picture 1>, <Picture 2>", captured[1]["messages"][0]["content"])
        self.assertIn("16:9 canvas", captured[1]["messages"][0]["content"])
        self.assertIn("FaceFix inpainting", captured[2]["messages"][0]["content"])
        self.assertIn("skin pores", captured[2]["messages"][0]["content"])
        self.assertIn("Still-image masked inpainting", captured[3]["messages"][0]["content"])
        self.assertIn("<Picture 1>", captured[3]["messages"][0]["content"])

        for res in (r_t2i, r_multi, r_facefix, r_inpaint):
            self.assertNotIn("skill_id", res)
            self.assertNotIn("h3_validation", res)

    def test_multi_image_routing_modifiers_anchors_cache_and_extra_refs(self):
        # 1. video_standard / video_base with 2+ images routes to Ref2VA
        for mode in ("video_standard", "video_base"):
            r = h3_skill.resolve_h3_skill_route(mode=mode, image_count=2)
            self.assertIsNotNone(r)
            self.assertEqual(r.h3_input_mode, "Ref2VA")
            self.assertFalse(r.requires_alignment_line)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            up_dir = out_dir / "uploads"
            up_dir.mkdir(parents=True)
            p1, p2, p3 = up_dir / "p1.png", up_dir / "p2.png", up_dir / "p3.png"
            c_img, f_img, l_img = up_dir / "canvas.png", up_dir / "first.png", up_dir / "last.png"
            v_file = up_dir / "guide.mp4"
            for fp in (p1, p2, p3, c_img, f_img, l_img, v_file):
                fp.write_bytes(_TINY_PNG)

            captured_invoke: list[dict] = []

            def fake_invoke(cfg, **kwargs):
                captured_invoke.append(kwargs)
                return _valid_ref_prompt(), "Local Agent (gemini-4-hydrogen)"

            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "load_config", return_value=_mock_cfg()),
                patch.object(studio_app, "_invoke_llm_chat", side_effect=fake_invoke),
            ):
                # 2. run_ai_write_prompt: strips :match/:max/:prompt, attaches all 3 images + optional anchors, returns used_model
                res_mr = studio_app.api_ai_write_prompt(
                    studio_app.AiWritePromptReq(
                        mode="video_multiref",
                        images=[f"{p1}:match", f"{p2}:max:prompt", str(p3)],
                        first_frame_image=f"{f_img}:match",
                        last_frame_image=str(l_img),
                        user_text="Three subjects walking together",
                        seconds=5.0,
                    )
                )
                self.assertEqual(res_mr["h3_input_mode"], "Ref2VA")
                self.assertEqual(res_mr["model"], "Local Agent (gemini-4-hydrogen)")
                mr_sys = captured_invoke[-1]["messages"][0]["content"]
                self.assertIn("ALL 3 attached reference images (<Picture 1>, <Picture 2>, <Picture 3>)", mr_sys)
                mr_user = captured_invoke[-1]["messages"][1]["content"]
                mr_imgs = [part for part in mr_user if part.get("type") == "image_url"]
                self.assertEqual(len(mr_imgs), 5)  # 3 refs + first + last
                mr_texts = "\n".join(part["text"] for part in mr_user if part.get("type") == "text")
                self.assertIn("Total attached <Picture> reference images: 3", mr_texts)
                self.assertIn("--first-frame", mr_texts)
                self.assertIn("--last-frame", mr_texts)

                # 3. run_ai_write_prompt: image inpaint with canvas_image only (no refs, no draft)
                res_inp = studio_app.api_ai_write_prompt(
                    studio_app.AiWritePromptReq(
                        mode="image",
                        images=[],
                        canvas_image=f"{c_img}:prompt",
                        image_submode="inpaint",
                        user_text="",
                    )
                )
                self.assertTrue(res_inp["ok"])
                inp_texts = "\n".join(part["text"] for part in captured_invoke[-1]["messages"][1]["content"] if part.get("type") == "text")
                self.assertIn("Base image to edit (--canvas", inp_texts)

                # 4. run_ai_write_prompt: image mode with 3 refs enforces inspecting ALL 3
                studio_app.api_ai_write_prompt(
                    studio_app.AiWritePromptReq(
                        mode="image",
                        images=[str(p1), str(p2), str(p3)],
                        user_text="Three subjects group shot",
                    )
                )
                img_sys = captured_invoke[-1]["messages"][0]["content"]
                self.assertIn("incorporate ALL 3 attached references", img_sys)

                # 5. run_polish_prompt: Ref2VA with image_count=3 enumerates exact <Picture 1..3>
                studio_app.api_polish_prompt(
                    studio_app.PolishPromptReq(
                        mode="video_multiref",
                        raw_text="Three subjects talking",
                        image_count=3,
                        seconds=5.0,
                    )
                )
                pol_sys = captured_invoke[-1]["messages"][0]["content"]
                self.assertIn("ALL 3 attached images (<Picture 1>, <Picture 2>, <Picture 3>)", pol_sys)

            # 6. _image_to_data_uri creates missing outputs/cache directory automatically
            cache_dir = out_dir / "cache"
            self.assertFalse(cache_dir.exists())
            big_img = up_dir / "big.bmp"
            big_img.write_bytes(b"BM" + b"\x00" * 1024)

            def fake_ff(cmd, **kwargs):
                Path(cmd[-1]).write_bytes(_TINY_PNG)
                return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "find_tool", return_value="ffmpeg"),
                patch.object(studio_app.subprocess, "run", side_effect=fake_ff),
            ):
                uri = studio_app._image_to_data_uri(big_img)
            self.assertTrue(uri.startswith("data:image/jpeg;base64,"))
            self.assertTrue(cache_dir.is_dir())

            # 7. run_swap_watch_prompt + _compose_six_section with outfit + prop + bg preserves ZERO <Subject 2> and emits extra_refs
            watch_json = json.dumps({
                "char_type": "realistic",
                "is_turnaround": False,
                "target_desc": "",
                "style": "live-action footage",
                "scene": "bright studio",
                "scene_bg": "warm neon alley at night with wet pavement",
                "extra_refs": [
                    {"pic": 2, "desc": "crimson embroidered silk jacket"},
                    {"pic": 3, "desc": "glowing jade sword held in the right hand"},
                ],
                "cast": [{"pic": 1, "desc": "young warrior with dark tied hair"}],
                "shots": [{"framing": "medium shot", "camera": "steady track", "action": "walks forward", "sound": "footsteps"}],
                "soundscape": "rain ambience",
                "music": "N/A",
            })
            watch_captured: list[dict] = []

            def fake_watch_invoke(cfg, **kwargs):
                watch_captured.append(kwargs)
                return watch_json, "Local Agent (gemini-4-hydrogen)"

            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "load_config", return_value=_mock_cfg()),
                patch.object(studio_app, "_image_to_data_uri", return_value="data:image/png;base64,AA=="),
                patch.object(studio_app, "_video_frames_to_data_uri", return_value="data:image/png;base64,AA=="),
                patch.object(studio_app, "_invoke_llm_chat", side_effect=fake_watch_invoke),
            ):
                res_w = studio_app.run_swap_watch_prompt(
                    studio_app.SwapWatchReq(
                        role_image=str(p1),
                        guide_video=str(v_file),
                        extra_images=[str(p2), str(p3), str(c_img)],
                        extra_ref_roles=["outfit", "prop", "bg"],
                        prompt_style="h3_6section",
                    )
                )
            w_sys = watch_captured[0]["messages"][0]["content"]
            self.assertIn('"extra_refs"', w_sys)
            self.assertIn('"scene_bg"', w_sys)
            self.assertIn("ZERO <Subject 2>", w_sys)
            w_prompt = res_w["prompt"]
            self.assertNotIn("<Subject 2>", w_prompt)
            self.assertIn("Replace the background in <Video 1> with <Picture 4>.", w_prompt)
            self.assertIn("crimson embroidered silk jacket", w_prompt)
            self.assertIn("glowing jade sword held in the right hand", w_prompt)
            self.assertIn("<Picture 2> (outfit, clothing, and wearable styling details for <Subject 1>): reference_preserved", w_prompt)
            self.assertIn("<Picture 3> (handheld or interactive prop/object details): reference_preserved", w_prompt)


if __name__ == "__main__":
    unittest.main()
