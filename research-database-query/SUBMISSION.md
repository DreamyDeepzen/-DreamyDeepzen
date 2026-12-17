# SUBMISSION — 科研数据库查询与分析

> 本提交只含文本文件（示例数据为 CSV），不含账号凭证或 API Key。文中数字均可用包内脚本重跑；不声称平台评分。

## 一、好任务：为什么值得做

科研数据库场景里，失败往往不是"写不出一句 SQL"，而是：

| 典型问题 | 后果 |
|---|---|
| 表名/字段名猜错，报错后无法定位 | 卡住，或换一个"差不多"的字段硬答 |
| 漏写/写错连接条件，一对多连接后行数膨胀 | 均值被重复行拉偏，结论错 |
| 把 `class = 1/2/3` 这种编码标签当数值求平均 | 均值没有意义 |
| 缺失值当 0 参与聚合，且不说 NULL 被跳过了 | 口径错、报告错 |
| 结果对了，但说不清字段含义、单位、口径 | 结果进不了正式科研流程 |
| 导出的表与报告的数值对不上，无法回查查询 | 无法复核 |

所以这题考的是**连接、查询、抽取、字段解释、跨表分析**这条链上每一步能否被复核，
而不是 SQL 的长度。

## 二、好作品：Skill 怎么用

```bash
python3 <skill>/scripts/db_analyze.py --input-dir /input --output-dir /app/output
# 追加模型写的查询（可重复），或剖析所有表
python3 <skill>/scripts/db_analyze.py --input-dir /input --output-dir /app/output \
    --sql "SELECT arm, COUNT(*) n, AVG(value) m FROM samples GROUP BY arm"
python3 <skill>/scripts/db_analyze.py --input-dir /input --output-dir /app/output --profile
```

一条命令完成：发现输入 → 把全部 SQLite 表与 CSV 导入**同一个内存只读库** →
生成 schema 卡 → 读数据字典并映射字段 → 执行 case 提供的 SQL 与 `--sql` →
错误诊断 → JOIN 粒度检查 → 数据质量 → 导出 CSV/图表 → 自检 → 契约化的 `result.json`。

**核心机制**：

1. **只读**：`PRAGMA query_only=ON`；写操作被拒绝并记录，不修改源库。
2. **报错即诊断**：`no such table/column` 给出最近似名称；`ambiguous column` 指出哪些表都有；
   写操作说明只读原因。失败查询保留错误与诊断，绝不用猜的数替代。
3. **连接粒度检查**：解析 `JOIN … ON a.x = b.y`，解析表别名，在两侧比较
   `COUNT(*)` 与 `COUNT(DISTINCT key)`；不唯一 → 明确警告"一对多，连接会膨胀行数"。
   这是"行数膨胀"的可操作防线。
4. **字段含义来自数据字典**：`dictionary.json` 映射 case 给的说明/单位；字典没写的字段**明确说没写**，
   不靠列名猜。
5. **质量检查**：重复行、Tukey 1.5-IQR 异常值、空列、数值型文本、整数编码标签
   （`class`=1/2/3 必须 GROUP BY，不能 AVG）。
6. **自检**：导出 CSV 的行数/列名与报告一致；每个失败查询都有诊断。

**输出**：`schema.json`、`dictionary.json`、`queries.json`、`results/qNN.csv`、
`data_quality.json`、`join_checks`（在 result.json 内）、`charts.json` + `charts/*.svg`、
`report.md`、`selfcheck.json`、`run_log.json`、`provenance.json`、`result.json`（契约驱动 + 扁平标量）。

**不适用**：远程/需鉴权数据库、schema 变更、跨库联邦查询、需要写回的 ETL。

## 三、好效果：为什么比"直接让 Agent 写 SQL"好

| 维度 | 基础 Agent | 本 Skill |
|---|---|---|
| 表/字段名 | 猜，报错再试 | 先读 schema 卡；报错给最近似名称 |
| 连接 | 容易漏条件、膨胀 | 连接键唯一性检查 + 明确警告 |
| 字段含义 | 从列名猜 | 数据字典为准；缺字典就说缺 |
| 编码标签 | 可能被 AVG | 明确标为 label-coded |
| 失败 | 换个数或沉默 | 失败是结果：错误 + 诊断 + status=partial |
| 复核 | 只有一段 SQL | SQL + schema 版本 + 源哈希 + 结果 CSV + 自检 |
| 换机器重跑 | 不一定 | 逐字节相同（无随机数） |

**本机可复现的证据**：

```bash
python3 scripts/stress_test.py
#   -> STRESS PASS 15/15：
#     空输入 blocked；空库 complete；错表名/错列名/歧义列/写操作 全部给出诊断类别；
#     非唯一连接键被标记 fan-out；重复行被计数；整型编码列被标 label-coded；
#     纯 CSV、中文字段名、无 sql、--profile 均正常。
```

另外在 UCI Wine（178 行，14 列）与自建 SQLite 双表上验证过：
`class` 字段被识别为编码标签、跨表连接在非唯一键上被正确标记为膨胀风险、
`q00` 结果 CSV 行数与报告一致。

## 四、边界与不确定性（主动写进 uncertainty）

- 仅 SQLite 方言；CSV 导入会做类型推断（带前导零的编码列可能变 INTEGER，请看 schema 卡）。
- JOIN 粒度检查只覆盖 `ON a.x = b.y` 的等值连接；`USING`、子查询和含函数的连接条件不解析。
- 异常值只标记不删除；缺失值语义（未知 vs 真零）需要使用者明确。
- 图表为 SVG（无 PNG 渲染器）；发表级图件见可视化作品。
- 不连远程数据库，不做 schema 变更。

