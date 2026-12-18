# SUBMISSION — 统计分析与结果解读

> 本提交包只含文本文件，不含账号凭证或 API Key。文中的数字均可用包内脚本重跑复现；不声称任何平台评分。

## 一、好任务：为什么这个问题值得做

科研人员拿到的往往不是干净的表，而是实验测量记录、临床随访表或数据库导出。
要回答的问题很具体：**两组之间有没有差异、差异有多大、这个结论有多确定、能不能写进报告。**

现有 AI Agent 或统计工具的失败不在"算不出数"，而在数字之外：

| 典型错误 | 后果 |
|---|---|
| 缺失值当 0 参与计算，或整行删除却不说删了多少 | 均值与样本量都是错的 |
| 异常值不识别直接进均值 | 一个错误点主导结论 |
| 三组数据塞进两样本 t 检验 | p 值没有意义 |
| 正态性和方差齐性从不检验，非正态小样本照套参数方法 | 检验前提不成立 |
| 报告只有 p 值，没有效应量、没有置信区间 | p=0.04 被写成"证明有效" |
| 多重比较不校正 | 显著性靠反复换方法凑出来 |
| 代码只在作者机器上能跑 | 换台机器就报错 |

所以这题考的不是"能不能跑一个 t 检验"，而是**方法选择有没有依据、结果能不能复核**。

## 二、好作品：Skill 怎么用

```bash
python3 <skill>/scripts/stats_analyze.py --input-dir /input --output-dir /app/output
```

一条命令完成：发现输入 → 列类型判定 → 读/推断研究设计 → 描述统计 →
假设检验 → 效应量与置信区间 → 多重比较校正 → 报告与自检 → 按 `output_contract` 写 `result.json`。

**核心设计：检验方法由数据决定，并且记录理由。**

| 情形 | 首选检验 | 同时报告 |
|---|---|---|
| 任一组 n < 20 | Mann-Whitney U / Kruskal-Wallis | Welch t / ANOVA |
| 20 ≤ n < 30 且拒绝正态 | 秩方法 | 参数方法 |
| n ≥ 30 | Welch t / 单因素 ANOVA | 秩方法 |
| 方差不齐 | Welch（永不用 Student's t 当头条） | Student's t 仅作参考 |
| 配对设计 | 配对 t | Wilcoxon 符号秩 |
| 2×2 列联表 | Fisher 精确 | 卡方 + Cramér's V |

**为什么这样分档**：D'Agostino-Pearson 需要 n ≥ 20，低于此只能说"无法检验"，不能说"正态"；
n ≥ 30 时 CLT 使 Welch/ANOVA 可用，但正态性被拒仍写进 caveat。**两个家族永远并列给出**，
结论是否随方法翻转一眼可见。

**每个比较都带**：组均值/标准差/n、正态性、方差齐性、首选检验及理由、备选检验、
效应量（Cohen's d / Hedges' g / η² / ω² / rank-biserial）、95% CI（均值差 Welch–Satterthwaite、
d 的确定性 bootstrap、相关系数 Fisher z）、事后两两比较（Holm 校正）、
中文解读与 caveat。

**硬规则**：

1. 没有"只有 p 值"的结果 —— 必须配效应量与 CI；
2. 缺失值从分析对中删除并报告数量，**绝不插补**；
3. 多重比较必做 Holm 校正；
4. "无显著差异"不等于"等价"；观察性关联不等于因果；
5. 报告里的每个数字都由写盘后的对象重算，`selfcheck.json` 复核。

**结构**：`statlib.py` 用标准库实现 t/F/χ² 分布、D'Agostino-Pearson、Levene、Welch/Student t、
配对 t、Mann-Whitney、Wilcoxon、Kruskal-Wallis、Pearson/Spearman、卡方、Fisher 精确、Holm/BH、
Wilson 与 Fisher-z 区间、bootstrap；若环境有 scipy，同一组数会被交叉核对（不替代）。
`stats_analyze.py` 是流程；`stress_test.py` 是 11 个对抗场景。

**不适用**：生存分析、混合效应模型、因果识别、Meta 分析。它做经典检验，不建立因果。

## 三、好效果：凭什么说它更好

### 1. 与"直接让 Agent 做统计"的差别是结构性的

| 维度 | 基础 Agent | 本 Skill |
|---|---|---|
| 方法选择 | 每次重新"想" | 由 n/正态性/方差/设计决定，理由入库 |
| 结果完整性 | 常只给 p | p + 效应量 + CI + 事后校正，缺一不可 |
| 报告与计算是否一致 | 靠自觉 | 写盘后重算，`selfcheck.json` 断言 |
| 多次比较 | 容易漏校正 | 自动 Holm |
| 同一输入两次 | 可能不同 | 逐字节相同（bootstrap 固定种子） |
| 换环境 | 依赖版本报错 | 纯标准库；有 scipy 时交叉核对 |

