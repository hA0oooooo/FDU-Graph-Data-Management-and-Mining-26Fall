# FDU Graph Data Management and Mining

本分支研究单边故障下的精确 K 跳可达查询。在静态有向无权图中，给定固定源点集合，每次查询指定源点、目标点、跳数上限及一条失效边。Direct-Rank 用索引记录哪些故障会在什么跳数阈值下改变可达性

Direct-Rank 的主要优势是用较低的构建成本得到精确故障索引。在三图六组相同记录和相同查询布局的对照中，逐源独立构建仍比最快的限跳替代距离适配快 2.27–3.34 倍。扩展到四张图后，建表加处理当批查询在七个可测单元均领先三个原生故障索引，纯热查排名随图和负载变化。[八分钟展示稿](docs/research/failure-reachability-showcase.md) · [实验结果](output/failure-reachability/showcase/)

##### 目录

| 位置 | 内容 |
| --- | --- |
| [src/failure_reachability/](src/failure_reachability/) | Direct-Rank、配对计时程序和实验入口 |
| [src/baselines/](src/baselines/) | 限跳替代距离对照和 ESTI 适配，其余对照在配对计时程序中 |
| [src/benchmark/](src/benchmark/) | 有向图读取、冻结输入和公共工具 |
| [dataset/](dataset/) | 七张图的版本指纹与冻结源点池 |
| [output/failure-reachability/](output/failure-reachability/) | 正式结果、五轮记录和验收 |
| [tests/](tests/) | 候选与替代距离对照的正确性检验 |

##### 复跑

在 Linux 仓库根目录执行。需要 Python 3.11+、支持 C++20 的 GCC，以及 curl、gzip 和 tar。以下命令复跑 email-Eu-core 的独立路径故障组。原图下载与复跑产物写入忽略目录

~~~sh
python3 src/freeze.py email-Eu-core
python3 src/baselines/esti/fault_filter.py
python3 src/failure_reachability/compact_eval.py --jobs 1 --graph email-Eu-core \
  --profile independent-path --output cache/failure-reachability/recheck
~~~

完整复跑先运行不带图名的 src/freeze.py，再去掉实验入口的图和负载筛选，保留独立的输出路径。[数据准备说明](docs/workflow/datasets.md)
