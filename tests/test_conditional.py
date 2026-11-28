# -*- coding: utf-8 -*-
"""条件块校验：闭门会 vs 沙龙的文件比对，以及 5 种活动类型各自生效。"""

import json
from pathlib import Path

import pytest

import render

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = ROOT / "evals" / "ops" / "event_plan" / "samples"

MARKERS = {
    "闭门会": "保密与名单审核",
    "沙龙": "轻社交破冰",
    "公开课": "学习成果验收",
    "资源对接会": "一对一轮转对接",
    "线上直播": "直播连麦与弹幕运营",
}

DURATIONS = {
    "闭门会": ("14:00:00", "17:00:00"),
    "沙龙": ("19:00:00", "21:00:00"),
    "公开课": ("14:00:00", "15:30:00"),
    "资源对接会": ("13:30:00", "16:00:00"),
    "线上直播": ("20:00:00", "21:00:00"),
}


@pytest.fixture(scope="module")
def template():
    return render.read_template()


def _render(template, inputs):
    meta, body = template
    return render.render_one(meta, body, inputs)


def _base_inputs():
    return json.loads((SAMPLE_DIR / "sample_01_closed_door.json").read_text(encoding="utf-8"))["inputs"]


def test_closed_door_vs_salon_diff(template):
    """验收标准 3：闭门会含保密与名单审核，沙龙不含（文件比对）。"""
    closed = _render(template, json.loads(
        (SAMPLE_DIR / "sample_01_closed_door.json").read_text(encoding="utf-8"))["inputs"])
    salon = _render(template, json.loads(
        (SAMPLE_DIR / "sample_02_salon.json").read_text(encoding="utf-8"))["inputs"])

    assert "保密" in closed and "名单审核" in closed
    assert "保密" not in salon
    assert "名单审核" not in salon

    closed_lines = set(closed.splitlines())
    salon_lines = set(salon.splitlines())
    only_closed = sorted(closed_lines - salon_lines)
    only_salon = sorted(salon_lines - closed_lines)

    assert any("保密与名单审核" in line for line in only_closed)
    assert any("名单先行" in line for line in only_closed)
    assert any("轻社交破冰" in line for line in only_salon)

    # 差异必须落在条件块范围内：表格行本就随活动规模变化，只统计非表格差异行
    text_only_closed = [line for line in only_closed if not line.startswith("|")]
    text_only_salon = [line for line in only_salon if not line.startswith("|")]
    assert len(text_only_closed) <= 20, text_only_closed
    assert len(text_only_salon) <= 20, text_only_salon


def test_all_five_types_activate_their_own_block(template):
    for event_type, marker in MARKERS.items():
        inputs = _base_inputs()
        inputs["event_type"] = event_type
        head, tail = DURATIONS[event_type]
        inputs["start_at"] = f"2026-12-12T{head}"
        inputs["end_at"] = f"2026-12-12T{tail}"
        text = _render(template, inputs)
        assert marker in text, f"{event_type} 未触发自己的条件块"
        for other, other_marker in MARKERS.items():
            if other == event_type:
                continue
            assert other_marker not in text, f"{event_type} 渲染结果混入了 {other} 的条件块"


def test_salon_input_word_does_not_create_secret_chapter(template):
    """结构判定：客户原文里出现「保密」不等于模板注入了保密章节。"""
    inputs = json.loads((SAMPLE_DIR / "sample_02_salon.json").read_text(encoding="utf-8"))["inputs"]
    inputs["constraints"] = inputs["constraints"] + "；本次活动不涉及保密内容"
    text = _render(template, inputs)
    assert "保密" in text  # 客户原文原样引用
    assert "## 二、本类型侧重点：保密与名单审核" not in text
    assert "## 八、保密与名单审核" not in text
    assert "名单审核" not in text


def test_each_type_agenda_matches_blueprint_length(template):
    """5 种类型各自的议程行数必须等于蓝图段数（15 分钟粒度）。"""
    for event_type, expected_rows in {"闭门会": 12, "沙龙": 8, "公开课": 6,
                                      "资源对接会": 10, "线上直播": 4}.items():
        inputs = _base_inputs()
        inputs["event_type"] = event_type
        head, tail = DURATIONS[event_type]
        inputs["start_at"] = f"2026-12-12T{head}"
        inputs["end_at"] = f"2026-12-12T{tail}"
        text = _render(template, inputs)
        rows = [l for l in text.splitlines() if l.startswith("| ") and "–" in l and "T+" in l]
        assert len(rows) == expected_rows, f"{event_type} 议程行数 {len(rows)} ≠ {expected_rows}"


def test_closed_door_has_dedicated_chapter(template):
    inputs = _base_inputs()
    text = _render(template, inputs)
    assert "## 八、保密与名单审核（闭门会专用）" in text
    assert "## 十、复核与免责" in text
    assert "## 八、待确认清单" not in text


def test_salon_has_no_dedicated_chapter(template):
    inputs = json.loads((SAMPLE_DIR / "sample_02_salon.json").read_text(encoding="utf-8"))["inputs"]
    text = _render(template, inputs)
    assert "## 八、待确认清单" in text
    assert "## 九、复核与免责" in text
    assert "保密与名单审核" not in text


def test_closed_door_list_review_rules(template):
    inputs = _base_inputs()
    text = _render(template, inputs)
    for phrase in ["名单先行", "保密要求", "签到核验", "不录音、不录像、不直播"]:
        assert phrase in text, phrase

def test_closed_door_materials_include_required_items(template):
    """闭门会物料必须含名单核验清单与不拍摄提示牌（此前删掉也不会报错）。"""
    text = _render(template, _base_inputs())
    assert "| 名单核验清单 | 1 份 | 签到 |" in text
    assert "| 不拍摄提示牌 | 28 份 | 场务 |" in text
