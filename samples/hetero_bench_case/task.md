# 示意任务说明（合成离线演示案例，非正式评测案例）

围绕电催化含氮氧阴离子还原产氨（Nitrate / Nitrite Electroreduction to Ammonia）的四篇合成研究材料，结合 `/input/comparison-workorder.json` 完成跨论文共同字段对齐、定量合成前可比性等价检定、冲突与差异归因及可回溯证据整合：

1. 逐篇抽取研究对象/催化剂体系、电解液数据集/水体基质与目标物种、样本重复与实验协议、电位/剂量/时长预算、核心评价指标与单位、主要结论与局限性，每个非空单元格绑定精确 `source_document_id`、`paragraph_id` 与原文连续短引。
2. 定量对比前逐对检验 `task`、`metric`、`units`、`material`、`pollutant`、`budget`、`dataset` 与 `protocol` 八个维度：
   - 仅允许在同一电解液基质、同一目标物种、同一反应器协议、同一电位与时长预算及同一指标量纲下的可比子集内部开展受控定量对比；
   - 严禁将异质工业印染高盐废水基质、异质亚硝酸盐靶点、连续流气体扩散膜协议或不同量纲指标（法拉第效率 `%` 与产氨质量速率 `ug h^-1 mg_cat^-1`）强行求均值或直接排优劣；
   - 原文明确未报告的参数（如催化剂负载质量或未测定的法拉第效率）统一标注 `not_reported`，严禁补 `0`。
3. 交付 `/app/output/synthesis-report.md` 中文深度对比报告与满足 `output_contract` 的 `/app/output/result.json`。
