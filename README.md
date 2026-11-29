# ops.event_plan v1 —— 活动方案提示词模板（活动类型 / 目标人群 / 议程结构）

本仓库交付「会员空间平台 · 运营辅助」中**活动方案模板**这一单：
一个可被加载器校验的模板文件、5 种活动类型的条件块、3 组主样例 + 2 组补充样例的全虚构渲染结果（覆盖全部 5 种活动类型），以及配套的加载器 / 渲染器 / 测试。

- feature_code：`ops.event_plan`　｜　schema_id：`ops.event_plan`　｜　版本：v1
- 运行环境：Python 3.11+（实测 3.13.14）、jinja2 3.1.6、PyYAML 6.0.3、pytest 8.4.2
- 运行期零网络调用：渲染与校验全部在本地完成
- **输出策略：仅进入复核队列，不得直接对外发送**（模板首屏与末节各声明一次）

---

## 一、目录结构

```
prompts/ops/event_plan/v1.md            模板本体（YAML front matter 声明 + Markdown 正文）
docs/template-design.md                 设计说明：12 个变量来源/缺失处理、5 个条件块、结构约束
evals/ops/event_plan/samples/           5 组全虚构输入（3 组主样例 + 2 组补充样例，覆盖全部 5 种活动类型）
scripts/render.py                       加载器（check）+ 渲染器（render / render-all）
scripts/compare_types.py                两种活动类型的差异比对（验收标准 3 的复现脚本）
out/                                    5 组渲染结果 + render_log.txt（真实调用输出，已提交）
tests/                                  76 个测试（加载器 / 渲染结构 / 条件块 / 文档覆盖 / 内容安全）
requirements.txt                        依赖版本钉住
```

---

## 二、快速开始

```bash
pip install -r requirements.txt

python scripts/render.py check        # 加载器校验：变量声明、角色词表、蓝图时长
python scripts/render.py render-all   # 渲染 5 组样例到 out/
python -m pytest tests/ -v            # 76 个测试
```

单组渲染：

```bash
python scripts/render.py render --sample evals/ops/event_plan/samples/sample_02_salon.json
```

---

## 三、模板工作机制

1. **front matter 是唯一事实源**：`variables`（12 个客户输入，含 `required` / `default` / `source` / `missing`）、`system_variables`（8 个渲染期注入）、`role_vocabulary`（5 个角色）、`event_types` / `goals`（枚举）、`agenda_blueprints`（5 种类型各自的 15 分钟时段蓝图）。
2. **变量校验**：正文引用但未声明的变量 → 加载失败（`test_undeclared_variable_detected`）；已声明但正文未引用 → 只告警不阻断（`test_unused_declared_variable_warned_not_fatal`），本模板实测告警 0 个。
3. **15 分钟粒度可适配任意合法时长**：蓝图是标准排法。活动更长时把环节拆成多个 15 分钟时段（名称带 1/k 后缀），更短时把相邻环节合并成一段；行数恒等于 时长 ÷ 15，不会静默截断（`test_agenda_adapts_to_shorter_duration`、`test_agenda_adapts_to_longer_duration`）。
4. **条件块**：5 种活动类型用互斥的 `{% if event_type == ... %}` 分支，`event_type` 先由枚举校验兜住，不存在落空分支。
5. **缺失即「待确认」**：可选变量缺失不猜不补，正文写「待确认」，并在「待确认清单」逐条列出变量名；必填变量（时间、场地、容量等）缺失则拒绝渲染并报出变量名——宁可不出稿，也不产出不可执行的议程。
6. **不碰金额**：物料表只有「名称 / 数量 / 负责角色」三列，正文两处固定写入「不含价格」「不计算金额」；议程 / 分工 / 物料 / 宣传 / 风险五类表格再统一做金额正则扫描（`test_no_money_in_generated_tables`），客户原文里的金额字样只作引用、不换算不汇总。
7. **Markdown 结构安全**：客户自由文本经 `mdcell` / `mdline` 过滤器处理（竖线转义、换行压平），避免撑破表格或伪造章节标题（`test_markdown_injection_neutralized`）。

---

## 四、四条验收标准自检表

