# -*- coding: utf-8 -*-
"""渲染结果校验：金额约束、15 分钟粒度、角色词表、金额/人名红线、Markdown 注入、待确认。"""

import json
import re
from pathlib import Path

import pytest

import render

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = ROOT / "evals" / "ops" / "event_plan" / "samples"
OUT_DIR = ROOT / "out"
META, BODY = render.read_template()

AGENDA_ROW = re.compile(r"^\|\s*(\d+)\s*\|\s*(\d{2}):(\d{2})–(\d{2}):(\d{2})\s*\|")
ROLES = {"主持", "签到", "嘉宾对接", "宣传", "场务"}
MONEY_AMOUNT = re.compile(r"(¥|￥)\s*\d|\d+(?:\.\d+)?\s*(?:元|万元|亿元|万|亿|块)")
MONEY_WORD = re.compile(r"报价|单价|合计|预算|费用")


def _has_money(text: str) -> bool:
    """有金额数字即命中；仅有「报价/预算」等词时，要求附近 12 字内出现数字。"""
    if MONEY_AMOUNT.search(text):
        return True
    for m in MONEY_WORD.finditer(text):
        window = text[max(0, m.start() - 12): m.end() + 12]
        if re.search(r"\d", window):
            return True
    return False


PII = re.compile(r"1[3-9]\d{9}|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\d{17}[\dXx]")
FAKE_ORG = re.compile(r"有限公司|集团|股份|控股")


@pytest.fixture(scope="module")
def rendered():
    result = {}
    for path in sorted(SAMPLE_DIR.glob("sample_*.json")):
        text, payload = render.render_sample(path, META, BODY)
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


def _inputs(sample_id: str = "sample_01_closed_door") -> dict:
    return json.loads((SAMPLE_DIR / f"{sample_id}.json").read_text(encoding="utf-8"))["inputs"]


def test_price_constraints_present(rendered):
    """验收标准 2：3 组渲染结果均出现两句固定约束（按固定句式断言，不只数关键词）。"""
    assert len(rendered) == 5  # 3 组主样例 + 2 组补充样例，覆盖全部 5 种活动类型
    for sample_id, (text, _) in rendered.items():
        assert "物料只列名称、数量与负责角色：**不含价格**；AI **不计算金额**" in text, sample_id
        assert "本方案**不含价格**，也**不计算金额**" in text, sample_id
        assert text.count("不含价格") == 3, sample_id
        assert text.count("不计算金额") == 2, sample_id


def test_no_money_in_generated_tables(rendered):
    """红线：模板生成的四类表格里不得出现金额、报价、合计、预算、费用。"""
    sections = ["议程", "分工", "物料", "宣传节奏", "风险预案"]
    for sample_id, (text, _) in rendered.items():
        for keyword in sections:
            for row in _table_rows(_section(text, keyword)):
                joined = " | ".join(row)
                assert not _has_money(joined), f"{sample_id} 的「{keyword}」出现金额字样：{joined}"


def test_agenda_is_15_minute_granularity(rendered):
    for sample_id, (text, payload) in rendered.items():
        lines = _section(text, "议程（15 分钟粒度）")
        rows = [AGENDA_ROW.match(line) for line in lines if AGENDA_ROW.match(line)]
        inputs = payload["inputs"]
        start = render.datetime.fromisoformat(inputs["start_at"])
        end = render.datetime.fromisoformat(inputs["end_at"])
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


def test_no_person_names_in_agenda(rendered):
    """红线：人名不得进入议程的环节/目的/形式，不只「负责角色」一列。"""
    for sample_id, (text, payload) in rendered.items():
        agenda = "\n".join(_section(text, "议程（15 分钟粒度）"))
        for speaker in payload["inputs"].get("speakers") or []:
            assert speaker not in agenda, f"{sample_id} 议程出现嘉宾姓名：{speaker}"
        assert "某某" not in agenda, sample_id


def test_materials_have_no_price_columns(rendered):
    for sample_id, (text, _) in rendered.items():
        rows = _table_rows(_section(text, "物料清单"))
        assert rows, sample_id
        for row in rows:
            assert len(row) == 3, row  # 物料 / 数量 / 负责角色
            assert not _has_money(" | ".join(row)), row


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


def test_capacity_note_three_branches(rendered):
    """容量提示的三个分支各自都要有断言（此前只有超员分支被测）。"""
    assert "预计人数在容量范围内（28/40）" in rendered["sample_01_closed_door"][0]
    assert "预计人数接近容量上限（55/60）" in rendered["sample_02_salon"][0]
    assert "预计 80 人超过容量 70 人" in rendered["sample_03_resource_match"][0]


def test_staffing_formula():
    """分工推导公式的边界：28 人各 1 名，300 人为 5 名签到 / 4 名场务。"""
    small = {s["role"]: s["count"] for s in render.build_staffing(28, None)}
    assert small["签到"] == "1" and small["场务"] == "1"
    assert small["嘉宾对接"] == "待确认"  # 无嘉宾时不编造
    large = {s["role"]: s["count"] for s in render.build_staffing(300, ["甲"])}
    assert large["签到"] == "5" and large["场务"] == "4"


