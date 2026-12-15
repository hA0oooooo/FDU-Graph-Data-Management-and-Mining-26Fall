# FDU Graph Data Management and Mining

一条有向链路暂时失效，消息还能在三跳内从起点到达目标吗？假设原来最短只需两跳，故障后最短需要三跳，那么两跳查询的答案会从真变假，三跳查询仍然为真。这里的每一跳指沿箭头走过一条边

本项目研究带单边故障的 [K-Reach](https://arxiv.org/abs/1208.0090) 查询。在静态有向无权图 $G$ 上固定源点 $s$，每次指定目标 $t$、失效边 $e$ 和跳数上限 $k$，判断 $d_{G-e}(s,t)\le k$。每次查询只假设一条边失效，下一次查询仍从原图出发。若先求出故障后的最短距离，就能直接和 $k$ 比较。[有向单源替代路径（SSRP）](https://arxiv.org/abs/2004.13673) 研究这类距离在最短路树边失效时如何计算

Direct-Rank 从另一端入手。沿用 [EVE](https://arxiv.org/html/2304.12656#S3.SS2) 逐层求交找必经顶点的思路，我们对每个目标求所有限跳路线共有的边。目标首次可达后，一旦出现能绕过某条边的路线，放宽跳数也不会让它重新变成必经边。因此只需存目标第一次可达的层数，以及每条初始必经边最后仍然必经的层数。失效边在这个区间内会改变答案。当前实现支持 $0\le k\le6$。可以从[一张六个顶点的图](docs/research/guide.md)手算目标对应的记录，再按问题选读证明和实验

Direct-Rank 的建表优势在四跳和六跳时最明显。我们在 7 张 SNAP 有向图上按出度分层，每图选取 8 个源点，固定索引布局与查询接口，交错测量五轮。每轮以两种故障修复算法中更快的一种为对照，用它的建表时间除以原位 Direct-Rank 的建表时间，得到加速比

六跳单源建表时，原位 Direct-Rank 在每张图上的平均加速比都超过 1，按图等权的几何平均加速比为 1.267 倍，分层重采样的 99% 区间为 [1.204, 1.326]。每次去掉一张图重算，加速比仍至少为 1.224 倍。在 56 个源点中，原位构建比修复更快的源点数从两跳的 9 个增加到四跳的 41 个、六跳的 45 个

消融实验表明，两项优化分别适用于不同的构建过程。直接传播时，将必经边的最后有效层原位写入索引，单独带来 1.066 倍的六跳建表加速。逐故障修复时，把只多走一跳的绕行信息传给后继，可以省去部分绕路搜索，带来 1.128 倍加速。同样的信息用于直接传播时，仍需扫描相同的邻接边，因此两项收益没有叠加

我们还证明，六跳建表时单源传播对每条出边最多扫描三次，并构造了达到该上界的图。在 email-Eu-core 的 8 个源点上，穷举所有单边故障、目标和 0 至 6 跳阈值，约 14.39 亿个查询的结果均与独立删边 BFS 一致

查询实验分开测量两种使用场景。热查询只计索引建好并预热后的查询时间，冷启动还要支付第一次建表的成本。在 4 张图、3 种故障采样方式下复测 6 种方法，Direct-Rank 在 12 组中有 9 组热查询延迟最低，计入建表和首批 1,032 条查询后有 3 组领先。另一组实验在 56 个源点上重复回放相同请求

与最多预处理四跳、其余按需补查的方案相比，完整索引在 22 个源点上持续领先。对照加入精确答案缓存后，这一数字降至 6 个。选择是否建表时，除了查询总量，还要考虑同一源点下有多少不同的目标、故障边和跳数需要判定


##### 目录

| 目录 | 内容 |
| --- | --- |
| `src/` | Direct-Rank、故障修复与搜索基线、数据准备和实验入口 |
| `dataset/` | 七张图的下载清单、校验值和源点池 |
| `output/` | 逐轮计时、正确性记录和汇总结果 |
| `tests/` | 算法正确性测试和归档结果复核 |
| `docs/` | [算法与证明](docs/research/theory/failure-reachability-theory.md)、[建表与消融](docs/research/experiments/joint.md)、[适用条件与失利案例](docs/research/analysis/failure-reachability-limitations.md) |
| `cache/` | 本地编译产物、实验分片和重测结果 |

##### 复现

在仓库根目录执行以下命令。用 Python 3.11 或更高版本可复核已归档的实验结果。程序读取逐轮记录，校验输入和代码，并重新计算汇总指标，无需原图，也不会重新计时

~~~sh
python3 tests/verify.py
~~~

重新运行实验需要 Linux、支持 C++20 的 GCC、Git、curl、gzip、tar 和 util-linux。以下示例自动下载并校验 email-Eu-core，已有压缩包时直接复用。编译基于 [ESTI](https://doi.org/10.1007/978-3-030-73216-5_6) 的原图可达性过滤器后，在同一批 1,032 条查询上比较六种方法的建表成本、索引空间和查询延迟

~~~sh
python3 src/freeze.py email-Eu-core
python3 src/baselines/esti/fault_filter.py
python3 src/failure_reachability/compact_eval.py --jobs 1 --graph email-Eu-core \
  --profile independent-path --output cache/failure-reachability/recheck
~~~

完整重测七图建表与消融实验时，先准备全部数据，再生成源点、执行正确性测试、分轮计时并汇总。示例使用一个可用的 CPU 核心。重测结果写入 `cache/`，保留原始归档

~~~sh
python3 src/freeze.py
src=src/failure_reachability
python3 -B "$src/joint_inputs.py"
python3 -B "$src/joint_run.py" test
cpu=$(python3 -c 'import os; print(min(os.sched_getaffinity(0)))')
python3 -B "$src/joint_run.py" run "$cpu"
python3 -B "$src/joint_summary.py" collect --folder cache/failure-reachability/joint/recheck
~~~
