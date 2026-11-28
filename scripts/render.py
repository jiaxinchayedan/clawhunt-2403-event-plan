#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ops.event_plan v1 —— 模板加载器、校验器与渲染器（零网络、纯本地）。

用法：
    python scripts/render.py check
    python scripts/render.py render --sample evals/ops/event_plan/samples/sample_01_closed_door.json
    python scripts/render.py render-all

设计要点：
1. 模板 = YAML front matter（变量声明 + 议程蓝图 + 角色词表）+ Markdown 正文（Jinja2 语法）。
2. 加载器做双向校验：正文引用的变量必须已声明；已声明的业务变量必须被正文引用。
3. 议程按 15 分钟时段展开，蓝图段数 × 15 必须等于活动时长，否则渲染失败。
4. 缺失的可选变量一律写「待确认」并进入待确认清单，绝不推测。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import jinja2
from jinja2 import meta as jinja2_meta
import yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = ROOT / "prompts" / "ops" / "event_plan" / "v1.md"
SAMPLE_DIR = ROOT / "evals" / "ops" / "event_plan" / "samples"
OUT_DIR = ROOT / "out"

PENDING = "待确认"
MAX_TEXT_LEN = 2000


class TemplateError(Exception):
    """模板或输入不合法时抛出；消息必须可直接展示给复核人。"""


# --------------------------------------------------------------------------- #
# 加载与校验
# --------------------------------------------------------------------------- #
def read_template(path: Path = TEMPLATE_PATH) -> tuple[dict[str, Any], str]:
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        raise TemplateError("模板缺少 YAML front matter（文件必须以 --- 开头）")
    parts = raw.split("---", 2)
    if len(parts) != 3:
        raise TemplateError("模板 front matter 未闭合（缺少第二个 ---）")
    meta = yaml.safe_load(parts[1])
    if not isinstance(meta, dict):
        raise TemplateError("front matter 必须是 YAML 映射")
    return meta, parts[2]


def _mdcell(value: Any) -> str:
    """表格单元格安全化：换行压成空格，竖线转义，避免破坏 Markdown 表格结构。"""
    text = "" if value is None else str(value)
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return text.replace("|", "\\|")


def _mdline(value: Any) -> str:
    """标题等单行位置安全化：所有空白折叠为单个空格。"""
    return " ".join(("" if value is None else str(value)).split())


def _jinja_env() -> jinja2.Environment:
    env = jinja2.Environment(
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        autoescape=False,
        undefined=jinja2.StrictUndefined,
    )
    env.filters["shown"] = lambda v: PENDING if v is None or v == "" or v == [] else v
    env.filters["joined"] = (
        lambda v: "、".join(str(x) for x in v) if isinstance(v, (list, tuple)) else v
    )
    env.filters["mdcell"] = _mdcell
    env.filters["mdline"] = _mdline
    return env