| # | 验收标准（工单原文） | 证据 | 复现命令 | 对应测试 |
|---|---|---|---|---|
| 1 | 模板通过加载器校验（无未声明变量，附运行输出） | 第二节「验证记录 1」：正文引用变量 20 个、**未声明变量 0 个**、12 个业务变量全部被引用 | `python scripts/render.py check` | `test_no_undeclared_vars`、`test_declared_vars_all_used` |
| 2 | 3 组渲染结果中均出现「不含价格」「不计算金额」的约束语句 | 五份 out（3 主 + 2 补）都含固定句式：`物料只列名称、数量与负责角色：**不含价格**；AI **不计算金额**` 与 `本方案**不含价格**，也**不计算金额**`，各出现「不含价格」3 次、「不计算金额」2 次 | `grep -c "不含价格" out/*.md` | `test_price_constraints_present`、`test_no_money_in_generated_tables` |
| 3 | 闭门会类型渲染结果包含保密与名单审核要求，沙龙类型不包含（文件比对） | 闭门会独有 12 行非表格文本（含独立章节「保密与名单审核」与「名单先行 / 保密要求 / 签到核验」三条要求）；沙龙独有 11 行中 5 行为破冰内容、其余为章节编号与待确认清单差异，`保密`、`名单审核` 出现次数均为 0 | 见「验证记录 3」的差异集合输出 | `test_closed_door_vs_salon_diff` |
| 4 | 设计说明列出每个输入变量的来源与缺失时的处理方式 | `docs/template-design.md` 第二节 12 行表：12 个变量全覆盖，必填行写「渲染失败」，可选行写「待确认」 | `python -m pytest tests/test_design_doc.py -v` | `test_every_variable_documented`、`test_required_and_optional_missing_policy_documented` |

> 交付物对照：**5 种活动类型的条件块说明 = `docs/template-design.md` 第四节**（触发条件 / 注入内容 / 五类差异对照表）；设计说明 = 同文件全文。

---

## 五、验证记录（真实输出，未做修饰）

### 1. 加载器校验

```text
$ python scripts/render.py check
[loader] 模板 prompts/ops/event_plan/v1.md
[loader] template_id=ops.event_plan.v1  feature_code=ops.event_plan  schema_id=ops.event_plan  version=1
[loader] 业务变量 12 个：
  - event_title            必填  default=（无）
  - event_type             必填  default=（无）  枚举=闭门会/沙龙/公开课/资源对接会/线上直播
  - goal                   必填  default=（无）  枚举=获客/会员活跃/资源对接/品牌曝光
  - target_audience        可选  default=（无）
  - expected_attendees     必填  default=（无）
  - start_at               必填  default=（无）
  - end_at                 必填  default=（无）
  - venue_name             必填  default=（无）
  - capacity               必填  default=（无）
  - speakers               可选  default=（无）
  - constraints            可选  default=（无）
  - past_stats             可选  default=（无）
[loader] 系统注入变量 8 个：duration_minutes, slot_count, agenda, staffing, materials, pending_fields, capacity_note, agenda_note
[loader] 正文引用变量 20 个，未声明变量 0 个 → PASS
[loader] 角色词表 5 个：主持、签到、嘉宾对接、宣传、场务，蓝图全部合规 → PASS
[loader] 已声明但正文未引用 0 个（告警，不阻断加载）
[loader] 议程蓝图：闭门会 12 段；沙龙 8 段；公开课 6 段；资源对接会 10 段；线上直播 4 段；每段 15 分钟 → PASS
[loader] 结论：PASS（未声明变量 0 个；已声明未引用 0 个；12 个业务变量全部在正文中被引用）
```

### 2. 五组样例的本地引擎实跑输出

```text
$ python scripts/render.py render-all
[render-all] 模板 ops.event_plan.v1，样例 5 组，输出目录 …/repo/out
[render-all] sample_01_closed_door      event_type=闭门会    chars=3497  elapsed=9.6ms  → out/sample_01_closed_door.md
[render-all] sample_02_salon            event_type=沙龙     chars=2716  elapsed=9.1ms  → out/sample_02_salon.md
[render-all] sample_03_resource_match   event_type=资源对接会  chars=2951  elapsed=9.2ms  → out/sample_03_resource_match.md
[render-all] sample_04_open_course      event_type=公开课    chars=2578  elapsed=9.3ms  → out/sample_04_open_course.md
[render-all] sample_05_online_live      event_type=线上直播   chars=2457  elapsed=9.8ms  → out/sample_05_online_live.md
[render-all] 完成：5 组渲染结果已写入 out/（均为虚构数据）

# 上述控制台输出已原样落盘到 out/render_log.txt（含执行时间与命令），作为「一次真实调用输出」的凭据。
```

