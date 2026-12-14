##### 原生索引的逐轮复核

固定源的查询可以预先绑定源行，也可以在每次请求时按源 ID 查找对应行。七图短流测前一种调用，本文的 26 个单元测后一种调用。两组的源、请求和对照方法也不同，胜场之差无法单独归因于源行查找

[逐轮表](../../../output/failure-reachability/refinement/native-rounds.tsv)从实测记录中提取各流的完整长度，保留 26 个单元、4 个方法、5 轮的 520 条冷建与 520 条热回放。每轮先建表、跑完整流，再预热并回放。冷热两行共用同一次建表，三图长流取预热文件的前 128 条，四图留出及 Wiki 活跃组各取 64 条。计时包含源行定位与写答案的开销，建表时间另列。索引容量不含共享图，进程峰值包含图和工作区

[汇总表](../../../output/failure-reachability/showcase/indexed.tsv)按单元、方法与阶段取五轮中位数，单条延迟为查询总时间中位数除以请求数，端到端耗时先同轮相加再取中位数，进程峰值取最大值。[前沿表](../../../output/failure-reachability/refinement/space-pareto.tsv)以索引字节数和单条热回放延迟同时最小为目标。若有对照在两项上均不高且至少一项严格更低，则该方法被支配

| Direct-Rank 结果 | 单元数 |
| --- | ---: |
| 建表中位数严格最短 | 26/26 |
| 热回放中位数严格最短 | 10/26 |
| 中位数点位于前沿 | 20/26 |
| 在五个同轮比较中均位于前沿 | 17/26 |

被支配的 6 个单元来自 email-Eu-core 的 4 组和 LiveJournal 的 2 组。26 个单元共享 11 组源，三种替代表共用查询实现。对照范围为 SSRP 分离器、近尾和子树修复的仓库实现，未纳入支持修复。五轮反映重复计时波动，不能视作五套独立样本

##### 首达信息能回答哪些请求

令 $d=d_G(s,t)$，$r=d_{G-e}(s,t)$。当 $d>k$ 时直接答否。当 $d\le k$ 且 $r=d$ 时，至少一条原最短路仍可用，直接答是。当 $r>d=k$ 时，所有原最短路失效且无剩余跳数，直接答否。仅 $d<k$ 且 $r>d$ 需要判断绕路是否仍在预算内

[逐流分类表](../../../output/failure-reachability/refinement/native-first-arrival.tsv)按归档距离列事后划分上述分支，最后一类再以 $r\le k$ 区分成败。这里估计首达信息不足以直接回答的比例，未用删边距离参与实际查询，也未由分类计数推断查询耗时。表中保留输入的重复位置，匹配流只统计两档原序，排除重新聚类后的同一请求

| 流 | 请求位置 | 需补查 | 补查后答是 |
| --- | ---: | ---: | ---: |
| 原三图均匀 | 300,000 | 0 | 0 |
| 另四图均匀 | 3,512 | 0 | 0 |
| 原三图半数翻转 | 4,269 | 492 | 0 |
| 留出图可生成的压力流 | 790 | 40 | 0 |
| Wiki 活跃源压力流 | 192 | 22 | 0 |
| 重复故障键 | 7,680 | 1,405 | 722 |
| 匹配流，零翻转 | 34,868 | 0 | 0 |
| 匹配流，半数翻转 | 34,868 | 5,596 | 0 |
| 总计 | 386,179 | 7,555 | 722 |

首达信息可覆盖 378,624 个位置。匹配压力流约半数查询翻转，但控制组保留原距离，补查成功的 722 个位置全部来自重复故障键流。若要衡量完整区间在较长绕路仍有效时的价值，需要单独控制此类请求的比例

##### 复算与输入恢复

仅复核归档数字时，在仓库根目录运行以下命令，无需图文件、编译器或原始运行缓存。程序核验[清单](../../../output/failure-reachability/refinement/native-manifest.json)指纹、冷热配对、全部 208 行汇总、104 个前沿点及 34 条流的分类总数。清单记录历史协议中的代码和二进制指纹，提取时逐项核对缓存中的源码快照和测量程序。历史 Git 提交号仅供定位，不能独立证明工作树与提交完全相同

~~~sh
python3 src/failure_reachability/native_archive.py verify
~~~

