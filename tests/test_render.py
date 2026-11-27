# -*- coding: utf-8 -*-
"""渲染结果的结构校验：金额约束、15 分钟粒度、角色词表、待确认、宣传节奏、风险预案。"""

import json
import re
from pathlib import Path

import pytest

import render

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = ROOT / "evals" / "ops" / "event_plan" / "samples"
OUT_DIR = ROOT / "out"

AGENDA_ROW = re.compile(r"^\|\s*(\d+)\s*\|\s*(\d{2}):(\d{2})–(\d{2}):(\d{2})\s*\|")
ROLES = {"主持", "签到", "嘉宾对接", "宣传", "场务"}


@pytest.fixture(scope="module")
def template():
    return render.read_template()


@pytest.fixture(scope="module")
def rendered(template):
    meta, body = template
    result = {}
    for path in sorted(SAMPLE_DIR.glob("sample_*.json")):
        text, payload = render.render_sample(path, meta, body)
        result[payload["sample_id"]] = (text, payload)
    return result


def _sections(md: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in md.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return sections


def _section(md: str, keyword: str) -> list[str]:
    for title, lines in _sections(md).items():
        if keyword in title:
            return lines
    raise AssertionError(f"未找到包含「{keyword}」的章节")


def _table_rows(lines: list[str]) -> list[list[str]]:
    rows = []
    for line in lines:
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(set(c) <= set("-: ") for c in cells):
            continue
        if cells and cells[0] in ("#", "物料", "角色", "节点", "风险", "环节", "项目"):
            continue
        rows.append(cells)
    return rows


def test_price_constraints_present(rendered):
    """验收标准 2：3 组渲染结果均出现「不含价格」「不计算金额」。"""
    assert len(rendered) == 3
    for sample_id, (text, _) in rendered.items():
        assert "不含价格" in text, sample_id
        assert "不计算金额" in text, sample_id
        assert text.count("不含价格") >= 2, sample_id
        assert text.count("不计算金额") >= 2, sample_id


def test_agenda_is_15_minute_granularity(rendered):
    for sample_id, (text, payload) in rendered.items():
        lines = _section(text, "议程（15 分钟粒度）")
        rows = [AGENDA_ROW.match(line) for line in lines if AGENDA_ROW.match(line)]
        expected = payload["inputs"]
        start = render.datetime.fromisoformat(expected["start_at"])
        end = render.datetime.fromisoformat(expected["end_at"])
        minutes = int((end - start).total_seconds() // 60)
        assert len(rows) == minutes // 15, sample_id
        prev_end = None
        for idx, m in enumerate(rows):
            assert int(m.group(1)) == idx + 1
            s = int(m.group(2)) * 60 + int(m.group(3))
            e = int(m.group(4)) * 60 + int(m.group(5))
            assert e - s == 15, f"{sample_id} 第 {idx + 1} 行不是 15 分钟"
            if prev_end is not None:
                assert s == prev_end, f"{sample_id} 第 {idx + 1} 行与上一时段不连续"
            prev_end = e
        assert f"共 {minutes} 分钟（{minutes // 15} 个 15 分钟时段）" in text


def test_roles_only_from_vocabulary(rendered):
    for sample_id, (text, payload) in rendered.items():
        for line in _section(text, "议程（15 分钟粒度）"):
            if AGENDA_ROW.match(line):
                assert line.strip().strip("|").split("|")[-1].strip() in ROLES, line
        staffing = _table_rows(_section(text, "分工"))
        assert [r[0] for r in staffing] == ["主持", "签到", "嘉宾对接", "宣传", "场务"]
        division_text = "\n".join(_section(text, "分工"))
        for speaker in payload["inputs"].get("speakers") or []:
            assert speaker not in division_text


def test_materials_have_no_price_columns(rendered):
    for sample_id, (text, _) in rendered.items():
        rows = _table_rows(_section(text, "物料清单"))
        assert rows, sample_id
        for row in rows:
            assert len(row) == 3, row  # 物料 / 数量 / 负责角色
            assert "价" not in row[0] and "元" not in "".join(row)


def test_promo_cadence_covers_t14_to_t1(rendered):
    for sample_id, (text, _) in rendered.items():
        nodes = [r[0] for r in _table_rows(_section(text, "宣传节奏"))]
        assert nodes[:6] == ["T-14", "T-7", "T-3", "T-1", "T", "T+1"], sample_id


def test_risk_plan_min_three(rendered):
    for sample_id, (text, _) in rendered.items():
        risks = [r[0] for r in _table_rows(_section(text, "风险预案"))]
        assert len(risks) >= 3, sample_id
        for required in ["嘉宾迟到", "报名不足", "超员"]:
            assert required in risks, f"{sample_id} 缺风险：{required}"


def test_pending_fields_marked(rendered):
    salon_text, _ = rendered["sample_02_salon"]
    assert "| 嘉宾 | 待确认 |" in salon_text
    assert "| 历史数据 | 待确认 |" in salon_text
    pending = _section(salon_text, "待确认清单")
    joined = "\n".join(pending)
    assert "`speakers`" in joined and "`past_stats`" in joined

    closed_text, _ = rendered["sample_01_closed_door"]
    assert "无。12 个输入变量均已提供。" in closed_text


def test_capacity_note_for_overbooked_sample(rendered):
    text, _ = rendered["sample_03_resource_match"]
    assert "超过容量 70 人" in text
    assert "超员" in "\n".join(_section(text, "风险预案"))


def test_review_queue_banner(rendered):
    for sample_id, (text, _) in rendered.items():
        head = "\n".join(text.splitlines()[:4])
        tail = "\n".join(text.splitlines()[-4:])
        assert "仅进入复核队列" in head, sample_id
        assert "不得直接对外发送" in tail, sample_id


def test_invalid_date_format_raises(template):
    meta, body = template
    inputs = json.loads((SAMPLE_DIR / "sample_02_salon.json").read_text(encoding="utf-8"))["inputs"]
    inputs["start_at"] = "2026/12/19 19:00"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(meta, body, inputs)
    assert "ISO 8601" in str(exc.value)


def test_committed_outputs_up_to_date(template, rendered):
    """仓库里提交的 3 份渲染结果必须与当前模板渲染一致，防止改了模板忘记重新生成。"""
    meta, body = template
    for sample_id, (text, _) in rendered.items():
        path = OUT_DIR / f"{sample_id}.md"
        assert path.exists(), path
        committed = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        assert committed == text, f"{sample_id} 渲染结果与仓库内文件不一致，请重跑 render-all"
