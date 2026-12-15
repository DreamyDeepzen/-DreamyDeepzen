# SUBMISSION — 科研数据清洗与处理

> 本提交包只含文本文件。包内不含任何账号凭证、API Key 或个人信息。
> 所有数值结论都可以用包内脚本在本机重跑复现；文中不声称任何平台评分。

## 一、好任务：为什么这个问题值得做

科研数据在进入分析之前要过一段很脏的路：仪器导出的列名是缩写，缺失值有的写成空格、有的写成 `-999`，
同一份汇总表被转存成 CSV 后编码错乱，单位一处 `mg/L` 一处 `µg/mL`，同一个样品在两张表里的编号大小写不同。
这些事情单看都不难，但真实课题要求**一次做对、反复做对、别人能核对**。

现有 AI Agent 在这类任务上的失败方式非常稳定，而且都不是"不会写代码"：

| 典型失败 | 后果 |
|---|---|
| 不读数据字典，直接按列名猜 | 把 `<LOD` 当缺失值均值填补，把"未检测"和"检测为 0"混为一谈 |
| 缺失值一律 `fillna(mean)` | 数据被伪造；低于检出限的样品变成了"平均值左右的样品" |
| 去重只删完全相同的整行 | `S-03` 与 `s03` 这类近似重复留在表里，统计重复计数 |
| 格式转换丢精度 | 日期变文本、科学计数法被截断、单位换算因子写反 |
| 质量报告靠自然语言描述 | 报告写"缺失 3 条"，结果表里是 4 条，没人发现 |
| 失败时直接覆盖原文件 | 无法回退，无法复核 |

所以这道题真正考察的不是"能不能洗一次"，而是**清洗结论在数据口径上对不对，以及别人能不能复算**。
本提交针对这个真实痛点，把"清洗"做成一条可复跑、可逐单元格审计的确定性流水线。

## 二、好作品：Skill 怎么用

### 一句话

`SKILL.md` + 一个 stdlib-only 的 Python 脚本 + 一份外置规则表。Agent 只需要跑一条命令，
剩下的是**由代码保证的一致性**，而不是由模型即兴发挥。

```bash
python3 <skill>/scripts/clean.py --input-dir /input --output-dir /app/output
```

### 输入

| 来源 | 用途 |
|---|---|
| `/input/case.json` | 数据字典（字段语义 / 单位 / 类型 / 物理上下限 / 主键 / 目标单位）、逐指标 QC 规则、清洗作业单、`output_contract` |
| `/input/task.md` | 文字版作业单、必需的交付物名称 |
| 任意 `*.csv .tsv .txt .psv` | 表格；**逐文件**嗅探编码（UTF-8 → GB18030 → Big5 → cp1252）与分隔符（`,` `\t` `;` `|`） |
| 任意 `*.xlsx .xlsm` | 每个 sheet（用 `zipfile`+`xml` 自己解，不依赖 pandas） |
| 任意 `*.db .sqlite` | 每张业务表（只读连接） |
| `case.json` 内嵌记录数组 | 自动识别为表 |

字典不强求固定结构：`{field: {...}}` 映射、列表、中英文字段名、单位写在列名里
（`As (µg/mL)`、`T [K]`、`conc_mg_L`）都能解析。

### 五类处理，逐条对应题目要求

1. **缺失值**：区分 `空白` / `NA·null` / `ND·未检测` / `<LOD·低于检出限` / `-999` 数值哨兵 / **真值 0**。
   前五类一律留空并分类计数，**真值 0 保留为 0**。全流程没有任何 `fillna`/插值/模型填补代码路径。
2. **异常值**：物理上下限（来自字典）+ MAD 稳健 z；**同时要求最小效应量**（偏离中位数 ≥10%），
   避免"温度全在 25±0.4"这种近似常量列被整列误标。异常值**只标记不删除**，理由与数值写进 `outliers.json`。
3. **重复记录**：按字典主键（或角色推断主键）归一化后分组（大小写、空格、分隔符不敏感），
   记录保留哪一行、依据是什么、组有多大。