若需从输入逐条重算分类，在[长流、留出图和匹配流复跑](failure-reachability.md#长查询流留出图和匹配故障负载)生成的三个目录上执行以下命令。将 CPU 编号替换为可用核。最后一步重新构建按源布局、统计访问路径，前沿部分继续读取归档的逐轮表，复跑产物留在独立缓存内

~~~sh
src=src/failure_reachability
base=cache/failure-reachability
python3 "$src/native_archive.py" restore-wiki --cpu 0 --cross "$base/cross-recheck"
python3 "$src/native_archive.py" verify-inputs --curves "$base/curves-recheck" \
  --cross "$base/cross-recheck" --paired "$base/effective-recheck"
python3 "$src/space_diagnostics.py" --cpu 0 --curves "$base/curves-recheck" \
  --cross "$base/cross-recheck" --work "$base/space-recheck" --output "$base/space-recheck/results"
~~~

Wiki 随机源组没有形成可比压力流。单独从均匀池剔除历史 12 源，按探针中 $0<d\le6$ 的次数选出两个有支持的源 45938、784915，分别命中 188、190 次。零命中源中排除随机组四源，按 ID 升序后用种子 71403 抽出 514108、1005600。该组仅解释活跃源上的敏感性，保留原随机组的压力缺测

生成器用种子 81104、上限 6 和每源参数 80 产生候选。按顺序保留压力请求及对应控制请求均未重复的配对，得到 192 条压力请求。从独立自然流依次取与压力集不重合的 64 条不同请求预热。恢复时核对源、压力流、控制流及预热文件指纹，输出至 `cross-recheck/wiki-active-support/wiki-Talk/group-1`，只恢复输入

##### 首达支配与按需补查实测

同一批 34 条流重新比较五种处理方式。Direct-Rank 预先计算每条必经边的最后有效层。其余四法先建最短路 DAG 的支配信息，每个目标保留距离、支配父节点及唯一最短入边。沿目标的支配祖先链检查故障边，只有原最短路全部失效且还有跳数余量时才进入补查

| 方法 | 补查策略 | 每源缓存 |
| --- | --- | ---: |
| dag-bi | 跳过失效边，直接执行双向限深搜索 | 无 |
| reverse | 从目标沿入边递归，每个子问题先用首达信息判定 | 无 |
| endpoint | 同一故障、同一请求终点复用已证真的最小阈值和已证假的最大阈值 | 4,096 槽 |
| adaptive | 同一阈值规则也用于递归经过的中间顶点 | 4,096 槽 |

例如两个目标都经由顶点 $v$，在同一个源和故障下，已证实三跳能到 $v$，随后四跳到 $v$ 的子问题可直接回答。槽位冲突会覆盖已有结果，复用前必须核对故障边和目标。这里的自适应指依据实际访问的子问题更新阈值区间，容量固定。按扫边量改变建表深度的独立实验见[在线半径分配](../adaptive/adaptive.md)。对照 endpoint 和 adaptive 只改变允许复用的范围

每条流用一个物理核，最多六流并行，每个进程的地址空间上限 8 GiB。五轮轮换五法的先后次序，每次从新进程独立建表，按原序访问第一遍，接着原序回放一次，两遍均计入源行定位。此处无需额外预热请求，计时不可和前文预热后回放的历史表直接配对。建表计入源组及专用工作区初始化，共享图装载、请求解析与逐条验真不计时。表中 `resident_B` 汇总方法保留的索引、源映射、缓存及专属搜索工作区容量，共享图和答案缓冲单列在测量范围外

[逐轮原始记录](../../../output/failure-reachability/refinement/arrival-rounds.tsv)共 1,700 行，每对首遍和回放共用一次建表。[独立诊断](../../../output/failure-reachability/refinement/arrival-diagnostics.tsv)另运行一轮，逐位置核对答案和是否需要补查，决策过程仅接收请求。本轮共核对 $386179\times5\times6\times2=23170740$ 次答案，零差异。四种首达法在两遍中均逐位置重现 7,555 次原始未决请求，其中 722 次可绕行。缓存命中也计入原始未决请求

[按流汇总](../../../output/failure-reachability/refinement/arrival-summary.tsv)中每项取五轮中位数，建表加首遍先在同一轮求和。下表列出各方法在 34 条流中严格最快的次数

| 方法 | 建表 | 首遍 | 原序回放 | 建表加首遍 |
| --- | ---: | ---: | ---: | ---: |
| Direct-Rank | 19 | 24 | 20 | 19 |
| dag-bi | 4 | 0 | 0 | 4 |
| reverse | 9 | 4 | 2 | 10 |
| endpoint | 1 | 4 | 6 | 0 |
| adaptive | 1 | 2 | 6 | 1 |

##### 子问题复用的收益与边界

34 条流中只有 19 条实际触发补查。下表在这 19 条流内按对照时间除以 adaptive 时间，再对各流等权取中位数。括号中为 adaptive 更快的流数

| 对照 | 首遍 | 原序回放 | 建表加首遍 |
| --- | ---: | ---: | ---: |
| Direct-Rank | 0.298（0） | 0.877（4） | 0.458（8） |
| dag-bi | 2.543（14） | 4.393（17） | 1.039（12） |
| reverse | 1.141（14） | 2.776（17） | 1.001（11） |
| endpoint | 1.074（15） | 1.046（12） | 1.006（12） |

同容量下，adaptive 首遍在 9 条流中五轮均快于 endpoint。34 条流首遍递归扫描入边的总次数从 reverse 的 31,986,222、endpoint 的 31,386,393 降至 adaptive 的 1,126,872。该指标只记录递归分支访问的入边，不统计支配链检查、缓存探测及双向搜索。诊断表中 `shared` 只计命中目标不同于当前请求终点的次数，未区分同一请求内部复用和跨请求复用

扫描量受少数大开销请求影响。Wiki 活跃源压力流中，仅 22 个未决请求就使 endpoint 检查 28,177,006 条入边，adaptive 检查 867,056 条。全流首遍从每条 451,027 ns 降至 41,382 ns，但 dag-bi 只需 251 ns，Direct-Rank 为 88 ns。对这类高扇入子问题，即使复用大幅减少重复访问，反向递归仍可能远慢于双向搜索

事后剔除 Wiki 活跃组及 email 第 2 源组原压力流、重复流这三条大收益流，剩下 16 条触发补查的流中，adaptive 首遍在 12 条上更快，相对 endpoint 的时间比中位数为 1.063，含建表后仅为 1.002。原序回放时，endpoint 已将全体递归扫描降至 9,846 次，adaptive 进一步降至 3,910 次。子问题复用主要缓解部分补查的路径重叠，尚不足以替代完整区间索引

##### 首达实验复核

[实验清单](../../../output/failure-reachability/refinement/arrival-manifest.json)记录输入清单、编译依赖、二进制及表格的 SHA-256。只复算统计时运行第一条命令。重新测量时先按前文恢复输入，再运行后续命令。重新测量结果写入单独目录

~~~sh
python3 src/failure_reachability/arrival_replay.py verify
base=cache/failure-reachability
python3 src/failure_reachability/arrival_replay.py run --cpus 0 1 2 3 4 5 \
  --curves "$base/curves-recheck" --cross "$base/cross-recheck" --paired "$base/effective-recheck" \
  --work "$base/arrival-recheck" --out "$base/arrival-recheck/results"
~~~

##### 计入建表后，首遍何时回本

在相同 34 条流上单独测量首次访问的累计总成本 $T(Q)=B+\sum_{i=1}^{Q}t_i$。每轮五法交错，各自重新建表，计时包括源行定位。沿原始顺序连续处理一次，读出 100、500、1,000、2,000、5,000、10,000、20,000、50,000 以及实际末档。超过流长的档位省略，重复流保留原序的重复请求。最终逐位置核对全部答案。共 156 个有效档位、3,900 条[逐轮计时](../../../output/failure-reachability/refinement/arrival-prefix-rounds.tsv)，同一路径各档共用一次建表

[十对方法的分段表](../../../output/failure-reachability/refinement/arrival-prefix.tsv)按同轮左法减右法计算总耗时差。某法至少赢 4/5 轮且差值中位数对其有利才算该档领先，下一可用档保持领先才确认。每段给出前一档、首次领先档、确认档和末档，空白确认档代表证据不足。胜轮数和总耗时差取段首，建表差单列。已确认的方向若被另一方向连续两档反超，则标记反转。所有未决段和仅一档的领先均保留

| Direct-Rank 的对照 | Direct-Rank 获确认 | 对照获确认 | 两方均未确认 |
| --- | ---: | ---: | ---: |
| dag-bi | 19 | 14 | 1 |
| reverse | 21 | 12 | 1 |
| endpoint | 21 | 12 | 1 |
| adaptive | 19 | 14 | 1 |

与 dag-bi 或 adaptive 比较，有确认结果的 33 条流均由建表较快的一方从 100 条起持续领先。LiveJournal 压力流仅有 96 条，无法得到下一档确认。十对方法中未观察到已确认后再被反向确认的情形

email 第 2 源组体现了补查策略如何改变回本区间。在半数翻转流中，Direct-Rank 比 endpoint 多付 0.839 ms 建表费，100 条时累计仍慢 0.721 ms，500 条时已快 1.894 ms，686 条时确认。重复流也在 $(100,500]$ 之间观察到领先方向切换，1,000 条时确认。对 reverse 也得到相同的两段结果。改用 adaptive 或 dag-bi 后，Direct-Rank 在这两条流分别到 686、1,280 条仍未收回建表差额。档位仅定位观测区间，无法据此推断更长流的交点

[测量协议](../../../output/failure-reachability/refinement/arrival-prefix-manifest.json)与[复算程序](../../../src/failure_reachability/arrival_prefix.py)独立于前文整流计时。离线核验运行第一条命令，重测沿用前文恢复的输入

~~~sh
python3 src/failure_reachability/arrival_prefix.py verify
base=cache/failure-reachability
python3 src/failure_reachability/arrival_prefix.py run --cpus 0 1 2 3 4 5 6 7 8 9 10 11 12 \
  --curves "$base/curves-recheck" --cross "$base/cross-recheck" --paired "$base/effective-recheck" \
  --work "$base/arrival-prefix-recheck" --out "$base/arrival-prefix-recheck/results"
~~~