def test_pending_fields_marked(rendered):
    salon_text, _ = rendered["sample_02_salon"]
    assert "| 嘉宾 | 待确认 |" in salon_text
    assert "| 历史数据 | 待确认 |" in salon_text
    joined = "\n".join(_section(salon_text, "待确认清单"))
    assert "`speakers`" in joined and "`past_stats`" in joined

    closed_text, _ = rendered["sample_01_closed_door"]
    assert "无。12 个输入变量均已提供。" in closed_text


def test_blank_list_not_silently_dropped():
    """防漏标：speakers=[""] 时概览与待确认清单必须一致。"""
    inputs = _inputs()
    inputs["speakers"] = [""]
    text = render.render_one(META, BODY, inputs)
    assert "| 嘉宾 | 待确认 |" in text
    assert "- `speakers`" in text


def test_no_pii_or_real_org_in_output(rendered):
    for sample_id, (text, _) in rendered.items():
        assert not PII.search(text), f"{sample_id} 出现疑似个人信息"
        assert not FAKE_ORG.search(text), f"{sample_id} 出现疑似真实机构名"


def test_no_invented_entities(rendered):
    """红线：不编造嘉宾/机构/历史数据——未提供处只能写「待确认」。"""
    salon_text, salon_payload = rendered["sample_02_salon"]
    assert salon_payload["inputs"].get("speakers") is None
    assert "| 嘉宾 | 待确认 |" in salon_text
    assert "| 历史数据 | 待确认 |" in salon_text
    assert "某某" not in salon_text  # 没有嘉宾，就不能出现任何嘉宾姓名

    for sample_id, (text, payload) in rendered.items():
        for speaker in payload["inputs"].get("speakers") or []:
            assert speaker in text, f"{sample_id} 丢了客户提供的嘉宾 {speaker}"
        stats = payload["inputs"].get("past_stats")
        if stats:
            assert stats in text, f"{sample_id} 丢了客户提供的历史数据原文"


def test_markdown_injection_neutralized():
    """竖线不得破坏表格列数，换行不得伪造章节标题。"""
    inputs = _inputs()
    inputs["venue_name"] = "A 栋 | 3 层 | 保密厅"
    inputs["constraints"] = "第一行\n## 八、保密与名单审核（伪造）\n第三行"
    inputs["event_title"] = "标题\n# 注入标题"
    text = render.render_one(META, BODY, inputs)

    assert text.splitlines()[0].startswith("# 标题 # 注入标题 · 活动执行方案（闭门会）")
    assert "\n## 八、保密与名单审核（伪造）" not in text
    assert "| 场地 | A 栋 \\| 3 层 \\| 保密厅 |" in text
    assert "第一行 ## 八、保密与名单审核（伪造） 第三行" in text


def test_review_queue_banner(rendered):
    for sample_id, (text, _) in rendered.items():
        head = "\n".join(text.splitlines()[:4])
        tail = "\n".join(text.splitlines()[-4:])
        assert "仅进入复核队列" in head, sample_id
        assert "不得直接对外发送" in tail, sample_id


def test_invalid_date_format_raises():
    inputs = _inputs("sample_02_salon")
    inputs["start_at"] = "2026/12/19 19:00"
    with pytest.raises(render.TemplateError) as exc:
        render.render_one(META, BODY, inputs)
    assert "ISO 8601" in str(exc.value)


def test_committed_outputs_up_to_date(rendered):
    """仓库里提交的 3 份渲染结果必须与当前模板渲染一致，防止改了模板忘记重新生成。"""
    for sample_id, (text, _) in rendered.items():
        path = OUT_DIR / f"{sample_id}.md"
        assert path.exists(), path
        committed = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        assert committed == text, f"{sample_id} 渲染结果与仓库内文件不一致，请重跑 render-all"

def test_online_live_uses_online_materials_and_duties(rendered):
    """线上直播不得出现胸牌、饮用水、场地布置等线下物料/分工。"""
    text, _ = rendered["sample_05_online_live"]
    assert "胸牌" not in text
    assert "饮用水" not in text
    assert "场地布置" not in text
    assert "主备推流设备" in text and "本地录制存储" in text

def test_render_log_present():
    """「一次真实调用输出」必须落盘可查：out/render_log.txt 记录 render-all 的实际输出。"""
    log = OUT_DIR / "render_log.txt"
    assert log.exists(), "缺少 out/render_log.txt（真实调用输出）"
    text = log.read_text(encoding="utf-8")
    for sample_id in ["sample_01_closed_door", "sample_05_online_live"]:
        assert sample_id in text
    assert "完成：5 组渲染结果" in text

def test_online_live_promo_and_risk_are_online_specific(rendered):
    """线上直播的宣传与风险话术必须是线上口径，不能沿用「场地/交通/备用区/入口」。"""
    text, _ = rendered["sample_05_online_live"]
    promo = "\n".join(_section(text, "宣传节奏"))
    assert "开播提醒" in promo and "观看链接" in promo
    assert "交通" not in promo
    offline = "\n".join(_section(rendered["sample_01_closed_door"][0], "宣传节奏"))
    assert "交通" in offline  # 线下仍保留行前通知

    risks = {r[0]: r for r in _table_rows(_section(text, "风险预案"))}
    assert "推流" in risks["超员"][2]
    assert "备用区" not in risks["超员"][2] and "入口" not in risks["超员"][2]
    assert "连线测试" in risks["嘉宾迟到"][1]