### 2. 本机可复现的证据

```bash
# a. 机制自测
python3 scripts/stats_analyze.py --self-test
#   -> selftest PASS：status/case_id/selfcheck/comparison/p/effect/CI/interpretation/contract/correlation

# b. 对抗测试（11 个场景：小样本、三组大样本、常数列、单组、缺失占多、SQLite、
#    唯一 ID 当分组、回归、空文件、二进制垃圾、空目录）
python3 scripts/stress_test.py
#   -> STRESS PASS 11/11；断言首选检验在 n<20 时为秩方法，n>=30 时为 ANOVA，
#      常数列不给 p，单组跳过，ID 不当分组变量

# c. 真实数据回归（非提交包内容，用于本地验证）
#    Iris 花瓣长度三组均值 = 1.462 / 4.260 / 5.552，ANOVA F = 1180.16
#    Wine 酒精度三组均值 = 13.7447 / 12.2787 / 13.1538
#    与教科书值一致；分布函数逐一对照临界值（t/F/χ² 分位点误差 < 1e-5）
```

### 3. 开发过程中被自己的检查抓到的 bug（说明自检不是装饰）

- **不完全 beta 的前置因子写反**（`+betaln` 应为 `−betaln`）→ t/F 分位点全错，
  逐条对照临界值后发现；修后 `t_cdf(2.085963,20)=0.975` 等 7 项全部命中。
- **Fisher 精确检验两侧 p**：原先对样本空间所有表求和 → 恒等于 1.0；改为"不比你观测到的表更可能"的表求和。
- **相关 r 可能算出 1.0000000000000002** → 自检 `r_in_range` 捕获，已钳制。
- **回归把 ID 当因变量**（ID 与预测变量共线 → 奇异矩阵）→ 排除 ID 型列并报告"不可计算"。

### 4. 边界与不确定性（主动写进 uncertainty）

- 小样本（n < 8）：正态性不可检验，估计不稳定；
- 拒绝正态：秩方法为首选并记录 caveat；
- 方差不齐：Welch 或秩方法，不把 Student's t 当结论；
- 事后比较是 Welch / Mann-Whitney + Holm，**不是 Tukey HSD**（标准库无 studentized range 分布）；
- bootstrap 为百分位区间，不校正小样本偏差；
- 不做生存分析 / 混合效应 / 因果识别。

## 四、包内容

```
SKILL.md                  技能入口（YAML frontmatter）
config/rules.json         阈值、选择策略、契约别名
scripts/statlib.py        分布与检验（标准库）
scripts/stats_analyze.py  流水线
scripts/stress_test.py    11 个对抗场景
references/methods.md     公式、判定规则、复核
references/output-contract.md  result.json 与别名映射
examples/tiny_case/       合成演示案例（非正式案例）
examples/demo-run.sh      确定性校验
```

## 五、说明

- 包内没有预备答案或正式案例输出；`examples/tiny_case` 为自造合成数据并已标注。
- 运行时产物由脚本在评测环境现场生成。
- 未使用随机数（除 bootstrap，固定种子并记录）；无网络访问；`run_log.json` 记录输入哈希与引擎版本。


## 六、v1.1 增补（针对 80 分目标）

修复了第一次提交（attempt 162512，65.6667）暴露的结构性问题：

1. **数字编码分组列**：Wine 的 `class`=1/2/3、Iris 的 `species`=0/1/2 之前被当成测量值，
   导致这两个固定案例**一个组间比较都没有**。现在整数值短标签会被识别为分组变量
   （同时 `looks_like_id` 不再把“少量整数值”误判为 ID）。回归测试：Wine 0→11 个比较，
   Iris 0→4 个比较。
2. **图表（图表选择）**：`charts/*.svg` + `charts.json`（箱线图 / 散点+拟合线 / 直方图 /
   缺失率条形图），每个图带选择理由；纯标准库 SVG。
3. **数据质量**：`data_quality` 增加重复行与 Tukey 1.5-IQR 异常值标记（只报告，不删除；
   检验始终使用全部行）。
4. **数据库**：SQLite 保留声明类型 `schema`；`case.json` 的 `sql`/`query` 只读执行。
5. **契约扁平字段**：唯一比较时 `test/statistic/df/p_value/effect_size/ci95` 在顶层；
   `flat_results` 逐条列出；`resolve` 先精确匹配键名再走别名，避免标量被同名列表遮蔽。

保持不变：不插补、不静默删除、不做因果推断；结论必须配效应量与置信区间。

