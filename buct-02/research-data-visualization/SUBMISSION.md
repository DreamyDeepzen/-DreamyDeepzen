# SUBMISSION — 科研数据可视化

> 本提交只含文本文件，不含账号凭证或 API Key。文中数字均可用包内脚本重跑；不声称平台评分。

## 一、好任务：为什么值得做

科研数据可视化不是"画张图"，而是一条从原始数据表到可投稿图件的链条。链条上任何一环出错，图看起来仍然"漂亮"，但结论可能已经被改变：

| 典型错误 | 后果 |
|---|---|
| 把无序分类比较画成饼图、把时间序列画成并列柱 | 图型与数据类型不匹配，误导读图 |
| 柱状图截断基线、对数轴当线性轴 | 夸大概率差、隐藏非线性 |
| 配色在灰度打印或色觉障碍读者眼中不可区分 | 图在正式场景读不出来 |
| 没有单位、图例、误差线定义 | 读者无法知道误差线是 SD、SEM 还是 95% CI |
| 只有"建议用柱状图"，没有代码和图注 | 不能复跑，不能核对 |
| 清洗与统计口径没记录 | 换一台机器重跑得到另一张图 |

所以这题考的是：**图上的每个视觉元素是否与源数据一一对应、交付的图能否不经二次修补直接进入报告、从数据到成图的过程能否被他人按记录重跑。**

## 二、好作品：Skill 怎么用

```bash
python3 <skill>/scripts/viz_engine.py --input-dir /input --output-dir /app/output
```

一条命令完成：发现输入（CSV/TSV/XLSX/SQLite）→ 列类型判定 → 设计/分组推断 →
**按数据形状与问题选图** → 渲染（matplotlib 时 PNG 300 dpi + SVG；无则纯 SVG）→
补全标注（轴标目+单位、图例、n、误差线定义、总体检验 p、面板字母）→ 图注 →
灰度/色觉检查 → 自检 → 契约化 `result.json`。

**选图规则**（写入 `figures.json` 的 `reason` 与 `rejected_alternatives`）：

| 数据形状 | 图型 | 为什么不用别的 |
|---|---|---|
| 数值 × 2–6 组，问**均值** | 均值柱 + 95% CI 误差线 | 箱线图看不到均值比较；饼图对数值无意义 |
| 数值 × 组，问**分布** | 箱线图（四分位、1.5×IQR、均值菱形、散点） | 均值柱丢掉了分布与异常值 |
| 时间 × 数值 | 折线 | 并列柱破坏时间顺序 |
| 数值 × 数值 | 散点 + 最小二乘参考线 | 连续变量分箱是任意的 |
| 单个数值 | 直方图 | 饼图对连续变量无意义 |
| 分类计数 | 条形图（**不用饼图**） | 角度难以比较 |

**编码与可读性**：

- 调色板取自 Okabe-Ito（色觉障碍安全），但**按亮度间隔筛选**（至少 0.06）：
  Okabe-Ito 里橙色 #E69F00 与天蓝 #56B4E9 的亮度差只有 0.011，灰度下会坍缩；
  箱线图还交替加 `//` 阴影作为灰度第二线索。
- 误差线含义写明（柱：均值 95% CI，t 区间；箱：1.5×IQR 须线）；图注里重复一遍。
- 单位来自 case 的数据字典；字典没写时图注明确说"unit not given"，**不编造单位**。
- 面板字母 (a)(b)(c)(d)；单栏 3.5 in / 双栏 7.0 in；最小字号 7.5 pt。

**输出**：`figures/*.png|svg`、`figures.json`（图型、理由、被否方案、面板、n、统计量、图注、
dpi、宽度、渲染器）、`captions.md`、`charts.json`、`data_quality.json`、`selfcheck.json`、
`provenance.json`、`run_log.json`、`result.json`（契约驱动 + 别名）。