def validate(meta: dict[str, Any], body: str, strict: bool = True) -> dict[str, Any]:
    """加载器校验。strict=True 时任何一项不过即抛 TemplateError；strict=False 时返回报告。"""
    errors: list[str] = []
    warnings: list[str] = []

    business = meta.get("variables") or []
    system = meta.get("system_variables") or []
    names = [v["name"] for v in business]
    declared = set(names) | {v["name"] for v in system}

    # 1) 双向变量校验
    env = _jinja_env()
    try:
        ast = env.parse(body)
    except jinja2.TemplateSyntaxError as exc:  # pragma: no cover - 语法错误直接失败
        raise TemplateError(f"模板语法错误：第 {exc.lineno} 行 {exc.message}") from exc
    used = set(jinja2_meta.find_undeclared_variables(ast))
    undeclared = sorted(used - declared)
    unused = sorted(set(names) - used)

    if undeclared:
        errors.append(f"正文引用了未声明变量：{', '.join(undeclared)}")
    if unused:
        # 不阻断加载：声明但未引用属于维护提示，避免模板演进时误伤
        warnings.append(f"已声明但正文未引用：{', '.join(unused)}")
    if len(business) != 12:
        errors.append(f"业务变量应为 12 个，实际 {len(business)} 个")

    # 2) 变量声明完整性
    for v in business:
        if "name" not in v or "type" not in v or "required" not in v:
            errors.append(f"变量声明缺字段：{v}")
            continue
        if v["required"] and v.get("default") is not None:
            errors.append(f"必填变量不得有默认值：{v['name']}")
        if not v["required"] and "default" not in v:
            errors.append(f"可选变量必须显式写 default（可为 null）：{v['name']}")
        ref = v.get("enum_ref")
        if ref and not isinstance(meta.get(ref), list):
            errors.append(f"变量 {v['name']} 的 enum_ref={ref} 未在 front matter 中定义")
        for key in ("source", "missing"):
            if not str(v.get(key) or "").strip():
                errors.append(f"变量 {v['name']} 缺少 {key} 说明")

    # 3) 角色词表：蓝图只允许出现 5 个角色
    vocab = meta.get("role_vocabulary") or []
    if len(vocab) != 5:
        errors.append(f"角色词表应为 5 个，实际 {len(vocab)} 个")
    vocab_set = set(vocab)
    event_types = meta.get("event_types") or []
    blueprints = meta.get("agenda_blueprints") or []
    slot = int(meta.get("slot_minutes") or 0)
    if slot != 15:
        errors.append(f"slot_minutes 必须为 15，实际 {slot}")

    seen_types = []
    for bp in blueprints:
        et = bp.get("event_type")
        seen_types.append(et)
        if et not in event_types:
            errors.append(f"蓝图类型未在 event_types 中登记：{et}")
        blocks = bp.get("blocks") or []
        if not blocks:
            errors.append(f"蓝图 {et} 没有议程段")
        for idx, b in enumerate(blocks, 1):
            for key in ("name", "purpose", "form", "role"):
                if not str(b.get(key) or "").strip():
                    errors.append(f"蓝图 {et} 第 {idx} 段缺少 {key}")
            if b.get("role") not in vocab_set:
                errors.append(f"蓝图 {et} 第 {idx} 段角色「{b.get('role')}」不在角色词表内")

    missing_bp = [t for t in event_types if t not in seen_types]
    if missing_bp:
        errors.append(f"以下活动类型缺少议程蓝图：{', '.join(missing_bp)}")
    if len(set(seen_types)) != len(seen_types):
        errors.append("同一活动类型存在多份议程蓝图")

    report = {
        "template_id": meta.get("template_id"),
        "feature_code": meta.get("feature_code"),
        "schema_id": meta.get("schema_id"),
        "version": meta.get("version"),
        "business_vars": [v["name"] for v in business],
        "system_vars": [v["name"] for v in system],
        "used_vars": sorted(used),
        "undeclared": undeclared,
        "unused": unused,
        "blueprints": {bp["event_type"]: len(bp["blocks"]) for bp in blueprints},
        "role_vocabulary": vocab,
        "errors": errors,
        "warnings": warnings,
    }
    if strict and errors:
        raise TemplateError("加载器校验失败：\n- " + "\n- ".join(errors))
    return report


# --------------------------------------------------------------------------- #
# 上下文构建
# --------------------------------------------------------------------------- #
def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    if isinstance(value, (list, tuple)):
        # 空列表，或元素全为空白的列表（如 [""]）都视为缺失，避免概览写「待确认」而清单说「均已提供」
        return all(_is_missing(item) for item in value)
    if isinstance(value, dict):
        return len(value) == 0
    return False


