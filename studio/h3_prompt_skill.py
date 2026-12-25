"""Official MiniMax-H3 video prompt-writing skill loader, router, prompt builder, and validator.

Loads bundled skill files relative to ``Path(__file__).resolve().parent`` so Tela Studio
never depends on external user-home skills or runtime downloads.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any


SKILL_ID = "h3-prompt-writing"
H3_SKILL_DIR = Path(__file__).resolve().parent / "skills" / SKILL_ID

BASE_GUIDE = "references/base-en.txt"
REF_GUIDE = "references/ref-en.txt"
REQUIRED_SKILL_RELPATHS: tuple[str, ...] = (
    "SKILL.md",
    BASE_GUIDE,
    REF_GUIDE,
)

BASE_SECTIONS: tuple[str, ...] = (
    "integrated_multimodal_description",
    "overall_soundscape",
    "non_diegetic_music",
)

REF_SECTIONS: tuple[str, ...] = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)

H3_MAX_TOKENS = 3000
H3_TEMPERATURE = 0.25


class H3SkillError(RuntimeError):
    """Raised when bundled MiniMax-H3 skill files are missing, empty, or unreadable."""


@dataclass(frozen=True)
class H3SkillRoute:
    skill_id: str
    h3_input_mode: str  # T2VA | I2VA | FL2VA | L2VA | Ref2VA
    h3_guide: str  # references/base-en.txt | references/ref-en.txt
    expected_sections: tuple[str, ...]
    requires_alignment_line: bool

    @property
    def is_multiref(self) -> bool:
        return self.h3_input_mode == "Ref2VA"


def resolve_h3_skill_route(
    *,
    mode: str,
    prompt_style: str = "concise",
    image_count: int = 0,
    frame_role: str = "",
    has_ref_image: bool = False,
) -> H3SkillRoute | None:
    """Map a Tela Studio UI mode to its exact MiniMax-H3 skill route, or None if excluded."""
    m = (mode or "").strip().lower()
    style = (prompt_style or "concise").strip().lower()
    role = (frame_role or "").strip().lower()
    imgs = max(0, int(image_count or 0))

    # Explicit exclusions: H3-Image, Viggle edit, and concise swap never load H3 video skill.
    if m in ("image", "viggle_edit"):
        return None
    if m == "swap":
        if style == "h3_6section":
            return H3SkillRoute(
                skill_id=SKILL_ID,
                h3_input_mode="Ref2VA",
                h3_guide=REF_GUIDE,
                expected_sections=REF_SECTIONS,
                requires_alignment_line=False,
            )
        return None

    if m == "video_multiref":
        return H3SkillRoute(
            skill_id=SKILL_ID,
            h3_input_mode="Ref2VA",
            h3_guide=REF_GUIDE,
            expected_sections=REF_SECTIONS,
            requires_alignment_line=False,
        )

    if m == "video_fl2va":
        if imgs >= 2:
            return H3SkillRoute(
                skill_id=SKILL_ID,
                h3_input_mode="FL2VA",
                h3_guide=BASE_GUIDE,
                expected_sections=BASE_SECTIONS,
                requires_alignment_line=True,
            )
        if role == "last":
            return H3SkillRoute(
                skill_id=SKILL_ID,
                h3_input_mode="L2VA",
                h3_guide=BASE_GUIDE,
                expected_sections=BASE_SECTIONS,
                requires_alignment_line=True,
            )
        if imgs == 1 or has_ref_image or role == "first":
            return H3SkillRoute(
                skill_id=SKILL_ID,
                h3_input_mode="I2VA",
                h3_guide=BASE_GUIDE,
                expected_sections=BASE_SECTIONS,
                requires_alignment_line=True,
            )
        return H3SkillRoute(
            skill_id=SKILL_ID,
            h3_input_mode="T2VA",
            h3_guide=BASE_GUIDE,
            expected_sections=BASE_SECTIONS,
            requires_alignment_line=False,
        )

    if m in ("video_standard", "video_base"):
        if imgs >= 2:
            return H3SkillRoute(
                skill_id=SKILL_ID,
                h3_input_mode="Ref2VA",
                h3_guide=REF_GUIDE,
                expected_sections=REF_SECTIONS,
                requires_alignment_line=False,
            )
        if imgs >= 1 or has_ref_image:
            return H3SkillRoute(
                skill_id=SKILL_ID,
                h3_input_mode="I2VA",
                h3_guide=BASE_GUIDE,
                expected_sections=BASE_SECTIONS,
                requires_alignment_line=True,
            )
        return H3SkillRoute(
            skill_id=SKILL_ID,
            h3_input_mode="T2VA",
            h3_guide=BASE_GUIDE,
            expected_sections=BASE_SECTIONS,
            requires_alignment_line=False,
        )

    return None


def load_h3_skill_files(skill_dir: Path | None = None) -> dict[str, str]:
    """Read and validate all required bundled H3 skill files. Never silently falls back."""
    root = Path(skill_dir) if skill_dir is not None else H3_SKILL_DIR
    try:
        resolved_root = root.resolve(strict=True)
    except OSError as exc:
        raise H3SkillError(
            f"MiniMax-H3 skill directory is missing or inaccessible: {root}"
        ) from exc
    if not resolved_root.is_dir():
        raise H3SkillError(f"MiniMax-H3 skill path is not a directory: {resolved_root}")

    loaded: dict[str, str] = {}
    for rel in REQUIRED_SKILL_RELPATHS:
        target = resolved_root / rel
        try:
            resolved_target = target.resolve(strict=True)
        except OSError as exc:
            raise H3SkillError(
                f"MiniMax-H3 skill file is missing: {rel}"
            ) from exc
        try:
            resolved_target.relative_to(resolved_root)
        except ValueError as exc:
            raise H3SkillError(
                f"MiniMax-H3 skill file escapes skill directory: {rel}"
            ) from exc
        if not resolved_target.is_file():
            raise H3SkillError(f"MiniMax-H3 skill entry is not a regular file: {rel}")
        try:
            content = resolved_target.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeDecodeError) as exc:
            raise H3SkillError(
                f"MiniMax-H3 skill file cannot be decoded as UTF-8: {rel} ({exc})"
            ) from exc
        if not content.strip():
            raise H3SkillError(f"MiniMax-H3 skill file is empty: {rel}")
        loaded[rel] = content.strip()
    return loaded


def build_alignment_line_template(route: H3SkillRoute, eff_sec: float) -> str:
    """Return the exact alignment lead-line specification for keyframe modes."""
    dur = f"{float(eff_sec):.2f}"
    if route.h3_input_mode == "I2VA":
        return (
            "For the target video, at 0.00 seconds into the target video, "
            "<Picture 1> (from [Shot 1]) is fully referenced."
        )
    if route.h3_input_mode == "FL2VA":
        return (
            "How the reference pictures align with the target video — "
            "Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; "
            f"Picture 2 (from Shot N) aligns with the {dur}-second mark of the target video."
        )
    if route.h3_input_mode == "L2VA":
        return (
            "How the reference pictures align with the target video — "
            f"<Picture 1> (from [Shot N]) aligns with the {dur}-second mark of the target video."
        )
    return ""


def build_h3_system_prompt(
    *,
    route: H3SkillRoute,
    task_instruction: str,
    runtime_rules: str,
    eff_sec: float,
    req_beats: int,
    skill_dir: Path | None = None,
) -> str:
    """Build the unified MiniMax-H3 system prompt shared by /api/ai-write-prompt and /api/polish-prompt.

    Structure:
      1. Official skill context (SKILL.md + exactly ONE selected guide: base-en.txt OR ref-en.txt)
      2. Current task instruction
      3. Tela Studio runtime rules (duration, 17k+5 effective duration, || window beats, no repetition)
      4. Strict final output constraints
    """
    docs = load_h3_skill_files(skill_dir)
    skill_md = docs["SKILL.md"]
    guide_text = docs[route.h3_guide]

    headers_block = "\n".join(f"{name}:" for name in route.expected_sections)
    align_template = build_alignment_line_template(route, eff_sec)
    if align_template:
        align_constraint = (
            "Start the output (and the first window if multi-window) with this exact first line "
            "(replace N with the actual final shot integer, e.g. 1 or 2), followed by ONE blank line:\n"
            f"{align_template}\n"
        )
    else:
        align_constraint = (
            "Do NOT prepend any image-alignment instruction line; start directly with the first section header.\n"
        )

    beats_constraint = (
        f"Output EXACTLY {req_beats} sequential window blocks separated by ' || ' with the required section headers in each block."
        if req_beats >= 2
        else "Output ONE single continuous prompt block; do NOT include '||' anywhere."
    )

    return (
        f"=== OFFICIAL SKILL CONTEXT ({route.skill_id}) ===\n"
        f"[SKILL.md]\n{skill_md}\n\n"
        f"[{route.h3_guide}]\n{guide_text}\n\n"
        f"=== CURRENT TASK ({route.h3_input_mode}) ===\n"
        f"{task_instruction.strip()}\n\n"
        f"=== TELA STUDIO RUNTIME RULES ===\n"
        f"{runtime_rules.strip()}\n\n"
        "=== FINAL OUTPUT CONSTRAINTS ===\n"
        f"Selected MiniMax-H3 input mode: {route.h3_input_mode}\n"
        f"Selected official guide: {route.h3_guide}\n"
        f"{align_constraint}"
        "Use these EXACT lowercase section headers in this EXACT order:\n"
        f"{headers_block}\n"
        f"{beats_constraint}\n"
        "Output ONLY the plain-text prompt. Do NOT wrap in Markdown code fences (```), "
        "do NOT add commentary, explanations, or extra headings."
    )


def strip_reasoning_only(text: str) -> str:
    """Remove <think>...</think> blocks without masking Markdown code fences."""
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S | re.I).strip()


def _validate_alignment_line(
    beat_text: str, route: H3SkillRoute, eff_sec: float
) -> list[str]:
    errors: list[str] = []
    lines = beat_text.replace("\r\n", "\n").split("\n")
    first_idx = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    if first_idx is None:
        return ["Prompt output is empty."]
    first_line = lines[first_idx].strip()
    dur = f"{float(eff_sec):.2f}"

    if route.h3_input_mode == "I2VA":
        expected = (
            "For the target video, at 0.00 seconds into the target video, "
            "<Picture 1> (from [Shot 1]) is fully referenced."
        )
        if first_line != expected:
            errors.append(
                f"I2VA first line must be exact: {expected!r}"
            )
    elif route.h3_input_mode == "FL2VA":
        pat = (
            r"^How the reference pictures align with the target video\s+[—-]\s+"
            r"Picture 1 \(from Shot 1\) aligns with the 0\.00-second mark of the target video;\s+"
            r"Picture 2 \(from Shot \d+\) aligns with the "
            + re.escape(dur)
            + r"-second mark of the target video\.$"
        )
        if not re.match(pat, first_line):
            errors.append(
                "FL2VA first line must match exact alignment format with "
                f"{dur}-second mark and integer Shot N."
            )
    elif route.h3_input_mode == "L2VA":
        pat = (
            r"^How the reference pictures align with the target video\s+[—-]\s+"
            r"<Picture 1> \(from \[Shot \d+\]\) aligns with the "
            + re.escape(dur)
            + r"-second mark of the target video\.$"
        )
        if not re.match(pat, first_line):
            errors.append(
                "L2VA first line must match exact alignment format with "
                f"{dur}-second mark and integer [Shot N]."
            )

    # Check blank line after alignment line before first core field
    if first_idx + 1 >= len(lines) or lines[first_idx + 1].strip() != "":
        errors.append(
            "Alignment instruction line must be followed by one blank line before integrated_multimodal_description:."
        )
    return errors


def _validate_sections_in_block(
    block: str, expected_sections: tuple[str, ...], *, label: str
) -> list[str]:
    errors: list[str] = []
    positions: list[tuple[str, int]] = []
    for sec in expected_sections:
        matches = list(re.finditer(rf"(?m)^[ \t]*{re.escape(sec)}:", block))
        if not matches:
            errors.append(f"{label} missing required section header '{sec}:'.")
        else:
            if len(matches) > 1:
                errors.append(f"{label} repeats section header '{sec}:'.")
            positions.append((sec, matches[0].start()))
    if len(positions) == len(expected_sections):
        actual_order = [name for name, _ in sorted(positions, key=lambda kv: kv[1])]
        if tuple(actual_order) != expected_sections:
            errors.append(
                f"{label} section headers out of order: got {actual_order}, expected {list(expected_sections)}."
            )
    return errors


def validate_h3_prompt_output(
    raw_text: str,
    *,
    route: H3SkillRoute,
    eff_sec: float,
    req_beats: int,
) -> dict[str, Any]:
    """Validate an H3 LLM output against schema headers, order, alignment line, fences, and || beats."""
    expected_beats = max(1, int(req_beats or 1))
    stripped = strip_reasoning_only(raw_text)
    errors: list[str] = []

    if not stripped:
        return {
            "ok": False,
            "errors": ["Model returned empty output."],
            "expected_beats": expected_beats,
            "actual_beats": 0,
            "retried": False,
        }

    if "```" in stripped:
        errors.append("Output must not contain Markdown code fences (```).")

    if expected_beats >= 2:
        raw_parts = stripped.split("||")
        beats = [p.strip() for p in raw_parts]
        if len(beats) != expected_beats:
            errors.append(
                f"Expected {expected_beats} '||' window blocks, got {len(beats)}."
            )
        elif any(not b for b in beats):
            errors.append("One or more '||' window blocks are empty.")
    else:
        if "||" in stripped:
            errors.append(
                "Single-window prompt must not contain '||' separators."
            )
        beats = [stripped]

    for idx, beat in enumerate(beats):
        if not beat:
            continue
        label = f"Window {idx + 1}" if expected_beats >= 2 else "Prompt"
        if idx == 0 and route.requires_alignment_line:
            errors.extend(_validate_alignment_line(beat, route, eff_sec))
        errors.extend(
            _validate_sections_in_block(beat, route.expected_sections, label=label)
        )

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "expected_beats": expected_beats,
        "actual_beats": len([b for b in beats if b]),
        "retried": False,
    }


def build_h3_repair_instruction(
    errors: list[str],
    *,
    route: H3SkillRoute,
    eff_sec: float,
    req_beats: int,
) -> str:
    """Build a focused single-shot repair prompt detailing exact validation failures."""
    err_lines = "\n".join(f"- {e}" for e in errors)
    headers_str = ", ".join(f"{s}:" for s in route.expected_sections)
    align_template = build_alignment_line_template(route, eff_sec)
    align_note = (
        f"\nExact required first line (followed by one blank line, with integer final Shot N):\n{align_template}"
        if align_template
        else ""
    )
    beat_note = (
        f"Return EXACTLY {req_beats} sequential blocks separated by ' || '."
        if req_beats >= 2
        else "Return ONE single block with NO '||' separators."
    )
    return (
        "Your previous MiniMax-H3 prompt failed strict format validation:\n"
        f"{err_lines}\n\n"
        f"Rewrite the complete prompt cleanly in English for mode {route.h3_input_mode} ({route.h3_guide}). "
        f"Include the exact section headers in strict order: {headers_str}. "
        f"{beat_note} Output plain text ONLY with NO Markdown code fences (```)."
        f"{align_note}"
    )