**不适用**：图像后期修饰、示意图绘制、幻灯片排版；统计检验的完整报告见「统计分析与结果解读」作品。

## 三、好效果：为什么比"直接让 Agent 画图"好

| 维度 | 基础 Agent | 本 Skill |
|---|---|---|
| 选图 | 每次现想，可能用饼图比数值 | 由数据类型与问题决定，记录理由与被否方案 |
| 标注 | 常缺单位/误差线定义 | 轴标目+单位、n、误差线定义、检验 p、面板字母、图注 |
| 配色 | 默认调色板可能灰度下不可分 | Okabe-Ito + 亮度筛选 + 阴影第二线索，并给出亮度差 |
| 导出 | 可能低分辨率、尺寸随意 | PNG 300 dpi + SVG；单/双栏宽度；dpi 校验 |
| 缺失/异常 | 直接画，不说 | 每图丢弃行数计数；异常值只标记不删除 |
| 复核 | 只有一张图 | 图 + 图注 + 图型理由 + 数据哈希 + 自检 |
| 换机器重跑 | 可能不同 | 逐字节相同（无随机数） |

**本机可复现的证据**：

```bash
python3 scripts/viz_engine.py --self-test
#   -> PASS：status/图件/图注/选图理由/自检/契约/配色检查
python3 scripts/stress_test.py
#   -> STRESS PASS 11/11：
#      空输入 blocked；单数值→直方图；均值比较→bar_mean_ci；分布→box；
#      双数值→scatter；分类计数→bar_counts；中文字段；缺失值；常数列；
#      纯文本 partial；SQLite 输入
```

**开发过程中被自检抓到并修掉的问题**：

1. **Okabe-Ito 灰度亮度差 0.011**（橙 vs 天蓝）——自检 `palette_greyscale_gap` 失败，
   改为按亮度间隔选色（≥0.06）并给箱线图加阴影第二线索。
2. **无 matplotlib 时崩溃**（`plt.subplots` 在无 matplotlib 环境不可用）——
   加了纯标准库 SVG 回退渲染器，同一套选图规则下输出矢量图。
3. 早期版本自检把"无 PNG"当失败——回退路径改为校验 SVG 矢量导出，并明确记录限制。

## 四、边界与不确定性（主动写进 uncertainty）

- PNG 位图需要 matplotlib；缺失时只有矢量 SVG（`export.formats` 与 `run_log.matplotlib` 明示）。
- 中文在 PNG 中需要渲染器有中文字体，缺失时给出 warning（不静默出方块）。
- 散点图的直线只是最小二乘参考线，**不是因果**。
- 异常值只标记不删除；缺失值按图丢弃并计数。
- 不做图像后期处理、示意图、幻灯片排版。

## 四点五、评分维度自查与复现验证

| 维度 | 对应产物与证据 |
|---|---|
| 实际效果 40 | 每图 PNG@300dpi + SVG（matplotlib 可用时）、`figures.json` 产出的图型/理由/面板/n/检验/图注、`result.json.answers`、`selfcheck.json`（文件存在、dpi、图注、调色板） |
| 使用增益 25 | 数据形状→图型的可解释选择（含拒绝的备选）、自动单位/误差线/显著性标注、显式 `chart` 请求会生效，避免反复重画 |
| 创新增益 15 | 灰度/色觉亮度差检查与阴影第二编码、统计标注、无 matplotlib 时纯标准库 SVG 回退 |
| 可靠体验 10 | 空表/坏文件/缺列降级 partial、`uncertainty` 记录限制、`stress_test.py` 对抗输入 |
| 生态贡献 10 | 选图规则 `config/rules.json`、`references/chart-selection.md`、合成示例、可复用 `charts.py`/`statlib.py` |

**本机复现验证**：