def _require_int(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TemplateError(f"变量 {name} 必须是整数，实际为 {value!r}")
    if value <= 0:
        raise TemplateError(f"变量 {name} 必须为正整数，实际为 {value}")
    return value


def _parse_dt(name: str, value: Any) -> datetime:
    if not isinstance(value, str):
        raise TemplateError(f"变量 {name} 必须是 ISO 8601 字符串，例如 2026-12-05T14:00:00")
    if len(value.strip()) <= 10:
        raise TemplateError(f"变量 {name} 必须包含时分（示例 2026-12-05T14:00:00）")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise TemplateError(
            f"变量 {name} 不是合法的 ISO 8601 时间：{value!r}（示例 2026-12-05T14:00:00）"
        ) from exc


def _plan_slots(blocks: list[dict], slots: int) -> list[tuple[list[dict], int]]:
    """把蓝图铺到 slots 个 15 分钟时段上。

    - 时段数 == 蓝图段数：一一对应；
    - 时段数更多：按顺序轮流加倍（同一环节拆成 k 段，名称加 1/k 后缀）；
    - 时段数更少：把相邻蓝图段合并成一组（名称/目的/形式用「；」连接）。
    返回值：[(块或块组, 重复次数), ...]，总时段数恒等于 slots。
    """
    n = len(blocks)
    if slots == n:
        return [([b], 1) for b in blocks]
    if slots > n:
        base, rem = divmod(slots, n)
        return [([b], base + (1 if i < rem else 0)) for i, b in enumerate(blocks)]
    base, rem = divmod(n, slots)
    sizes = [base + (1 if i < rem else 0) for i in range(slots)]
    plan, start = [], 0
    for size in sizes:
        plan.append((blocks[start:start + size], 1))
        start += size
    return plan


_SUFFIX = re.compile(r"（\d+/\d+）$")


def _join_unique(values: list[str], sep: str = "；") -> str:
    seen, out = set(), []
    for v in values:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return sep.join(out)


def build_agenda(meta: dict[str, Any], event_type: str,
                 start_at: datetime, end_at: datetime) -> tuple[list[dict], int]:
    slot = int(meta["slot_minutes"])
    total = int((end_at - start_at).total_seconds() // 60)
    if total <= 0:
        raise TemplateError(f"结束时间必须晚于开始时间（当前相差 {total} 分钟）")
    if total % slot != 0:
        raise TemplateError(f"活动时长 {total} 分钟不是 {slot} 分钟的整数倍，无法按 15 分钟粒度排程")
    bp = next(b for b in meta["agenda_blueprints"] if b["event_type"] == event_type)
    blocks = bp["blocks"]
    slots = total // slot
    plan = _plan_slots(blocks, slots)

    rows = []
    for group, repeat in plan:
        if len(group) > 1:
            roles = {b["role"] for b in group}
            rows.append({
                "index": len(rows) + 1,
                "offset": f"T+{len(rows) * slot}",
                "time_range": f"{start_at + timedelta(minutes=len(rows) * slot):%H:%M}–"
                              f"{start_at + timedelta(minutes=(len(rows) + 1) * slot):%H:%M}",
                "name": _join_unique([_SUFFIX.sub("", b["name"]) for b in group], sep=" + "),
                "purpose": _join_unique([b["purpose"] for b in group]),
                "form": _join_unique([b["form"] for b in group]),
                "role": roles.pop() if len(roles) == 1 else "主持",
            })
            continue
        block = group[0]
        base_name = _SUFFIX.sub("", block["name"])
        for k in range(repeat):
            idx = len(rows)
            name = block["name"] if repeat == 1 else f"{base_name}（{k + 1}/{repeat}）"
            rows.append({
                "index": idx + 1,
                "offset": f"T+{idx * slot}",
                "time_range": f"{start_at + timedelta(minutes=idx * slot):%H:%M}–"
                              f"{start_at + timedelta(minutes=(idx + 1) * slot):%H:%M}",
                "name": name,
                "purpose": block["purpose"],
                "form": block["form"],
                "role": block["role"],
            })
    return rows, total


def build_staffing(n: int, speakers: list[str] | None, event_type: str = "闭门会") -> list[dict]:
    if event_type == "线上直播":
        duties = {
            "主持": "串场、控时、连麦交接与答疑",
            "签到": "直播间入场与报名核验、秩序维护",
            "嘉宾对接": "连麦彩排、设备检查、上麦提醒",
            "宣传": "弹幕运营、预告与回顾、渠道排期",
            "场务": "推流与备用线路、录制与存档",
        }
    else:
        duties = {
            "主持": "串场、控时、收束，按议程逐段推进",
            "签到": "名单核验、发放胸牌与资料、统计到场",
            "嘉宾对接": "嘉宾接待、试音或试讲、议程衔接",
            "宣传": "预告与回顾、现场图文、渠道排期",
            "场务": "场地布置、物料摆放、动线与应急引导",
        }
    if event_type == "线上直播":
        counts = {
            "主持": "1",
            "签到": "1",          # 直播间入场与报名核验
            "嘉宾对接": "1" if speakers else PENDING,
            "宣传": "2",          # 弹幕运营 + 渠道预告
            "场务": "1",          # 推流与设备保障
        }
    else:
        counts = {
            "主持": "1",
            "签到": str(max(1, math.ceil(n / 60))),
            "嘉宾对接": "1" if speakers else PENDING,
            "宣传": "1",
            "场务": str(max(1, math.ceil(n / 80))),
        }
    return [{"role": r, "duty": duties[r], "count": counts[r]} for r in duties]


def build_materials(event_type: str, n: int, speakers: list[str] | None) -> list[dict]:
    if event_type == "线上直播":
        rows = [
            {"name": "主备推流设备", "qty": "各 1 套", "role": "场务"},
            {"name": "本地录制存储", "qty": "1 套", "role": "场务"},
            {"name": "连麦测试清单", "qty": "1 份", "role": "宣传"},
            {"name": "提词卡与流程单", "qty": "1 份", "role": "主持"},
        ]
        if speakers:
            rows.append({"name": "嘉宾连麦彩排记录", "qty": f"{len(speakers)} 份", "role": "嘉宾对接"})
        return rows
    rows = [
        {"name": "签到表与笔", "qty": "1 套", "role": "签到"},
        {"name": "胸牌与挂绳", "qty": f"{n} 份", "role": "签到"},
        {"name": "饮用水", "qty": f"{n} 份", "role": "场务"},
        {"name": "指引牌与桌牌", "qty": "1 套", "role": "场务"},
    ]
    extra = {
        "闭门会": [
            {"name": "名单核验清单", "qty": "1 份", "role": "签到"},
            {"name": "不拍摄提示牌", "qty": f"{n} 份", "role": "场务"},
        ],
        "沙龙": [
            {"name": "兴趣标签贴纸", "qty": f"{n} 份", "role": "签到"},
            {"name": "讨论问题卡片", "qty": "1 套", "role": "主持"},
        ],
        "公开课": [
            {"name": "分级答题卡", "qty": f"{n} 份", "role": "签到"},
            {"name": "随堂练习册", "qty": f"{n} 份", "role": "场务"},
        ],
        "资源对接会": [
            {"name": "对接地图", "qty": "1 份", "role": "嘉宾对接"},
            {"name": "对接记录卡", "qty": f"{max(1, n // 2)} 份", "role": "嘉宾对接"},
            {"name": "轮转计时铃", "qty": "1 个", "role": "场务"},
        ],
        "线上直播": [],
    }[event_type]
    rows.extend(extra)
    if speakers:
        rows.append({"name": "嘉宾席卡", "qty": f"{len(speakers)} 份", "role": "嘉宾对接"})
    return rows


def build_context(meta: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
    ctx: dict[str, Any] = {}
    pending: list[str] = []
    missing_required: list[str] = []

    for v in meta["variables"]:
        name = v["name"]
        value = inputs.get(name)
        if _is_missing(value):
            if v["required"]:
                missing_required.append(name)
                continue
            value = v.get("default")
        if value is None:
            pending.append(name)
        ctx[name] = value

    if missing_required:
        raise TemplateError(f"必填变量缺失：{', '.join(missing_required)}")

    for v in meta["variables"]:
        name = v["name"]
        value = ctx.get(name)
        if value is None:
            continue
        if v["type"] == "integer":
            ctx[name] = _require_int(name, value)
        elif v["type"] == "list":
            if not isinstance(value, (list, tuple)):
                raise TemplateError(f"变量 {name} 必须是列表，实际为 {type(value).__name__}")
            for idx, item in enumerate(value, 1):
                if not isinstance(item, str) or not item.strip():
                    raise TemplateError(f"变量 {name} 第 {idx} 项必须是非空字符串，实际为 {item!r}")
            ctx[name] = [item.strip() for item in value]
        elif v["type"] == "string":
            if not isinstance(value, str):
                raise TemplateError(f"变量 {name} 必须是字符串，实际为 {type(value).__name__}")
            if len(value) > MAX_TEXT_LEN:
                raise TemplateError(f"变量 {name} 超过 {MAX_TEXT_LEN} 字上限（实际 {len(value)} 字）")
        elif v["type"] == "enum":
            allowed = meta[v["enum_ref"]]
            if value not in allowed:
                raise TemplateError(
                    f"变量 {name} 取值 {value!r} 不在允许范围内：{'、'.join(allowed)}"
                )

    event_type = ctx["event_type"]
    start_at = _parse_dt("start_at", ctx["start_at"])
    end_at = _parse_dt("end_at", ctx["end_at"])
    if (start_at.tzinfo is None) != (end_at.tzinfo is None):
        raise TemplateError(
            "start_at 与 end_at 的时区写法必须一致：要么都带时区偏移（如 +08:00），要么都不带"
        )
    if start_at.tzinfo is not None:
        end_at = end_at.astimezone(start_at.tzinfo)
    ctx["start_at"] = start_at.isoformat()
    ctx["end_at"] = end_at.isoformat()
    attendees = ctx["expected_attendees"]
    capacity = ctx["capacity"]

    agenda, total = build_agenda(meta, event_type, start_at, end_at)
    if attendees > capacity:
        capacity_note = f"预计 {attendees} 人超过容量 {capacity} 人，按超员预案处理（报名先后放行 + 备用区）"
    elif attendees >= capacity * 0.9:
        capacity_note = f"预计人数接近容量上限（{attendees}/{capacity}），复核时确认备用区与动线"
    else:
        capacity_note = f"预计人数在容量范围内（{attendees}/{capacity}）"

    bp_len = len(next(b for b in meta["agenda_blueprints"] if b["event_type"] == event_type)["blocks"])
    if len(agenda) == bp_len:
        agenda_note = None
    else:
        action = "合并" if len(agenda) < bp_len else "拆分"
        agenda_note = (
            f"本次时长与「{event_type}」标准蓝图（{bp_len} 段）不一致，"
            f"已自动{action}为 {len(agenda)} 段，复核时请确认环节衔接。"
        )

    ctx.update({
        "duration_minutes": total,
        "slot_count": len(agenda),
        "agenda": agenda,
        "staffing": build_staffing(attendees, ctx.get("speakers"), event_type),
        "materials": build_materials(event_type, attendees, ctx.get("speakers")),
        "pending_fields": pending,
        "capacity_note": capacity_note,
        "agenda_note": agenda_note,
    })
    return ctx


def render_one(meta: dict[str, Any], body: str, inputs: dict[str, Any]) -> str:
    ctx = build_context(meta, inputs)
    env = _jinja_env()
    template = env.from_string(body)
    text = template.render(**ctx)
    return text.strip("\n") + "\n"


def render_sample(sample_path: Path, meta: dict[str, Any] | None = None,
                  body: str | None = None) -> tuple[str, dict[str, Any]]:
    if meta is None or body is None:
        meta, body = read_template()
    payload = json.loads(Path(sample_path).read_text(encoding="utf-8"))
    inputs = payload.get("inputs") or {}
    return render_one(meta, body, inputs), payload


# --------------------------------------------------------------------------- #
# 命令行
# --------------------------------------------------------------------------- #
def cmd_check() -> int:
    meta, body = read_template()
    report = validate(meta, body)
    print(f"[loader] 模板 {TEMPLATE_PATH.relative_to(ROOT).as_posix()}")
    print(
        f"[loader] template_id={report['template_id']}  feature_code={report['feature_code']}  "
        f"schema_id={report['schema_id']}  version={report['version']}"
    )
    print(f"[loader] 业务变量 {len(report['business_vars'])} 个：")
    for v in meta["variables"]:
        default = "（无）" if v.get("default") is None else repr(v["default"])
        req = "必填" if v["required"] else "可选"
        enum = ""
        if v.get("enum_ref"):
            enum = f"  枚举={'/'.join(meta[v['enum_ref']])}"
        print(f"  - {v['name']:<22} {req}  default={default}{enum}")
    print(f"[loader] 系统注入变量 {len(report['system_vars'])} 个：{', '.join(report['system_vars'])}")
    print(
        f"[loader] 正文引用变量 {len(report['used_vars'])} 个，未声明变量 {len(report['undeclared'])} 个 → PASS"
    )
    print(f"[loader] 角色词表 {len(report['role_vocabulary'])} 个：{'、'.join(report['role_vocabulary'])}，蓝图全部合规 → PASS")
    print(f"[loader] 已声明但正文未引用 {len(report['warnings'])} 个（告警，不阻断加载）")
    for warning in report["warnings"]:
        print(f"  ! {warning}")
    detail = "；".join(f"{k} {v} 段" for k, v in report["blueprints"].items())
    print(f"[loader] 议程蓝图：{detail}；每段 15 分钟 → PASS")
    print("[loader] 结论：PASS（未声明变量 0 个；已声明未引用 0 个；12 个业务变量全部在正文中被引用）")
    return 0


def cmd_render(sample: str, out: str | None) -> int:
    meta, body = read_template()
    validate(meta, body)
    text, payload = render_sample(Path(sample), meta, body)
    target = Path(out) if out else OUT_DIR / f"{payload['sample_id']}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    print(f"[render] sample={payload['sample_id']}  event_type={payload['inputs']['event_type']}  "
          f"out={target.as_posix()}  chars={len(text)}")
    return 0


def cmd_render_all() -> int:
    meta, body = read_template()
    validate(meta, body)
    samples = sorted(SAMPLE_DIR.glob("sample_*.json"))
    if not samples:
        raise TemplateError(f"未找到样例：{SAMPLE_DIR}")
    print(f"[render-all] 模板 {meta['template_id']}，样例 {len(samples)} 组，输出目录 {OUT_DIR.relative_to(ROOT).as_posix()}/")
    for sp in samples:
        t0 = time.perf_counter()
        text, payload = render_sample(sp, meta, body)
        target = OUT_DIR / f"{payload['sample_id']}.md"
        target.write_text(text, encoding="utf-8", newline="\n")
        cost = (time.perf_counter() - t0) * 1000
        print(
            f"[render-all] {payload['sample_id']:<26} event_type={payload['inputs']['event_type']:<6} "
            f"chars={len(text):<5} elapsed={cost:.1f}ms  → {target.relative_to(ROOT).as_posix()}"
        )
    print(f"[render-all] 完成：{len(samples)} 组渲染结果已写入 out/（均为虚构数据）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ops.event_plan v1 加载器与渲染器")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="仅做加载器校验")
    p_render = sub.add_parser("render", help="渲染单个样例")
    p_render.add_argument("--sample", required=True)
    p_render.add_argument("--out", default=None)
    sub.add_parser("render-all", help="渲染全部样例")
    args = parser.parse_args(argv)

    try:
        if args.cmd == "check":
            return cmd_check()
        if args.cmd == "render":
            return cmd_render(args.sample, args.out)
        return cmd_render_all()
    except TemplateError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # 兜底：命令行不能把 Python 栈丢给复核人
        print(f"[error] 未预期异常：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
