# FDU Graph Data Management and Mining

本项目研究单边故障下的精确 K 跳可达查询。在静态有向无权图中，给定固定源点集合，每次查询指定源点、目标点、跳数上限及一条失效边。Direct-Rank 用索引记录哪些故障会在什么跳数阈值下改变可达性

在三张真实图预先选定的 12 个源上，Direct-Rank 与四种精确构建器生成同一索引，五轮建表均领先。八个能到达其他顶点的源上，相对最快对照的配对加速为 1.41–2.55 倍。相同规模的受控分层图上，增加等长绕路可使局部修复取得更短的建表时间。补测的六图 60 个正出度新源上，Direct-Rank 在同布局下对两种局部修复构建器的 300 个配对轮次均领先。在其中三张图的 24 个确认源上，分别按两跳、四跳、六跳真正截断，两项修复对照在 360 个配对轮次均较慢。建成后的查询延迟及回本取决于索引布局和请求分布。[方法与实验](docs/research/failure-reachability.md) · [主张与证据](docs/research/failure-reachability.md#研究主张与证据范围)

同一份故障证书有不同的存储代价。紧凑布局在 email 两个源组节省 68%–69% 的索引空间并通过热查门槛，在 Pokec 四源节省 61%，但独立压力流慢 29%–32%。默认使用定长布局。最短路 DAG 可在传播前精确预测各个源的成品字节。[布局消融与首次访问](docs/research/failure-reachability.md#紧凑记录能否同时节省空间和查询时间) · [快照寿命与回本](docs/research/failure-reachability-limitations.md#多少次快照重建会改变方法排序)

原定长索引支持两种建表方式。连续处理多个源时，原构建器复用工作区，在六图 30 个批次配对中都最快。若单独为大图中的小可达球建表，可先局部编号再运行同一传播；同前端消融表明三种构建算法均受益，主要节省来自共用的局部工作区。一般确认样本的 12 个新源中仅 1 个满足局部条件。[单源冷建与整批建表](docs/research/failure-reachability.md#大图中小可达球的单源冷建)

##### 目录

| 位置 | 内容 |
| --- | --- |
| [src/failure_reachability/](src/failure_reachability/) | Direct-Rank、配对计时程序和实验入口 |
| [src/baselines/](src/baselines/) | 限跳替代距离对照和 ESTI 适配，其余对照在配对计时程序中 |
| [src/benchmark/](src/benchmark/) | 有向图读取、冻结输入和公共工具 |
| [dataset/](dataset/) | 七张图的版本指纹与冻结源点池 |
| [output/failure-reachability/](output/failure-reachability/) | 跨图总表、逐轮计时、冻结协议和验收 |
| [tests/](tests/) | 候选与替代距离对照的正确性检验 |

##### 复跑

已有结果可在仓库根目录用 `python3 src/failure_reachability/bounded_build.py verify` 从逐轮记录复算，复算无需下载图数据。其他复核与计时命令见[完整实验说明](docs/research/failure-reachability.md#大图中小可达球的单源冷建)

重新计时在 Linux 仓库根目录执行。需要 Python 3.11+、支持 C++20 的 GCC，以及 curl、gzip 和 tar。以下命令复跑 email-Eu-core 的独立路径故障组。原图下载与复跑产物写入忽略目录

~~~sh
python3 src/freeze.py email-Eu-core
python3 src/baselines/esti/fault_filter.py
python3 src/failure_reachability/compact_eval.py --jobs 1 --graph email-Eu-core \
  --profile independent-path --output cache/failure-reachability/recheck
~~~

复算已发布的七图总表只需逐轮记录。使用 `compact_eval.py --summarize-from output/failure-reachability --output cache/failure-reachability/tables` 可重建覆盖、冷启动与热查询三张表。重新计时时，先运行不带图名的 `src/freeze.py`，再去掉实验入口的图和负载筛选。[数据准备说明](docs/workflow/datasets.md)
