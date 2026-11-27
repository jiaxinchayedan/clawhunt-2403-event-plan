# -*- coding: utf-8 -*-
"""加载器校验：变量声明、角色词表、蓝图时长、失败路径。"""

import copy
import json
from pathlib import Path

import pytest

import render

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "evals" / "ops" / "event_plan" / "samples" / "sample_01_closed_door.json"


@pytest.fixture(scope="module")
def meta_body():
    return render.read_template()


def _inputs():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))["inputs"]


def test_no_undeclared_vars(meta_body):
    """验收标准 1：模板通过加载器校验，未声明变量为 0。"""
    meta, body = meta_body
    report = render.validate(meta, body)
    assert report["undeclared"] == []
    assert len(report["business_vars"]) == 12
    assert len(report["system_vars"]) == 7
    assert len(report["used_vars"]) == 19


def test_declared_vars_all_used(meta_body):
    """反向校验：12 个业务变量必须全部出现在正文里，避免声明了却没用。"""
    meta, body = meta_body
    report = render.validate(meta, body)
    assert set(report["business_vars"]) <= set(report["used_vars"])


def test_required_vars_have_no_default(meta_body):
    meta, _ = meta_body
    for var in meta["variables"]:
        if var["required"]:
            assert var["default"] is None, var["name"]
        else:
            assert "default" in var, var["name"]


def test_every_variable_has_source_and_missing(meta_body):
    meta, _ = meta_body
    for var in meta["variables"]:
        assert var["source"].strip(), var["name"]
        assert var["missing"].strip(), var["name"]


def test_role_vocabulary_has_five_roles(meta_body):
    meta, _ = meta_body
    assert meta["role_vocabulary"] == ["主持", "签到", "嘉宾对接", "宣传", "场务"]


def test_blueprints_cover_all_five_types(meta_body):
    meta, body = meta_body
    report = render.validate(meta, body)
    assert report["blueprints"] == {
        "闭门会": 12,
        "沙龙": 8,
        "公开课": 6,
        "资源对接会": 10,
        "线上直播": 4,
    }


def test_missing_required_variable_raises_with_name(meta_body):
    meta, body = meta_body
    inputs = _inputs()
    inputs.pop("event_title")
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(meta, body, inputs)
    assert "event_title" in str(exc.value)


def test_invalid_event_type_lists_allowed_values(meta_body):
    meta, body = meta_body
    inputs = _inputs()
    inputs["event_type"] = "论坛"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(meta, body, inputs)
    message = str(exc.value)
    assert "论坛" in message
    for allowed in ["闭门会", "沙龙", "公开课", "资源对接会", "线上直播"]:
        assert allowed in message


def test_duration_not_multiple_of_15_raises(meta_body):
    meta, body = meta_body
    inputs = _inputs()
    inputs["end_at"] = "2026-12-12T17:10:00"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(meta, body, inputs)
    assert "15 分钟" in str(exc.value)


def test_blueprint_length_mismatch_raises(meta_body):
    """蓝图 12 段（180 分钟）遇到 165 分钟的活动时长必须失败，而不是静默截断。"""
    meta, body = meta_body
    inputs = _inputs()
    inputs["end_at"] = "2026-12-12T16:45:00"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(meta, body, inputs)
    message = str(exc.value)
    assert "12 段" in message and "165" in message


def test_undeclared_variable_detected(meta_body):
    """防假阴性：正文塞入一个未声明变量，加载器必须报出来。"""
    meta, body = meta_body
    with pytest.raises(render.TemplateError) as exc:
        render.validate(meta, body + "\n{{ phantom_var }}\n")
    assert "phantom_var" in str(exc.value)


def test_role_vocabulary_rejects_person_name(meta_body):
    """防假阴性：蓝图里把角色写成人名，加载器必须拒绝。"""
    meta, body = meta_body
    bad = copy.deepcopy(meta)
    bad["agenda_blueprints"][0]["blocks"][0]["role"] = "张三"
    with pytest.raises(render.TemplateError) as exc:
        render.validate(bad, body)
    assert "张三" in str(exc.value)
    assert "角色词表" in str(exc.value)