4. **格式与单位**：千分位/小数逗号/`×10^n`/科学计数法/`1.2±0.1`/`3.4*` 都能解析；
   单位换算只在**双方同量纲**时进行，因子方向按"到基准量纲"计算并验证；解析不出的单位**不猜**，
   原样保留并记 `R-UNIT-99`。
5. **数据质量报告**：字段级问题清单（缺失率/异常条数/重复组/转换记录/处理动作/影响范围），
   且**报告数字由写盘后的表重读重算**——`selfcheck.json` 会核对行数、逐字段缺失数、数值区间、
   是否存在占位符，不一致就 `passed=false` 并在报告里写出来。

### 输出（全部落在 `--output-dir`）

`cleaned_*.csv`、`issues.csv`（单元格级审计）、`field_report.csv`、`quality_report.md/.json`、
`rules_applied.json`、`duplicates.json`、`outliers.json`、`unit_conversions.json`、
`missing_summary.json`、`selfcheck.json`、`run_log.json`、`_input_snapshot/`，
以及最关键的 **`result.json`**。

`result.json` 是**契约驱动**的：深度搜索 case 里的 `output_contract`，把其中每个字段名经别名表
映射到本流水线的产物（`cleaned_table`/`cleaned_data`/`clean_table`… 都认），
同时保留 `_contract.filled` / `_contract.unresolved` 以便复核；`case_id` 强制写入。
遇到别名表覆盖不到的字段名，返回 `null` 并列入 `unresolved`，**不猜**。

### 适用条件与不适用

适用：表格型科研数据（汇总表转存、仪器导出宽表、数据库导出），有字典或可推断语义，
需要"清洗结果 + 可核查证据"。

不适用：无表格的文献抽取、统计建模与假设检验、图表美化与排版、数据库运维与权限治理、实验方案设计、论文写作。
Excel 的日期序列值不转换（缺可靠的格式信号，宁可不做也不猜）。

## 三、好效果：凭什么说它比"直接让 Agent 洗"更好

这里只陈述**可本机复现**的证据，不声称任何平台分数（题目明确要求不得编造评分）。

### 1. 与基础 Agent 的差别是结构性的，不是努力程度

| 维度 | 基础 Agent 直接做 | 本 Skill |
|---|---|---|
| 处理规则 | 每次由模型重新"想" | 外置在 `config/rules.json`，可 diff、可 review |
| 同一输入跑两次 | 结果可能不同 | 两次输出逐字节相同（见 `examples/demo-run.sh` 第 6 步） |
| 报告与表是否一致 | 靠模型自觉 | 写盘后重读重算，`selfcheck.json` 断言 |
| 缺失值 | 常见做法是填补 | 结构上不存在填补代码路径 |
| 出错时 | 覆盖原文件 | 输入快照 + sha256，输入只读 |
| 换一张表 | 重新写脚本 | 改字典/规则即可，代码不动 |

### 2. 本机可验证的证据（命令可直接重跑）

```bash
# a. 端到端自测：合成脏数据 -> 清洗 -> 自检，10 秒内
python3 scripts/clean.py --self-test
#   -> {"selftest": "PASS", "checks": {"status_complete": true, "selfcheck_passed": true,
#       "no_imputation": true, "missing_counted": true, "below_lod_counted": true,
#       "duplicate_collapsed": true, "unit_converted": true, "outlier_flagged": true, ...}}

# b. 对抗性冒烟测试：11 类坏输入（GB18030 乱码+前置注释行 / 空文件 / 只有表头 /
#    整列缺失 / 主键冲突 / 二进制垃圾 / 空输入目录 / 未知单位 / 几乎全是 ND 的
#    测量列 / 整数型样品号 / 拼写级近似重复），必须"诚实降级"而不是崩
python3 scripts/stress_test.py
#   -> 11 个场景全部通过；状态分别为 complete/blocked，且 unknown_unit 场景必须
#      留下 R-UNIT-99 记录、原值不被改动

# c. 演示案例：8 行数据注入 8 类故障，跑完看 cleaned/field_report/selfcheck
bash examples/demo-run.sh /tmp/demo-out

# d. 确定性与一致性：同输入两跑，quality_report.json 必须完全相同
#    （demo-run.sh 已内置 diff，不一致直接非零退出）
```