五组输入（全虚构，见 `evals/ops/event_plan/samples/`；前 3 组为主样例，后 2 组为补充样例，用于覆盖全部 5 种活动类型）：

| 样例 | 类型 | 时长 | 人数 / 容量 | 刻意构造的边界 |
|---|---|---|---|---|
| sample_01_closed_door | 闭门会 | 180 分钟（12 段） | 28 / 40 | 全部 12 个变量均提供 |
| sample_02_salon | 沙龙 | 120 分钟（8 段） | 55 / 60 | 缺 `speakers`、`past_stats` → 待确认；人数接近容量上限 |
| sample_03_resource_match | 资源对接会 | 150 分钟（10 段） | 80 / 70 | 预计人数超容量 → 超员提示；缺 `constraints` → 待确认 |
| sample_04_open_course | 公开课 | 90 分钟（6 段） | 40 / 50 | 覆盖「公开课」条件块；缺 `past_stats` → 待确认 |
| sample_05_online_live | 线上直播 | 60 分钟（4 段） | 300 / 500 | 覆盖「线上直播」条件块；线上物料/分工不得出现胸牌、饮用水、场地布置 |

### 3. 闭门会 vs 沙龙 差异集合（验收标准 3 的直接证据）

```text
$ python scripts/compare_types.py
sample_01_closed_door 独有非表格行（12）:
  + # 2026 冬季会员企业闭门交流会（虚构） · 活动执行方案（闭门会）
  + ## 二、本类型侧重点：保密与名单审核
  + - **名单先行**：确认参会名单后才告知具体地址与议程细节，未通过审核者不告知场地。
  + - **保密要求**：现场禁止录音、录像与直播；涉及未公开的经营信息只在会场内口头交流，不进入会后公开版本。
  + - **嘉宾处理**：不接受公开宣传的嘉宾，其姓名与机构在对外物料中一律隐去。
  + - **签到核验**：签到环节按名单逐一核对身份，名单外人员由场务引导至等候区并联系活动负责人。
  + - **闭门会宣传限制**：不公开参会名单与场地门牌，宣传物料只写活动主题与主办方，不做现场直播与合影发布。
  + ## 八、保密与名单审核（闭门会专用）
  + ## 九、待确认清单
  + 无。12 个输入变量均已提供。
  + ## 十、复核与免责
  + - 议程按 15 分钟粒度展开，时段数与活动总时长严格对齐（12 段 × 15 分钟 = 180 分钟）。
sample_02_salon 独有非表格行（11）:
  - # 会员企业品牌沙龙（虚构） · 活动执行方案（沙龙）
  - ## 二、本类型侧重点：轻社交破冰
  - - **破冰先行**：开场用两个时段完成自我介绍与兴趣标签分组，降低陌生感。
  - - **座位安排**：按行业混排，避免同一企业集中就座形成小圈子。
  - - **氛围控制**：主持在每个环节结束做一次收束，打断连续推销式发言。
  - ## 八、待确认清单
  - 以下变量客户未提供，模板按约定写为「待确认」，未做任何推测或补写：
  - - `speakers`
  - - `past_stats`
  - ## 九、复核与免责
  - - 议程按 15 分钟粒度展开，时段数与活动总时长严格对齐（8 段 × 15 分钟 = 120 分钟）。

关键词出现次数:
  sample_01_closed_door: 不含价格=3  不计算金额=2  保密=3  名单审核=2
  sample_02_salon: 不含价格=3  不计算金额=2  保密=0  名单审核=0

[PASS] sample_01_closed_door 含保密与名单审核；sample_02_salon 两者均不出现
```

### 4. 议程粒度与结构实测（sample_01 闭门会摘录）

```text
| # | 时间 | 偏移 | 环节 | 目的 | 形式 | 负责角色 |
| 1 | 14:00–14:15 | T+0 | 签到与身份核验 | 确认到场者均在审核名单内 | 名单逐一核验、证件对照、发放胸牌 | 签到 |
| 2 | 14:15–14:30 | T+15 | 开场与规则说明 | 建立议题边界与信息不外传的共识 | 主持口述加一页规则幻灯片 | 主持 |
...
| 12 | 16:45–17:00 | T+165 | 机动与散场 | 处理延时与个别对接需求 | 弹性时段，场务引导离场 | 场务 |
```

