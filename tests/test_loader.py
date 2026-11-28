# -*- coding: utf-8 -*-
"""加载器校验：变量声明、角色词表、蓝图时长、类型与时间校验、失败路径。"""

import copy
import json
from pathlib import Path

import pytest

import render

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "evals" / "ops" / "event_plan" / "samples" / "sample_01_closed_door.json"

META, BODY = render.read_template()
REQUIRED = [v["name"] for v in META["variables"] if v["required"]]
OPTIONAL = [v["name"] for v in META["variables"] if not v["required"]]


def _inputs():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))["inputs"]


def test_no_undeclared_vars():
    """验收标准 1：模板通过加载器校验，未声明变量为 0。"""
    report = render.validate(META, BODY, strict=False)
    assert report["errors"] == []
    assert report["warnings"] == []
    assert report["undeclared"] == []
    assert len(report["business_vars"]) == 12
    assert len(report["system_vars"]) == 8
    assert len(report["used_vars"]) == 20


def test_declared_vars_all_used():
    """反向校验：12 个业务变量必须全部出现在正文里，避免声明了却没用。"""
    report = render.validate(META, BODY, strict=False)
    assert report["unused"] == []
    assert report["warnings"] == []
    assert set(report["business_vars"]) <= set(report["used_vars"])


def test_required_vars_have_no_default():
    for var in META["variables"]:
        if var["required"]:
            assert var["default"] is None, var["name"]
        else:
            assert "default" in var, var["name"]


def test_every_variable_has_source_and_missing():
    for var in META["variables"]:
        assert var["source"].strip(), var["name"]
        assert var["missing"].strip(), var["name"]


def test_role_vocabulary_has_five_roles():
    assert META["role_vocabulary"] == ["主持", "签到", "嘉宾对接", "宣传", "场务"]


def test_blueprints_cover_all_five_types():
    report = render.validate(META, BODY, strict=False)
    assert report["blueprints"] == {
        "闭门会": 12,
        "沙龙": 8,
        "公开课": 6,
        "资源对接会": 10,
        "线上直播": 4,
    }


@pytest.mark.parametrize("name", REQUIRED)
def test_each_required_variable_missing_raises(name):
    """8 个必填变量逐个验证：缺失即渲染失败，且错误消息必须报出变量名。"""
    inputs = _inputs()
    inputs.pop(name)
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    assert name in str(exc.value)


@pytest.mark.parametrize("name", OPTIONAL)
def test_each_optional_variable_missing_marked_pending(name):
    """4 个可选变量逐个验证：缺失写「待确认」，并出现在待确认清单里。"""
    inputs = _inputs()
    inputs.pop(name)
    text = render.render_one(META, BODY, inputs)
    assert "待确认" in text
    assert f"- `{name}`" in text, f"{name} 未出现在待确认清单"


def test_blank_list_treated_as_missing():
    """防漏标：speakers=[""] 必须同时写「待确认」并进入待确认清单。"""
    inputs = _inputs()
    inputs["speakers"] = [""]
    text = render.render_one(META, BODY, inputs)
    assert "| 嘉宾 | 待确认 |" in text
    assert "- `speakers`" in text


def test_invalid_event_type_lists_allowed_values():
    inputs = _inputs()
    inputs["event_type"] = "论坛"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    message = str(exc.value)
    assert "论坛" in message
    for allowed in ["闭门会", "沙龙", "公开课", "资源对接会", "线上直播"]:
        assert allowed in message


def test_duration_not_multiple_of_15_raises():
    inputs = _inputs()
    inputs["end_at"] = "2026-12-12T17:10:00"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    assert "15 分钟" in str(exc.value)


def test_agenda_adapts_to_shorter_duration():
    """蓝图 12 段遇到 105 分钟（7 个时段）时合并相邻环节，而不是拒绝渲染。"""
    inputs = _inputs()
    inputs["end_at"] = "2026-12-12T15:45:00"
    text = render.render_one(META, BODY, inputs)
    rows = [l for l in text.splitlines() if l.startswith("| ") and "T+" in l and "–" in l]
    assert len(rows) == 7
    assert " + " in "\n".join(rows)  # 合并后的环节名


