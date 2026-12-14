##### Direct-Rank 的研究问题与阅读路线

固定一个源点，给一条有向边假设一次故障。目标是回答删边后能否在 $k$ 跳内到达任意目标，其中 $k$ 可以逐条变化。一行索引要服务多个目标、多条故障边和多个阈值。研究的关键在于如何同时构建这些答案，以及什么样的请求值得支付建表成本

| 阅读目的 | 从这里开始 | 接着核对 |
|---|---|---|
| 学习原理 | [递推与区间证明](theory/failure-reachability-theory.md) | [六跳紧例](theory/failure-reachability-theory.md#六跳传播上界的紧例)与[任意上限的构造](theory/failure-reachability-theory.md#任意跳数下的紧性) |
| 理解算法实现 | [原位读写与退出事件](theory/exit-events.md) | [一跳绕行](theory/local-mix.md)、[多源共享](theory/shared-scan.md) |
| 选择可比基线 | [任务、数据及方法](experiments/failure-reachability.md) | [同布局修复消融](experiments/repair.md)、[单源和连续建表](experiments/threshold.md) |
| 判断改进来自哪里 | [构建对照与换源复核](experiments/construct.md) | [联合消融](experiments/joint.md)与[最短路失效实例](experiments/joint.md#哪些查询需要知道绕路长度) |
| 判断应用条件 | [原生索引与按需补查](experiments/native.md) | [重复请求的累计成本](experiments/payback.md)、[跨目标复用](analysis/reuse.md)、[失利案例](analysis/failure-reachability-limitations.md) |
| 理解半径选择 | [在线选择规则](adaptive/adaptive.md) | [增层收益与尾延迟](adaptive/layer-diagnosis.md) |
| 复现与查数 | [数据版本](../workflow/datasets.md)与[源点和流的生成](../workflow/adaptive-inputs.md) | [主结果复算](../../README.md#复现)与[分项重测](experiments/failure-reachability.md#复现入口) |

##### 从一张小图推导索引

只考虑三条路径 $s\to a\to t$、$s\to a\to b\to t$ 和 $s\to p\to q\to a\to t$ 的并图。目标 $t$ 首达于第 2 跳。每放宽一跳，新的可行路径可能绕过先前的必经边

| 预算 | 所有可行路径共有的边 | 删除 $(s,a)$ | 删除 $(a,t)$ |
|---|---|---|---|
| $0,1$ | 尚无可行路径 | 否 | 否 |
| $2$ | $(s,a),(a,t)$ | 否 | 否 |
| $3$ | $(s,a)$ | 否 | 是 |
| $4$ 至 $6$ | 空集 | 是 | 是 |

第 2 跳之前原图就不可达。从第 4 跳开始的空集表示对任意单边失效都存在可行绕路。两种状态必须分开。最终只需记首达距离 2，以及 $(s,a)$ 的最后必经层 3 和 $(a,t)$ 的最后必经层 2。即使两条边分别都能被绕过，也不能据此判断它们同时失效后的结果

设 $d=d_G(s,t)$，$r_e=d_{G-e}(s,t)$，$H$ 为本次建表上限。只有 $d\le H$ 且 $r_e>d$ 的边才有非空区间。记 $L_e=\min(H,r_e-1)$，该边恰在 $d\le k\le L_e$ 时令原答案从真变假。$L_e=H$ 无法区分永久失联和绕路超过 $H$

##### 相关工作与贡献边界

| 已有思路 | 能得到什么 | 本项目检验的差异 |
|---|---|---|
| [EVE 及作者实现](theory/failure-reachability-theory.md#与变化快照和末边递推的对应) | 限跳路径的共有顶点、集合复用及变化调度 | 直接在原图上处理边 ID，用退出层形成固定源到全部目标的单边故障区间，推导传播次数界 |
| [单源替代路径与支配关系](theory/failure-reachability-theory.md#首达层的必经边与故障修复的工作量) | 故障后距离可以换算为同一组区间，最短路支配关系识别受影响目标 | 直接传播和逐故障修复输出相同查询行，比较预处理工作量和耗时 |
| [原生故障索引及过滤器](experiments/failure-reachability.md#实验口径) | 各自的存储布局、预过滤或在线查询 | 保留原生查询代价和空间。两个替代距离方法按限跳任务适配，ESTI 仅承担原图过滤 |

必经边退出层与截断替代距离可以互相转换。区间表示本身没有增加可回答的问题。直接构建的研究价值在于不同故障怎样共享工作、每条边最多重扫几次、能否在不破坏层同步的情况下原位写出结果

##### 论文写作时的证据选择

| 可检验的论点 | 支持证据 | 需要同时说明的限制 |
|---|---|---|
| 每条出边的传播次数有紧上界 | [证明与验证](theory/failure-reachability-theory.md#任意跳数下的紧性) | 界只计邻接扫描。寻址表初始化、排序、编码和查询另计 |
| 原位构建器整体更快 | [换源复核](experiments/construct.md#换源复核) | 同图换源，改动包含寻址、空集跳过和提交时机 |
| 原位提交本身有增益 | [四格消融](experiments/joint.md#四格消融与交互) | 对照是 staged 与 write，不能用整体加速代替单项作用 |
| 一跳绕行能减少工作 | [工作量分解](experiments/joint.md#相同的证据为何有不同收益) | 修复路径能跳过边界检查。直接传播仍要访问原邻接表，二者收益不叠加 |
| 完整索引有适用条件 | [原生空间与延迟](experiments/native.md#原生索引的逐轮复核)、[重建成本](analysis/failure-reachability-limitations.md#多少次快照重建会改变方法排序)、[重复负载](experiments/payback.md) | 热查询、单源累计时间和快照生命周期是三个指标。重复回放的查询量不能当作相异目标数 |
| 动态策略存在失败边界 | [固定半径对照](adaptive/adaptive.md#固定半径是否选得足够好)、[逐层诊断](adaptive/layer-diagnosis.md) | 采样源已用于比较多种策略，开发阶段结果单列，不当作独立确认 |

同一研究问题先固定图、源点、请求、成品和计时边界，再解释相对收益。涉及不同对照或不同源池时分别报告。表中称为加速比时使用对照耗时除以待测耗时，引用旧表的绝对差、延迟比或扫描占比时保留原定义

##### 从研究结论定位原始记录

| 要核对的问题 | 直接查看 | 分析单位 |
|---|---|---|
| 是否每条故障都答对 | [八源全故障计数](../../output/failure-reachability/joint/coverage.tsv)与[七图短流核验](../../output/failure-reachability/short-truth.tsv) | 前者遍历一张图八个源的所有边、目标和阈值，后者验证七图抽样请求 |
| 构建改进在哪些图上成立 | [同轮较快修复对照](../../output/failure-reachability/joint/repair-comparison.tsv) | 每图八个源分别冷建，与连续八源建表分开 |
| 两项技术能否叠加 | [四格对照](../../output/failure-reachability/joint/comparisons.tsv)与[逐源计数](../../output/failure-reachability/joint/units.tsv) | 先控制另一开关，再解释新增开关节省的工作 |
| 建表成本何时被收回 | [累计时间比与配对胜数](../../output/failure-reachability/payback/sources.tsv)和[逐图汇总](../../output/failure-reachability/payback/summary.tsv) | 给定源、图快照、请求序列和对照。未确认的源仍留在分母 |
| 如何解释失利 | [四个反例](analysis/failure-reachability-limitations.md#四个容易混淆的判断)与[证据复用分析](analysis/reuse.md) | 区分查询语义、搜索工作量、延迟与容量 |

##### 如何读不同实验里的源和轮次

七张图的原生短流对照每图用 12 个源，每种故障负载各 1,032 条请求。旧版记录有 21 组，当前六方法同版本的[复测](../workflow/datasets.md#当前实现的四图复测)覆盖四图 12 组。七图的请求与真值都可重新生成。旧版二进制的部分源码依赖无法逐一还原，引用当前版精确排名时以复测范围为准

同布局建表和累计成本改用每图八个源。[联合消融](experiments/joint.md)使用换源后的构建样本，[重复请求实验](experiments/payback.md)复用半径研究的确认集。前者比较生成同一种成品的时间，后者允许方法保留不同程度的预处理。五轮计时用于观察执行波动，换源用于观察源点差异，换图用于观察图结构差异

##### 复算与重新执行的区别

[统一复算入口](../../tests/verify.py)按[README](../../README.md#复现)运行。它读取归档记录，复算建表、故障查询、消融、逐层诊断与回本结果，并核对七图原始短流和四图复测的汇总表。复算不加载原图，也不会生成新的计时数据

以下测试直接运行实现。传播界与联合消融使用合成小图，逐项对照构造值或独立删边真值。其余独立小图测试同样可以单独编译。[八源全故障校验](experiments/joint.md#哪些查询需要知道绕路长度)、[七图请求生成](../workflow/adaptive-inputs.md)和[累计时间重测](experiments/payback.md#数据与复现)需要先准备对应图数据

~~~sh
mkdir -p cache/tests
for test in failure_scan_bound failure_joint; do
  g++ -O3 -std=c++20 tests/$test.cpp -o cache/tests/$test || exit 1
  cache/tests/$test || exit 1
done
~~~
