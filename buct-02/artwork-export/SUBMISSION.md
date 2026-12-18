# 规范导出与文件检查

## 好任务
从已有绘图脚本生成符合交付规格的文件，并从产物回读参数，识别预览时无法发现的问题。
仅处理有明确输入和验收条件的任务。缺乏科学依据时保留不确定性，不推测缺失数据。

## 好作品
从 SKILL.md 进入。export_artwork.py 负责专项处理，verify.py 负责检查结果标识和指定顶层键。example.json 说明中间格式。使用 Python 3.10 或更新版本，依赖见 SKILL.md。脚本随包提供，无需外部服务密钥。模型与渲染能力由执行环境提供。
在独立空目录执行 python /skills/weekly-skill/smoke.py 可生成自备输入、执行核心脚本和断言。示例输出为 PASS 2，只代表本地检查成功。不要把 scratch 里的模拟结果提交为正式输出。

## 好效果
100×75 mm 折线图分别导出 PDF、EPS 和 CMYK LZW 300 dpi TIFF。回读尺寸、PDF 字体嵌入、TIFF 模式及压缩通过。1 字节上限正确触发失败。未用出版软件测试。
没有对平台官方案例进行测试，也没有可报告的对照分数。

### 交付校验示例
运行 python check_delivery.py --test。合成输入覆盖合法数值零、缺键、嵌套类型错误、案例 ID 不符、JSON 重复键和 NaN。通过时打印 PASS contract。它验证交付结构，科学结论与视觉质量仍需单独审查。

### 追加复核
用 Ghostscript 回读合成 PDF、EPS，再检查 CMYK LZW TIFF、非均匀画面和极小体积限制，原脚本 smoke.py 通过。 本地案例仅用于验证方法，不代表平台成绩。