def test_agenda_adapts_to_longer_duration():
    """蓝图 12 段遇到 240 分钟（16 个时段）时拆分环节，名称带 1/2、2/2 后缀。"""
    inputs = _inputs()
    inputs["end_at"] = "2026-12-12T18:00:00"
    text = render.render_one(META, BODY, inputs)
    rows = [l for l in text.splitlines() if l.startswith("| ") and "T+" in l and "–" in l]
    assert len(rows) == 16
    assert "（1/2）" in "\n".join(rows) and "（2/2）" in "\n".join(rows)


def test_end_before_start_raises():
    inputs = _inputs()
    inputs["start_at"] = "2026-12-12T17:00:00"
    inputs["end_at"] = "2026-12-12T14:00:00"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    assert "结束时间必须晚于开始时间" in str(exc.value)


def test_date_only_raises():
    inputs = _inputs()
    inputs["start_at"] = "2026-12-12"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    assert "必须包含时分" in str(exc.value)


def test_mixed_timezone_raises_readable_error():
    """时区写法混用（aware + naive）必须给可读错误，不能抛 Python traceback。"""
    inputs = _inputs()
    inputs["start_at"] = "2026-12-12T14:00:00+08:00"
    inputs["end_at"] = "2026-12-12T17:00:00"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    assert "时区写法必须一致" in str(exc.value)


def test_aware_timezone_renders_in_start_offset():
    inputs = _inputs()
    inputs["start_at"] = "2026-12-12T14:00:00+08:00"
    inputs["end_at"] = "2026-12-12T09:00:00+00:00"
    text = render.render_one(META, BODY, inputs)
    assert "共 180 分钟（12 个 15 分钟时段）" in text
    assert "17:00:00+08:00" in text  # end_at 归一到 start_at 的时区


@pytest.mark.parametrize("value", [True, False, "80", 3.5, 0, -5, [80]])
def test_integer_type_rejects_non_positive_int(value):
    inputs = _inputs()
    inputs["expected_attendees"] = value
    with pytest.raises(render.TemplateError):
        render.render_one(META, BODY, inputs)


def test_string_type_requires_str():
    inputs = _inputs()
    inputs["venue_name"] = 12345
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    assert "必须是字符串" in str(exc.value)


def test_string_length_limit():
    inputs = _inputs()
    inputs["event_title"] = "长" * (render.MAX_TEXT_LEN + 1)
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    assert "上限" in str(exc.value)


def test_list_items_must_be_non_empty_strings():
    inputs = _inputs()
    inputs["speakers"] = [{"name": "林某某"}]
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    assert "非空字符串" in str(exc.value)


def test_undeclared_variable_detected():
    """防假阴性：正文塞入一个未声明变量，加载器必须报出来（strict=False 收进 errors）。"""
    report = render.validate(META, BODY + "\n{{ phantom_var }}\n", strict=False)
    assert any("phantom_var" in e for e in report["errors"])
    assert "phantom_var" in report["undeclared"]


def test_unused_declared_variable_warned_not_fatal():
    """已声明未引用只告警、不阻断加载（模板演进时不误伤）；但必须能被报出来。"""
    broken = BODY.replace("{{ past_stats | shown | mdcell }}", "客户未提供")
    report = render.validate(META, broken, strict=False)
    assert "past_stats" in report["unused"]
    assert report["errors"] == []
    assert any("past_stats" in w for w in report["warnings"])


def test_role_vocabulary_rejects_person_name():
    """防假阴性：蓝图里把角色写成人名，加载器必须拒绝。"""
    bad = copy.deepcopy(META)
    bad["agenda_blueprints"][0]["blocks"][0]["role"] = "张三"
    report = render.validate(bad, BODY, strict=False)
    assert any("张三" in e for e in report["errors"])
    assert any("角色词表" in e for e in report["errors"])


def test_strict_mode_raises():
    bad = copy.deepcopy(META)
    bad["slot_minutes"] = 30
    with pytest.raises(render.TemplateError) as exc:
        render.validate(bad, BODY)
    assert "slot_minutes" in str(exc.value)
