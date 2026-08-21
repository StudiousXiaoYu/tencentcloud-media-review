from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "screen_to_sop.py"
SPEC = importlib.util.spec_from_file_location("screen_to_sop", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def test_select_key_times_uses_step_midpoints_and_deduplicates() -> None:
    steps = [
        {"start_seconds": 0, "end_seconds": 4},
        {"start_seconds": 4.2, "end_seconds": 7.8},
        {"start_seconds": 7.9, "end_seconds": 8.1},
    ]
    assert MODULE.select_key_times(steps, 10, 6) == [2.0, 6.0, 8.0]


def test_select_key_times_falls_back_to_uniform_samples() -> None:
    assert MODULE.select_key_times([], 12, 3) == [2.0, 6.0, 10.0]


def test_asr_mode_routes_long_tutorials() -> None:
    assert MODULE.asr_mode_for_duration(60) == "sentence"
    assert MODULE.asr_mode_for_duration(60.01) == "routed"


def test_select_key_times_falls_back_when_vita_covers_only_video_start() -> None:
    steps = [
        {"start_seconds": 0, "end_seconds": 4},
        {"start_seconds": 4, "end_seconds": 10},
    ]
    assert MODULE.select_key_times(steps, 40, 4) == [5.0, 15.0, 25.0, 35.0]


def test_detect_semantic_conflicts_flags_platform_disagreement() -> None:
    structured = {
        "title": "在 Hugging Face 安装模型",
        "steps": [{"start_seconds": 0, "end_seconds": 10}],
    }
    frames = [{"ocr_text": "SkillHub 全部技能"}]
    conflicts = MODULE.detect_semantic_conflicts(structured, "进入 SkillHub", frames, 40)
    assert any("时间线只覆盖" in item for item in conflicts)
    assert any("平台与旁白/OCR 不一致" in item for item in conflicts)


def test_render_sop_keeps_evidence_and_uncertainty() -> None:
    result = {
        "vita": {
            "structured": {
                "title": "复制安装提示词",
                "goal": "找到认证 Skill",
                "success_state": "出现复制成功提示",
                "uncertain_items": ["未确认是否已经安装"],
            }
        },
        "asr": {"text": "选择已认证条目。"},
        "frames": [
            {
                "file": "step.png",
                "second": 8.0,
                "ocr_text": "已认证 复制 prompt",
                "step": {
                    "action": "点击复制",
                    "visible_change": "出现提示",
                    "confidence": "high",
                },
            }
        ],
        "conflicts": [],
    }
    rendered = MODULE.render_sop(result)
    assert "![步骤 1](frames/step.png)" in rendered
    assert "约 8.00 秒" in rendered
    assert "未确认是否已经安装" in rendered


def test_render_sop_with_conflict_retracts_vita_claims() -> None:
    result = {
        "vita": {
            "structured": {
                "title": "错误平台",
                "goal": "已经安装",
                "success_state": "安装成功",
                "uncertain_items": [],
            }
        },
        "asr": {"text": "只复制提示词。"},
        "frames": [
            {
                "file": "step.png",
                "second": 8.0,
                "ocr_text": "复制 prompt",
                "step": {
                    "action": "安装",
                    "visible_change": "成功",
                    "confidence": "high",
                },
            }
        ],
        "conflicts": ["平台冲突"],
    }
    rendered = MODULE.render_sop(result)
    assert "# 操作录屏生成的 SOP（待复核）" in rendered
    assert "原成功状态已撤回" in rendered
    assert "### 1. 安装" not in rendered