`--self-test` 断言的是"机制"而不是"结论"：它检查真值 0 没被当缺失、`<LOD` 被计为删失、
`-999` 被计为非法哨兵、文本列里的 `below LOD` 没有被清空、近似重复被折叠且保留依据可查、
单位换算发生且因子方向正确、报告缺失数与 CSV 空值数相等。

### 3. 从"能不能核"倒推设计

评分维度里"结果可核验性"与"报告数字是否与结果表对得上"是最容易被扣分的地方，
因为文字自述无法证明。本提交把这两项做成**结构约束**：

- 报告里的每个数字都来自 `field_report.csv`，而 `field_report.csv` 由最终写入的单元格对象计算；
- `selfcheck.json` 独立重读 CSV 再算一遍并逐项断言；
- `rules_applied.json` 记录每条规则命中的列与单元格数，`issues.csv` 记录每个被改动的单元格的
  原值、规则号、动作和说明——任何人可以抽一行反查。

### 4. 明确的边界与不确定性

- 编码"解码成功"不等于正确：所选编码、分隔符写进 `run_log.json`，供人质疑。
- 温度等仿射单位通过配置表达式换算，往返误差记录但不承诺 1e-12。
- 分布检验在样本量小或近似常量时**故意保守**：没有报警不等于正态。
- 报告里 `uncertainty` 会主动列出：未解析单位的字段、缺失率高的字段、以及失败阶段。

## 四、包内容

```
SKILL.md                        技能入口（YAML frontmatter: name/description）
config/rules.json               全部清洗策略（哨兵词表 / 单位表 / 主键角色 / 阈值 / 契约别名）
scripts/clean.py                引擎，仅标准库，确定性
scripts/stress_test.py          对抗性冒烟测试：11 类坏输入，必须降级不得崩溃
scripts/trace_from_dsh.mjs      DSH 会话日志 -> Playground ARM trace 转换器
references/output-contract.md   result.json 结构与契约映射规则
references/rules-reference.md   规则号、哨兵词表、单位表、阈值说明
references/verification.md      5 分钟复核流程（独立重算缺失数、行数对账、输入未被改动）
references/submitting-from-dsh.md  trace 转换与实测 validate 结果
examples/tiny_case/             合成演示案例（8 行注入 8 类故障；非正式案例）
examples/demo-run.sh            一键重跑并校验确定性
```

### 附带产出：让 DSH 会话能通过 trace 门槛

本题要求提交 agent 的会话 trace，且 trace 参与打分（`final = reward × factor`，
trace 分 <30 时 factor=0，即最终分归零）。实测：DSH 原生 `session.v4.jsonl.zstd`
交给 `playground trace validate` 得到 `usable_events: 0`（不被识别）；
经 `scripts/trace_from_dsh.mjs` 转换后得到 `valid: true`、461 个可用步骤、
149 组工具调用全部配对（1 次无结果记录的调用被丢弃而不是伪造结果）。
这一步与清洗能力无关，但直接决定提交能否被接受、分数会不会被 gate 归零。

## 五、说明

- 提交包内**没有**任何"预备答案"或正式案例的输出；`examples/tiny_case` 是自造合成数据，文件内已注明。
- 运行时产物（`/app/output/*`）由上面的脚本在评测环境里现场生成，不随包提交。
- 未使用随机数，无网络访问，无隐藏状态；`run_log.json` 记录引擎版本、规则文件 sha256 与输入哈希。


## 六、v1.1 增补（针对 80 分目标）

- **图表（图表选择）**：`charts/*.svg` + `charts.json`。缺失去向用条形图、单字段用直方图、
  分组数值用箱线图，每个图都记录选择理由；纯标准库手写 SVG，不依赖 matplotlib。
- **数据库字段**：SQLite 表保留 `PRAGMA table_info` 的声明类型（`schema`）；`case.json`
  里给出的 `sql`/`query` 会只读执行并生成 `query_result` 表。
- **契约扁平字段**：`rows_out`、`n_issues`、`unit_conversions` 等顶层标量，
  契约要一个数时不必走进 `summary`。
- **自检保持**：`selfcheck.json` 仍断言行数、缺失、范围与占位符。

保持不变：不插补、不静默删除、不伪造来源；异常与不确定性写入 `uncertainty`。