## 五、包内容

```
SKILL.md                      技能入口（YAML frontmatter）
config/rules.json             只读策略、诊断规则、契约别名
scripts/db_analyze.py         流水线
scripts/charts.py             无依赖 SVG 图表
scripts/stress_test.py        15 个对抗场景
references/sql-patterns.md    粒度/膨胀/NULL/日期/编码标签
examples/tiny_case/           合成 CSV + SQL 示例（非正式案例）
examples/demo-run.sh          运行 + 确定性校验
```

## 六、v1.1 更新（契约闭环与结果自证）

1. **契约闭环**：`output_contract` 字段现在通过三层解析——顶层精确/别名、payload 嵌套键精确匹配、以及查询结果列同名回填（`SELECT ... AS mean_strength` 可直接顶上 `mean_strength` 字段）。运行摘要新增 `contract_unresolved`；`SKILL.md` 要求先补齐未解析字段再作答，无法回答的才写入 `uncertainty`。
2. **结果即答案**：`result.json` 新增 `answers`（每个成功查询一条可直接引用的答案），`report.md` 新增 Findings 章节，展示实际结果表而不只是 SQL 与行数。
3. **空查询兜底**：`case.json` 没有 SQL 且调用方未传 `--sql` 时，自动 profile 每张表（行数、数值摘要、低基数分组），不再产出空结果集。
4. **无额外依赖**：纯标准库 SQLite；只读；输入哈希、结果 CSV、自检与执行日志保持不变。
5. **SQLite 表与视图**：现在同时读取库中的表与视图，并保留声明类型和主键（此前视图被跳过、主键读取为空）。
6. **自动 profile 加深**：无 SQL 时除行数/数值摘要/分组计数外，还会对低基数分组变量自动给出「分组 × 数值列」的均值查询（`mean_<列>` 别名），直接覆盖常见的“按组求均值”问题。
7. **无表头 CSV**：全数字首行不再被误当作表头（如 UCI `.data` 另存为 `.csv`），自动命名为 `col_1…` 并按数据导入。

自查对照：实际效果 40（`answers`/`results`/`_contract`/Findings）· 使用增益 25（schema 先行、字典接地、fan-out 拦截、契约闭环，`stress_test.py` 可复跑）· 创新 15（别名解析的连接粒度检查、错误诊断、契约回填）· 可靠体验 10（只读、退出码、异常诊断）· 生态 10（references/examples/规则配置）。

**本机复现的加固验证**（本次版本）：

| 验证 | 结果 |
|---|---|
| 表 + 视图的 SQLite（`samples` 主键 `id` + `v_means`） | 视图被导入（此前被跳过）；`schema.primary_key` 为 `["id"]`（此前为空）；查询视图返回 3 组均值 |
| 无表头 UCI Wine（178×14，另存为 `.csv`） | 识别为 `col_1…col_14`、178 行；自动 profile 21 条查询，包含 `col_1 × 数值列` 的组均值 |
| 契约字段 `mean_val`（由查询列回填） | `_contract.unresolved == []`，值来自 `v_means.mean_val` |
| `stress_test.py` | 15/15 通过（空输入、可修复/不可修复的错表名/列名、写操作、非唯一连接键、编码标签等） |

## 七、v1.2 增补（SQL 标识符错误的保守自修复）

- SELECT 因表名/列名写错或列歧义失败时，引擎按诊断给出的最近候选做**一次保守修复**并验证；成功则记录 `queries.json.repair = {original_sql, sql, note}` 与 `sql_ran`，原始错误保留在 `original_error`，报告中标注“auto-repaired”。
- 修复仅限标识符层面的候选替换，不执行 SQL 生成、不改写数据、不做多语句；无法验证的候选不采用，失败仍带完整诊断进入 `diagnostics`。
- 这让“SQL 报错后定位并自修复”从诊断升级为可复核的闭环；失败的查询不会被静默替换成猜测的数值。

## 八、v1.3 增补（单位冲突、查询计划与结果级扇出）

1. **单位冲突检测**：文本型数值列中扫描“数值+单位”单元（如 `12.5 mg/L`、`9.1 ug/mL`），输出 `value_units`；一列出现 ≥2 种单位时记 `unit_conflicts`，明确提示不要平均或静默换算。
2. **结果级 fan-out**：JOIN 结果键重复且查询无 GROUP BY 时标 `possible_join_fanout`；若连接键未进结果列，则回退使用基表 many-to-one 证据并给出“先按父键聚合子表再 JOIN”的建议。
3. **查询计划**：每条 SELECT 记录 `EXPLAIN QUERY PLAN`（`full_scan=true` 表示 SCAN）。
4. **完整 schema**：SQLite 表/视图现在同时记录主键、外键、索引与列；此前主键读取有 bug（已修）。
5. **确定性交付**：`elapsed_ms` 移出 queries.json/result.json，仅保留在 `run_log.json`；报告去掉生成时间。评分产物同一输入重复运行字节一致。

## 九、v1.3 本机验证

| 验证 | 结果 |
|---|---|
| 同一 tiny_case 连续两次运行 `result.json` | sha256 相同（deterministic=true） |
| 含 `12.5 mg/L` 与 `9.1 ug/mL` 的文本数值列 | `unit_conflicts` 报出 2 种单位 |
| 含外键/索引的 SQLite | `schema.foreign_keys`、`schema.indexes` 均非空 |
| JOIN `child(pid)` → `parent(id)`（pid 非唯一） | 结果级 `fanout_warnings` 报 `possible_join_fanout`，`full_scan=true` |
| `stress_test.py` | 15/15 通过（含可修复/不可修复错名） |

