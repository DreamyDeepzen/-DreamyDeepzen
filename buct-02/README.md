# 北化分站赛第二期 · 科研数据分析、科研绘图与学术 PPT

十个项目独立使用。点项目名查看执行步骤，点验证说明查看示例和限制。各目录包含独立的 SKILL.md、SUBMISSION.md 和公开链接。

|项目|验证说明|官方题面|
|---|---|---|
|[科研数据清洗与处理](./research-data-cleaning/SKILL.md)|[使用与验证](./research-data-cleaning/SUBMISSION.md)|[challenge-a0e888fa](https://play.bohrium.com/challenge/challenge-a0e888fa/guide)|
|[统计分析与结果解读](./statistics-analysis/SKILL.md)|[使用与验证](./statistics-analysis/SUBMISSION.md)|[challenge-c0e1e220](https://play.bohrium.com/challenge/challenge-c0e1e220/guide)|
|[科研数据可视化](./research-data-visualization/SKILL.md)|[使用与验证](./research-data-visualization/SUBMISSION.md)|[challenge-9562cc8d](https://play.bohrium.com/challenge/challenge-9562cc8d/guide)|
|[多步骤数据分析 Agent](./multi-step/SKILL.md)|[使用与验证](./multi-step/SUBMISSION.md)|[agent-6aefb2fd](https://play.bohrium.com/challenge/agent-6aefb2fd/guide)|
|[系列图的素材与风格统一](./series-assets/SKILL.md)|[使用与验证](./series-assets/SUBMISSION.md)|[challenge-c6011c12](https://play.bohrium.com/challenge/challenge-c6011c12/guide)|
|[文字修正与中英双语排版](./label-proof/SKILL.md)|[使用与验证](./label-proof/SUBMISSION.md)|[challenge-f2630d48](https://play.bohrium.com/challenge/challenge-f2630d48/guide)|
|[规范导出与文件检查](./artwork-export/SKILL.md)|[使用与验证](./artwork-export/SUBMISSION.md)|[challenge-aa714625](https://play.bohrium.com/challenge/challenge-aa714625/guide)|
|[论文转学术 PPT](./paper-slides/SKILL.md)|[使用与验证](./paper-slides/SUBMISSION.md)|[ppt-c7b80f0d](https://play.bohrium.com/challenge/ppt-c7b80f0d/guide)|
|[学术 PPT 生成与编辑](./slide-revision/SKILL.md)|[使用与验证](./slide-revision/SUBMISSION.md)|[ppt-6ad93034](https://play.bohrium.com/challenge/ppt-6ad93034/guide)|
|[学术 PPT 模板与格式适配](./slide-layout/SKILL.md)|[使用与验证](./slide-layout/SUBMISSION.md)|[ppt-710fbc72](https://play.bohrium.com/challenge/ppt-710fbc72/guide)|

## 复现方法

使用 Python 3.10+。按各题 SKILL.md 准备依赖，绘图与演示稿示例使用 Pillow、Matplotlib、pypdf 和 python-pptx。使用单独的空目录作为工作目录，S 指向相应项目的绝对路径。三个已有数据项目分别执行 scripts/clean.py、scripts/stats_analyze.py、scripts/viz_engine.py 并加 --self-test。其余七题运行下列首条命令。所有项目均可运行第二条。

```sh
python "$S/smoke.py"
python "$S/check_delivery.py" --test
```

示例仅用于本地验证。正式结果取决于平台提供的输入、运行环境和评分。若案例合同与示例有差异，以案例为准。仓库原有项目保持原路径，本目录为第二期独立版本。