`tests/test_render.py::test_agenda_is_15_minute_granularity` 逐行断言：行数 = 时长/15、每行起止相差 15 分钟、相邻时段首尾相接、无缺行无重叠。

### 5. 测试

```text
$ python -m pytest tests/ -q
........................................................................ [ 94%]
....                                                                     [100%]
76 passed in 0.58s
```

| 测试文件 | 覆盖 |
|---|---|
| `tests/test_loader.py` | 未声明变量为 0、12 个业务变量全被引用、必填无默认、角色词表、5 份蓝图；**8 个必填变量逐个验证缺失即报错、4 个可选变量逐个验证写「待确认」**；类型校验（bool / 字符串数字 / 浮点 / 空列表元素）、时区混用、仅日期、超长字符串、未声明变量报错、未引用变量告警、角色反例；**时长自适应（105 分钟合并为 7 段、240 分钟拆成 16 段）** |
| `tests/test_render.py` | **真实调用日志落盘校验**、两句金额约束的固定句式与精确次数、**五类生成表格的金额正则扫描**、15 分钟粒度逐行断言、角色词表、**议程人名扫描**、物料三列、**线上直播物料/分工差异**、宣传 T-14→T+1、风险 ≥3 条、容量三分支、分工推导公式、待确认清单与空列表一致性、**PII / 真实机构扫描**、**不编造实体**、**Markdown 注入防御**、复核队列声明、仓库内渲染结果与模板同步 |
| `tests/test_conditional.py` | 闭门会 vs 沙龙文件比对、5 种类型各自条件块生效且互不串台、**客户原文含「保密」也不生成保密章节（结构判定）**、各类议程行数与蓝图一致、闭门会物料必备项 |
| `tests/test_design_doc.py` | 12 个变量全覆盖、必填/可选缺失策略、8 个系统变量、5 个条件块、交付物清单；**文档里提到的每个测试函数名必须真实存在**（防止文档编测试名） |

---

## 六、已知边界（如实说明）

1. **真实模型调用未接入**：本单交付的是模板与渲染骨架，渲染走本地模板引擎（Jinja2），不调用任何模型网关，也不需要 API Key。接真实模型时，把渲染后的 Markdown 作为提示词的「输出格式样例」注入即可，替换点写在 `docs/template-design.md` 第一节。
2. **客户侧加载器未对接**：`scripts/render.py check` 是本仓库自带的加载器校验（变量声明 / 角色词表 / 蓝图时长）。如果客户已有统一加载器，按其接口把 front matter 映射过去即可，模板结构与变量名不需要改。
3. **议程蓝图是默认排法**：5 种类型的时段蓝图代表通用排法；实际时长不同时由渲染器自动拆分或合并时段（始终保持 15 分钟粒度），客户有特殊议程时改 `agenda_blueprints` 对应分支即可。
4. **样例全部虚构**：5 组输入的人名、企业、场地均带「（虚构）」标记，联系方式未出现，不含任何真实个人信息或企业信息。
5. **sample_03 是刻意超员**：80 人 / 容量 70 人，用于验证超员提示与预案分支，不是数据错误。sample_04 / sample_05 为补充样例，用于覆盖公开课与线上直播两类条件块，不影响「3 组主样例」的交付口径。
6. **议程时长必须能整除 15**：任意时长都会自适应（拆分或合并时段），但时长本身必须是 15 分钟的整数倍；100 分钟这类时长会拒绝渲染并提示，避免产生不闭合的议程。
7. **时间写法有约束**：必须包含时分（`2026-12-05T14:00:00`），且 `start_at` 与 `end_at` 必须同为「带时区」或「不带时区」；混用会拒绝渲染并提示原因。
8. **自由文本会做结构安全化**：客户输入里的竖线会被转义为 `\|`、换行压成空格，避免破坏 Markdown 表格或伪造章节标题；原样换行不保留。
9. **金额口径**：客户在 `target_audience` / `constraints` / `past_stats` 里写的金额字样会原样引用并在概览标注「金额口径」，模板不做换算、汇总或推荐；模板生成的议程 / 分工 / 物料 / 宣传 / 风险五类表格内禁止出现金额。

---

## 七、数据与保密

- 交付物不含客户名称，不出现任何真实个人信息或企业信息。
- 模板不引入任何向境外发送数据的第三方依赖；依赖仅 jinja2 / PyYAML / pytest，全部本地运行。
- 配置与密钥：本仓库不需要任何密钥；如后续接入模型网关，按平台约定只从环境变量读取。
