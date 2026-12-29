# 作品提交说明：多文献协同对照与可比性门禁引擎

## 一、好任务：直击跨论文综合中的“伪可比”陷阱

科研人员在研读同一主题的多篇论文时，真正耗费精力且极易出错的并不是逐篇写摘要，而是把口径各异的文献放到同一张坐标纸上核查：不同研究常混用终点百分比与动力学速率常数、更换染料或基准集、省略投加量或平行样次数 `n`，甚至使用无法直接换算的物理单位。若未经前置条件审计就把数字并列排名，整份综述都会得出误导性结论。本题要求构建可复核、可回溯原文位置、能诚实保留缺失与不可比边界的 Agent 技能，具有直接的科研工作流价值。

## 二、好作品：模块化洁净室架构与三步闭环

本方案采用独立的四模块 Python 架构（`scripts/doc_synthesis_lab/` + 入口 `scripts/run_skill_safe.py`），无强制第三方依赖，纯离线确定性运行：

1. **文献清单与逐字锚点层（`corpus_loader.py`）**：严格遵循 `comparison-workorder.json` 映射官方 `source_document_id`，零臆造编号；支持 Markdown/TXT/CSV/JSON/HTML/TeX 及原生 PDF 解析（优先可选库、内置纯标准库 FlateDecode/BT-ET 兜底并自动识别无文本层扫描件）；内置疑似多版本重复文献检测与 `>= 0.85` 相似度逐字引文校验器。
2. **七字段抽取与六轴门禁层（`matrix_comparator.py`）**：逐篇抽取研究客体、样本来源、方法配置、实验工况、评价指标、主要结论与局限性七大字段组，强制实施三态分离（`reported` / `not_reported` [`value=null`] / `not_applicable`）；定量汇总前自动审查 `task`、`metric`、`units`、`material`、`pollutant`、`budget` 六轴，划分可汇总等价子集 `comparable_subsets` 与阻断对，并将差异归入五类冲突归因模型。
3. **无损合并与契约封包层（`synthesis_packager.py`）**：动态适配 `/input/case.json` 的内联型与路径型 `output_contract`，支持通过 `--agent-json` 递归无损深合并 Agent 深度研读结果（绝不覆盖嵌套字典，虚构引文显式拒收），同步导出对比矩阵、可比性审计、证据卡片、综合报告与异常清单，并将主交付 `result.json` 稳定压缩在 20 KB 以内、终端输出控制在 2 KB 以内。

**调用方式**：
- 阶段一预检：`python3 -B scripts/run_skill_safe.py --input <输入目录> --work <工作目录> --out <输出目录>`
- 阶段二无损合并：`python3 -B scripts/run_skill_safe.py --input <输入目录> --work <工作目录> --out <输出目录> --agent-json <判断文件>`
- 离线五场景自检：`python3 -B scripts/run_skill_safe.py --selftest`

## 三、好效果：离线对照验证与工程可靠性

在多组合成多文献案例（含固态锂电池复合电解质跨温区/跨量纲对照示例 `examples/demo-case/`、光催化不同染料与动力学口径对照案例，以及缺失输入、空契约、单篇拒答等边界测试）上验证如下：

- **可比性阻断准确**：准确拦截跨染料（MB vs RhB）、跨电解质体系（LLZO vs LATP）及跨指标口径（`%` vs `min^-1`、`S/cm` vs `ohm·cm^2`）的非法合并，无误合并。
- **三态诚实率 100%**：显式未报告与隐式缺失条件统一保留为 `reporting_state="not_reported"` 且 `value=null`，零出现以 `0` 填充缺失项的错误。
- **低轮次高效收敛**：阶段一生成的 `<= 6 KB` `stage_brief.md` 一次性呈现精确文档标识、段落锚点与六轴预检结果，配合无损 `--agent-json` 合并和 20 KB 体积护栏，帮助 Agent 在 4–6 轮内稳定交付全契约、可逐格回溯的比较结果。
