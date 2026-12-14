# FDU Graph Data Management and Mining

在静态有向无权图上固定源点 $s$。若有向边 $e$ 失效，能否在 $k$ 跳内到达目标 $t$？Direct-Rank 逐层求出所有可行路径的必经边，把一条边会改变答案的跳数范围存成区间。原位构建器在必经边退出集合时直接写入区间右端，同一行索引服务不同的目标、故障和阈值。[算法与证明](docs/research/theory/failure-reachability-theory.md)

七张真实图各取八个源。六跳单源冷建时，原位 Direct-Rank 在 45/56 个源上快于[同轮更快的修复方法](docs/research/experiments/joint.md#对照每轮取更快的修复方法)，七图等权的配对加速比为 1.267，按图和出度分层重抽得到的 99% 区间为 [1.204, 1.326]。二跳时仅胜 9/56。固定索引布局和传播过程后，[原位提交](docs/research/experiments/joint.md#四格消融与交互)单项加速为 1.066，再加入一跳绕行证据的耗时比为 0.992

在另一批 56 个源上[重复回放相同请求](docs/research/experiments/payback.md)，计入建表与查询成本，原位版在 22 个源上持续快于四跳上限补查方案。补查方法加入精确答案缓存后，持续领先的源减少到 6 个。分析还包括[全故障校验](docs/research/experiments/joint.md#哪些查询需要知道绕路长度)、[原生索引的空间与延迟](docs/research/experiments/native.md)、[换源复核](docs/research/experiments/construct.md)和[失利案例](docs/research/analysis/failure-reachability-limitations.md)

##### 目录

| 目录 | 内容 |
| --- | --- |
| [src/failure_reachability/](src/failure_reachability/) | Direct-Rank、在线半径与实验入口 |
| [src/baselines/](src/baselines/) · [src/benchmark/](src/benchmark/) | 基线实现、图读取与评测工具 |
| [dataset/](dataset/) | 数据来源、图版本指纹与源点池 |
| [output/failure-reachability/](output/failure-reachability/) | 冻结输入、逐轮计时与汇总结果 |
| [docs/](docs/) · [tests/](tests/) | [研究导读](docs/research/guide.md)、复现文档与正确性测试 |

##### 复现

使用 Python 3.11+ 从仓库根目录[复算归档结果](tests/verify.py)，无需下载原图

~~~sh
python3 tests/verify.py
~~~

在 Linux 上使用支持 C++20 的 GCC、curl、gzip 和 tar 重新计时。以下命令运行 email-Eu-core 的独立路径故障组

~~~sh
python3 src/freeze.py email-Eu-core
python3 src/baselines/esti/fault_filter.py
python3 src/failure_reachability/compact_eval.py --jobs 1 --graph email-Eu-core \
  --profile independent-path --output cache/failure-reachability/recheck
~~~

[七图数据准备](docs/workflow/datasets.md) · [各实验的复现命令](docs/research/experiments/failure-reachability.md#复现入口)
