# -*- coding: utf-8 -*-
"""设计说明覆盖度校验：12 个变量、5 个条件块、7 个系统变量都必须写到。"""

import re
from pathlib import Path

import pytest

import render

ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / "docs" / "template-design.md"


@pytest.fixture(scope="module")
def meta():
    return render.read_template()[0]


@pytest.fixture(scope="module")
def doc():
    return DESIGN.read_text(encoding="utf-8")


def _section(text: str, keyword: str) -> list[str]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    for title, lines in sections.items():
        if keyword in title:
            return lines
    raise AssertionError(f"未找到包含「{keyword}」的章节")


def _var_rows(lines: list[str]) -> dict[str, list[str]]:
    rows: dict[str, list[str]] = {}
    for line in lines:
        m = re.match(r"^\|\s*`([a-z_]+)`\s*\|(.+)\|\s*$", line)
        if not m:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        rows[m.group(1)] = cells
    return rows


def test_every_variable_documented(meta, doc):
    """验收标准 4：设计说明列出每个输入变量的来源与缺失处理。"""
    rows = _var_rows(_section(doc, "输入变量"))
    declared = [v["name"] for v in meta["variables"]]
    assert len(declared) == 12
    assert set(rows) == set(declared), f"文档缺：{set(declared) - set(rows)}；文档多：{set(rows) - set(declared)}"
    for name, cells in rows.items():
        assert len(cells) == 6, f"{name} 行列数不是 6：{cells}"
        source, missing = cells[4], cells[5]
        assert source and source != "—", f"{name} 缺来源"
        assert missing and missing != "—", f"{name} 缺缺失处理"


def test_required_and_optional_missing_policy_documented(meta, doc):
    rows = _var_rows(_section(doc, "输入变量"))
    for var in meta["variables"]:
        missing = rows[var["name"]][5]
        if var["required"]:
            assert "渲染失败" in missing, f"{var['name']} 必填但文档未写渲染失败"
        else:
            assert "待确认" in missing, f"{var['name']} 可选但文档未写待确认"


def test_system_variables_documented(meta, doc):
    rows = _var_rows(_section(doc, "系统注入变量"))
    declared = [v["name"] for v in meta["system_variables"]]
    assert set(rows) == set(declared)


def test_five_conditional_blocks_documented(meta, doc):
    lines = _section(doc, "条件块")
    table = {}
    for line in lines:
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0] in meta["event_types"]:
            table[cells[0]] = cells
    assert set(table) == set(meta["event_types"])
    for event_type, cells in table.items():
        assert len(cells) == 4, f"{event_type} 行列数不是 4"
        assert f'event_type == "{event_type}"' in cells[1], event_type
        assert cells[2].strip(), f"{event_type} 缺注入内容说明"
        assert cells[3].strip(), f"{event_type} 缺差异说明"


def test_deliverables_table_covers_required_artifacts(doc):
    section = "\n".join(_section(doc, "交付物对应关系"))
    for artifact in [
        "prompts/ops/event_plan/v1.md",
        "out/sample_01_closed_door.md",
        "out/sample_02_salon.md",
        "out/sample_03_resource_match.md",
        "out/sample_04_open_course.md",
        "out/sample_05_online_live.md",
        "out/render_log.txt",
        "docs/template-design.md",
        "scripts/render.py",
    ]:
        assert artifact in section, artifact


def test_every_mentioned_test_exists():
    """防「文档编测试名」：README 与设计说明里提到的每个 test_xxx 都必须真实存在。"""
    docs = [ROOT / "README.md", ROOT / "docs" / "template-design.md"]
    mentioned: set[str] = set()
    for path in docs:
        mentioned |= set(re.findall(r"test_[a-z0-9_]+", path.read_text(encoding="utf-8")))

    actual: set[str] = set()
    for path in (ROOT / "tests").glob("test_*.py"):
        actual |= set(re.findall(r"^def (test_[a-z0-9_]+)", path.read_text(encoding="utf-8"), re.M))

    file_stems = {path.stem for path in (ROOT / "tests").glob("*.py")}
    missing = mentioned - actual - file_stems
    assert not missing, f"文档引用了不存在的测试：{sorted(missing)}"