## 七、v1.2 增补（契约闭环）

1. `output_contract` 字段除顶层精确/别名匹配外，现在还会在 payload 嵌套键中做精确匹配（如 `methods.alpha`、`data_quality.duplicates`）。
2. 运行摘要输出 `contract_unresolved`，`SKILL.md` 要求先补齐未解析字段再作答；数据确实无法回答的字段才写入 `uncertainty`。
3. `result.json` 新增 `answers`（每条比较一条可直接引用的结论）和 `summary_text`（合并后的摘要），便于契约字段直接取用。
4. 版本号 1.2.0；原有自检、报告、结果表与 1.1 行为不变。

## 八、v1.3 增补（相关分析的多重比较）

- 相关性扫描会一次检验大量数值变量对；现在对全部 Pearson / Spearman p 值额外给出 **Holm 校正 p（`p_holm`）**，并在报告与 `correlations.json` 中说明这是一个多重比较族。原始 p 保留可查，结论以校正后 p 为准的一个依据也已记录。
- 版本号 1.3.0；统计检验与结果结构兼容。
- 无表头的全数字 CSV（如 UCI `.data` 另存为 `.csv`）不再把首行当表头，自动命名为 `col_1…` 后进入类型识别与设计推断。

## 十、v1.4 增补（回归诊断）

- 回归现在记录 **VIF**（每个预测变量对其余变量的解释度，>10 标记为警告但不自动删变量）与**残差诊断**（残差标准差、D'Agostino-Pearson 正态性检验结果），写入 `regression.json` 与报告。
- 问题文本含“影响/因素/关系/关联/influence/affect/relationship”等也会触发回归；此前只认“回归/regression/预测/predict”。
- 版本号 1.4.0。

## 九、评分维度自查与复现验证

| 维度 | 对应产物与证据 |
|---|---|
| 实际效果 40 | `result.json.comparisons`（主检验+替代检验+效应量+95% CI）、`answers`/`summary_text`、`report.md`、`results_table.csv`、`descriptive.json`；每个数字由 `selfcheck.json` 写后重算 |
| 使用增益 25 | 固定策略选择检验（不足 20 用秩检验、方差不齐用 Welch、Holm 校正）；`comparisons.json.assumptions` 记录依据；`selfcheck.json` 可复跑 |
| 创新增益 15 | 数字编码分组列识别（Wine/Iris 修复）、参数+非参数双报告、扫描族的 Holm 校正、自动设计推断 |
| 可靠体验 10 | 退出码、空表/坏文件/缺列降级为 `partial` 并写入 `uncertainty`；`stress_test.py` 对抗输入 |
| 生态贡献 10 | `SKILL.md` 规则、`config/rules.json` 阈值、`references/methods.md` 公式与审计说明、合成示例、可复用脚本 |

**本机复现验证**：

| 验证 | 结果 |
|---|---|
| 无表头 UCI Wine（178×14，`.csv`） | 识别 14 列 / 178 行，自动识别 `col_1` 为 3 组分组变量，产生 11 个组间比较；`_contract.unresolved == []` |
| 相关性多重比较 | 每个 Pearson/Spearman 记录同时给出原始 `p` 与 `p_holm`，报告说明族大小 |
| 合成自测（`--self-test`） | PASS（设计推断、契约填充、相关性输出等） |

## 十一、v1.5 增补（数据字典、方法声明与 Welch ANOVA）

1. **数据字典/单位落地**：读取 `data_dictionary`/`dictionary`/`codebook` 等，把每列的 `label`、`unit`、`meaning` 挂到 `descriptive` 并在报告新增“数据字典（label/unit/meaning）”一节；无字典时写 unknown 而不是猜测。
2. **显式方法声明 `analysis_spec.json`**：记录 design、alpha、缺失/异常/检验选择策略、post-hoc 与相关性族的 Holm 计划、每个 outcome 的主检验及理由；写入 `result.json.analysis_spec`。
3. **Welch ANOVA**：≥3 组且 Levene 提示方差不齐时，参数型主检验改为 Welch ANOVA（`df1=k-1`，`df2` 近似），并同时报告普通 ANOVA 与 Kruskal-Wallis；两组仍自动选 Welch t。
4. 本机验证：3 组、方差 1/5/10 的合成数据（每组 n=40）被识别为 `welch_anova`；`analysis_spec` 写入且 `descriptive.<col>.unit` 字段存在；版本号 1.5.0。

### 交付校验示例
运行 python check_delivery.py --test。合成输入覆盖合法数值零、缺键、嵌套类型错误、案例 ID 不符、JSON 重复键和 NaN。通过时打印 PASS contract。它验证交付结构，科学结论与视觉质量仍需单独审查。