| 验证 | 结果 |
|---|---|
| 无表头 UCI Wine（178×14，`.csv`） | 识别 14 列，生成 7 张图（组合比较、散点、直方图、缺失率），图注齐全 |
| 显式 `chart` 请求 | `bar`/`bar_mean_ci` 或 `box`/`boxplot` 在数据形态支持时写入选择理由 |
| 合成自测（`--self-test`） | PASS；本机无 matplotlib 时 11 项自检仍走 SVG 回退通过 |

## 五、包内容

```
SKILL.md                     技能入口（YAML frontmatter）
config/rules.json            选图策略、调色板、导出规格、契约别名
scripts/viz_engine.py        流水线
scripts/charts.py            纯标准库 SVG 回退渲染
scripts/statlib.py           分布/CI/检验（用于误差线与标注）
scripts/stress_test.py       11 个对抗场景
references/chart-selection.md 选图/编码/标注/导出规格
examples/tiny_case/          合成演示案例（非正式案例）
examples/demo-run.sh         运行 + 确定性校验
```

## 六、v1.1 增补（契约闭环）

1. `output_contract` 字段除顶层精确/别名匹配外，现在还会在 payload 嵌套键中做精确匹配。
2. 运行摘要输出 `contract_unresolved`；`SKILL.md` 要求先补齐未解析字段再作答，确实无法生成的字段才写入 `uncertainty`。
3. `result.json` 新增 `answers`（每张图对应图注的一条答案）和 `summary_text`（图注合并摘要）。
4. 版本号 1.1.0；原有自检、图注、导出与 1.0 行为不变。
5. `case.json` 显式指定的 `chart`（柱状图/箱线图）在数据形态允许时会被采用，理由中记录“explicitly requested”（此前虽读取但未生效）。
6. 无表头的全数字 CSV（如 UCI `.data` 另存为 `.csv`）不再把首行当表头，自动命名为 `col_1…`。
7. 分组图的 `figures.json` 增加 `plot_data`：每个组实际绘制的 n、mean、sd、median、q1/q3、95% CI 与 error-bar 数值，图上每个元素都能回查（结果可核验性）。

## 七、v1.2 增补（结构化请求与期刊导出）

1. **支持 `case.json.figure_requests[]`**：逐条按请求的 `x`/`y`/`group`/`chart_hint`/`error_bar`/`width_mm`/`height_mm`/`dpi`/标签/标题渲染；支持 purpose 与 chart_hint，图型含 bar、box、scatter、histogram、line、heatmap（Pearson r，色标固定 [-1,1]）、bar_counts。渲染失败逐条记入 `uncertainty`，其余继续。
2. **PDF 导出**：matplotlib 可用时每图交付 PDF（TrueType 嵌入，`pdf.fonttype=42`）+ PNG（300–900 dpi）+ SVG；并设置确定性元数据（SVG/PDF 不写日期）。
3. **内联数据**：`case.json` 里 `dataset.rows` 一类内联表在无文件时也能被读取。
4. **可核验映射**：`result.json` 增加 `data_to_visual_map`、`format_gaps`、`figure_requests` 回显；图记录含 `figure_id`、`plot_data`、请求原样。
5. 版本号 1.2.0。

## 八、v1.2 验证

- 用 matplotlib 3.11.2 本地验证：含 6 个 `figure_requests` 的用例产出 6 图（bar / box / scatter / heatmap / line / bar_counts），每图 PDF+PNG+SVG，自检 0 失败；并修复 `ax.boxplot(labels=...)` 在 matplotlib ≥3.11 被 `tick_labels` 取代的兼容问题（旧版走 labels 回退）。
- 无 matplotlib 时自测与 11 个压力场景仍全部通过；`export.formats` 明确写 `["svg"]` 并给出 `matplotlib_available=false`。

### 交付校验示例
运行 python check_delivery.py --test。合成输入覆盖合法数值零、缺键、嵌套类型错误、案例 ID 不符、JSON 重复键和 NaN。通过时打印 PASS contract。它验证交付结构，科学结论与视觉质量仍需单独审查。
