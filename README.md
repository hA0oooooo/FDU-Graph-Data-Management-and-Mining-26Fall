# FDU Graph Data Management and Mining

单边故障可能改变目标能否在给定跳数内到达。本项目研究静态有向无权图上固定源点的精确 $k$ 跳可达查询。给定源点、目标点、跳数和失效边，Direct-Rank 逐层传播所有可行路径的必经边，将每条边会使答案翻转的跳数范围存为区间。同一索引可用于该源的多个目标、故障和跳数。[算法与正确性](docs/research/failure-reachability-theory.md)

实验覆盖七张真实图。三图八个能到达其他顶点的源上，Direct-Rank 在相同输出布局下比四种对照中的最快者快 1.41–2.55 倍。26 组原生索引比较中，20 组进入索引空间与热查询延迟的帕累托前沿。研究包含正确性与复杂度分析、跳数与图结构分析、工作区与索引布局消融、失利案例和建表回本分析。[方法与实验](docs/research/failure-reachability.md) · [适用条件](docs/research/failure-reachability-limitations.md)

##### 目录

| 目录 | 内容 |
| --- | --- |
| [src/failure_reachability/](src/failure_reachability/) | Direct-Rank 实现与实验入口 |
| [src/baselines/](src/baselines/) · [src/benchmark/](src/benchmark/) | 基线实现、图读取与评测工具 |
| [dataset/](dataset/) | 数据来源、图版本指纹与源点池 |
| [output/failure-reachability/](output/failure-reachability/) | 冻结输入、逐轮计时与汇总结果 |
| [docs/](docs/) · [tests/](tests/) | 研究说明、复现文档与正确性测试 |

##### 复现

在仓库根目录使用 Python 3.11+ 从逐轮记录复算七图总表、工作区消融和跨跳数结果

~~~sh
python3 src/failure_reachability/compact_eval.py \
  --summarize-from output/failure-reachability --output cache/failure-reachability/tables
python3 src/failure_reachability/local_factorial.py verify
python3 src/failure_reachability/horizon_study.py verify
~~~

在 Linux 上使用支持 C++20 的 GCC、curl、gzip 和 tar 重新计时。以下命令运行 email-Eu-core 的独立路径故障组

~~~sh
python3 src/freeze.py email-Eu-core
python3 src/baselines/esti/fault_filter.py
python3 src/failure_reachability/compact_eval.py --jobs 1 --graph email-Eu-core \
  --profile independent-path --output cache/failure-reachability/recheck
~~~

[七图数据准备](docs/workflow/datasets.md) · [各实验的复现命令](docs/research/failure-reachability.md#复现入口)
