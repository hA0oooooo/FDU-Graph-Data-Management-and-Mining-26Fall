##### 问题

在静态有向无权图 $G$ 上固定一组源点。每次查询给出已建表的源点 $s$、目标 $t$、跳数上限 $k$ 和一条失效有向边 $e$，判断 $d_{G-e}(s,t)\le k$。方法的使用场景是一份索引在多个目标、故障和阈值之间反复使用

当前实现支持 $0\le k\le H\le 6$，其中 $H$ 是每个源点索引的构建上限。查询使用规范图的有向边 ID。超出跳数范围、源点不匹配或目标点与边 ID 越界时，索引抛出范围错误

##### 方法

假设原图从 $s$ 到 $t$ 有两条路 $s\to a\to t$ 和 $s\to b\to c\to t$。删除 $a\to t$ 后，两跳判定由真变假，三跳判定仍为真。只需记录 $a\to t$ 在两跳时会改变答案

令 $C_h(v)$ 是从源点 $s$ 到 $v$ 的所有至多 $h$ 跳游走共有的边集合。把非空游走按最后一条边分类，跳过上一层不可达的前驱

$$
C_h(v)=C_{h-1}(v)\cap
\bigcap_{\substack{a=(u,v)\\d_G(s,u)\le h-1}}\bigl(C_{h-1}(u)\cup\{a\}\bigr)
$$

初始时 $C_0(s)=\varnothing$，其余点不可达。若 $v$ 在旧层不可达，省略旧层项。若旧层和所有前驱均不可达，$v$ 仍不可达。删去游走中的环可以得到不更长的路径，同时保留对失效边的规避，因此用游走求出的必经边也适用于限跳路径判定

若 $v$ 首次在 $d$ 跳可达，之后 $C_h(v)$ 只会缩小。集合中每条边 $e$ 只需保存最后一次出现的层 $L_e$，它正好在 $d\le k\le L_e$ 时使答案翻转。候选只在前驱首次可达或其必经边集合收缩时继续传播，用一次源点传播为多个目标构建记录

##### 实验口径

| 项目 | 设置 |
| --- | --- |
| 数据 | 七张冻结真实有向图，每图选 12 个固定源点 |
| 故障 | 均匀抽边、原见证路径抽边、独立选出的最短路径抽边 |
| 查询 | 每源 86 条，各组 1,032 条，混合 $k=2,4,6$。热查询前用另一个独立流预热 |
| 资源 | 每组绑定一个物理核，48 GiB 进程地址空间上限，方法交错，冷热各重复五轮 |
| 正确性 | 同组复用同一正式流与真值，每轮逐条核对删边后的精确答案 |
| 冷启动 | 建立索引与处理首批 1,032 条请求的累计耗时，图读取和真值生成在计时外 |
| 热查询 | 预热后的正式流平均单条延迟，取五轮中位数。与辅助索引空间一起比较，公共图存储不计入索引大小 |

| 方法 | 比较机制 |
| --- | --- |
| direct-rank | 共同边收缩与翻转阈值区间，候选方法 |
| ssrp-separator | 单源替代距离的分离器机制，采用六跳有界实现 |
| dso-near-tail | 距离敏感索引的近尾排除机制，采用六跳有界实现 |
| esti-filter | 由固定版本 ESTI 作者实现过滤原图负例，再精确搜索删边图 |
| double-witness | 两棵最短路径树提供避障证据，必要时精确搜索 |
| cached-bfs | 按源点、故障边缓存距离球，孤立键使用点对搜索 |

两项替代距离基线为本任务的限跳适配。DISO 提供查询批量的参考。[SSRP](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ICALP.2020.81) · [距离敏感索引](https://www.cs.utexas.edu/~vlr/papers/sicomp08.pdf) · [ESTI 作者代码](https://github.com/YZ-Cai/ESTI/tree/d893a28de9bf8f407ed24ebefc973f973be1e923) · [DISO 实验](https://islab.kaist.ac.kr/chungcw/interJournal_papers/tkde%202021.pdf#page=11)

##### 七图短流结果

21 个图与负载配对组、126 项配置全部通过，共核验 1,300,320 次正式判定。direct-rank 在 19/21 组热查最快，21/21 组进入辅助空间与延迟前沿。Pokec 的独立路径负载从最快对照的 160.01 ns/条降至 67.42 ns/条，约快 2.37 倍

| 图 | 均匀故障冷启动降幅 | 原路径故障冷启动降幅 | 独立路径故障冷启动降幅 |
| --- | ---: | ---: | ---: |
| email-Eu-core | −674.6% | −116.3% | −132.6% |
| web-Google | −129.3% | +9.8% | +7.5% |
| cit-Patents | −38.2% | +45.0% | +45.0% |
| web-BerkStan | −392.2% | −93.6% | −65.1% |
| wiki-Talk | −13112.2% | −2014.2% | −2090.7% |
| soc-Pokec | −35651.7% | −496.3% | −493.7% |
| soc-LiveJournal1 | −27094.3% | −651.5% | −811.0% |

降幅按同组最快对照的逐轮配对结果取中位数，正值代表耗时下降。计入构建后，候选在 4/21 组更快，均匀故障为 0/7。cit-Patents 是唯一达到预设条件的图，原路径组降幅至少 15%、至少四轮胜出，且独立路径组也更快。固定源点的热查优势要与建表费用一起解释。后文用实测前缀计算每次建表需要服务多少请求 [回本区间](#匹配有效故障流的回本区间)

[验收覆盖](../../output/failure-reachability/coverage.tsv) · [构建及冷启动](../../output/failure-reachability/summary.tsv) · [热查询与空间](../../output/failure-reachability/pareto.tsv)

逐图逐负载保留原始五轮冷、热计时、验收、协议和请求与答案指纹，汇总表只在结果根目录保存一份。七图 21 组的正式流、预热流与真值指纹均已重建核对。只需复算总表时可直接使用发布的逐轮记录

~~~sh
python3 src/failure_reachability/compact_eval.py \
  --summarize-from output/failure-reachability --output cache/failure-reachability/tables
~~~

##### 构建归因

在 email-Eu-core、web-Google、cit-Patents 上，从原来 12 个源之外分别冻结两组互不重叠的 16 个源。每项用同一核交错运行五轮。各构建器产出的目标记录、按边 ID 排序的翻转区间和查询布局一致。SSRP 与 DSO 适配直接交出已发现点集，转换阶段跳过全图扫描。索引字节相同，时间差来自构建过程

| 图 | 变化传播较全扫的扫边降幅，两组 | 变化传播较全扫的配对建表降幅，两组 | 较最快替代距离适配的建表加速，两组 |
| --- | ---: | ---: | ---: |
| email-Eu-core | 67.8% / 63.4% | 48.3% / 43.0% | 6.65 / 7.46 倍 |
| web-Google | 16.6% / 13.8% | −1.7% / −7.6% | 4.33 / 4.62 倍 |
| cit-Patents | 56.6% / 30.9% | 3.0% / 3.9% | 4.50 / 4.52 倍 |

建表降幅取五个配对比值的中位数。加速比为对照与 Direct-Rank 的建表中位数之比，对照包含距离建表和同布局转换。稀疏中间状态在 web-Google 和 cit-Patents 上贡献更大。在 email-Eu-core 上，变化传播是主要收益，稠密中间状态与稀疏中间状态的变化版本时间接近

提前停止合并旧层空证书在合成枢纽图减少 50.0% 的合并并缩短建表约 12.7%。在 email-Eu-core，它减少 65.5%–73.5% 的合并，建表中位数反而增加 17.3%–23.9%。默认实现保持原传播路径

##### 故障负载与回本

每组用原图与删边图的独立限跳 BFS 构造真值。条件故障组固定同一批 $(s,t,k)$，替换故障边以产生约 0%、25%、50% 的答案翻转。六个 50% 组实际有 404–1,000 条不重复请求，翻转 202–500 次。均匀抽样的六个 10,000 条前缀均为零翻转。web-Google 与 cit-Patents 的这些前缀在原图上已几乎全部超过查询跳数

| 图 | 10,000 条均匀请求，Direct-Rank 总耗时，两组 | 最快在线或分组对照总耗时，两组 |
| --- | ---: | ---: |
| email-Eu-core | 2.68 / 3.23 ms | 1.71 / 2.16 ms，双向限深 BFS |
| web-Google | 22.96 / 27.76 ms | 25.72 / 25.84 ms，双向限深 BFS |
| cit-Patents | 23.90 / 30.52 ms | 10.29 / 28.79 ms，分组 BFS / 双向限深 BFS |

各组从同一流取 100、1,000、10,000 条前缀，时间包括方法初始化、建表和查询，公共图载入与真值生成在计时外。10,000 条时只有 web-Google 第一组领先，交叉点在 1,000 到 10,000 条之间。故障键集中到每组 16 个时，知道整个批次的分组 BFS 在 web-Google 与 cit-Patents 的四组中均领先。在线缓存始终只使用已到达的请求，分组 BFS 允许看到整个批次

50% 翻转组中，Direct-Rank 预热后的索引核为 13–73 ns/条，包含源行定位的接口为 38–109 ns/条，均为五轮批平均的中位数。现有证据支持固定源、六跳内的低延迟热查和特定结构上的建表收益。含构建的优势依赖查询数量、负载组成和故障键复用

##### 小规模复跑

在 Linux 仓库根目录执行，指定三个可用且互不共享物理核的 CPU 编号。实验覆盖三张图的六个源点组、四种合成结构和每项五轮测量。每进程的地址空间上限为 8 GiB，结果写入独立目录。查询索引空间与在线工作区分别计量

~~~sh
python3 src/failure_reachability/review_eval.py --cpus 0 1 2 \
  --output cache/failure-reachability/attribution
~~~

入口保存图、源点池和请求文件的指纹，以及源码快照、编译选项、二进制指纹、覆盖和逐轮时间。正式七图主表保留原五轮的协议，新的正式入口会核对源码、编译器、图、源池与 ESTI 库指纹后才复用另一次复跑结果

##### 热查询与构建的比较对象

[正确性与复杂度](failure-reachability-theory.md) 给出必经边递推、阈值区间等价、变化传播上界和实现代价。[适用范围与失利分析](failure-reachability-limitations.md) 记录对照口径、已观测的坏例和待核验机制

每组 1,032 条的协议中，若对照集合限定为两种原生限跳替代距离适配，Direct-Rank 在 19/21 组热查领先，逐组相对较快适配的加速比中位数为 1.48 倍。计入构建后在 21/21 组领先，各组总时间中位数之比为 3.55–7.04 倍。上一节的 4/21 将在线与缓存搜索纳入同组最快对照。两种比较分别回答精确故障索引如何取舍和在短批量下是否值得预建。较长请求流和单源的实测区间见后文。[热查询表](../../output/failure-reachability/pareto.tsv) · [构建和冷启动表](../../output/failure-reachability/summary.tsv)

##### 三种替代距离对照下的构建归因

加入按受影响最短路树子树修复的 `subtree-repair`。它从最后进入子树的边初始化替代距离，并在受影响子树内分层传播。它与另两种适配一样返回精确的有界替代距离，支持原生表查询，也可输出 Direct-Rank 的同一组阈值记录。独立删边 BFS 核验了 40,496,708 次判定，覆盖穷举、随机图、环、自环、平行边、树外失效边和六跳边界

| 图 | Direct-Rank 建表，两组 ms | 子树修复同布局建表，两组 ms | Direct-Rank 加速 |
| --- | ---: | ---: | ---: |
| email-Eu-core | 3.556 / 3.328 | 11.651 / 10.561 | 3.28 / 3.17 倍 |
| web-Google | 23.366 / 27.671 | 90.284 / 97.069 | 3.86 / 3.51 倍 |
| cit-Patents | 25.114 / 30.255 | 116.841 / 132.517 | 4.65 / 4.38 倍 |

三图六组各 16 源、八个构建变体、五轮交错计时和一个诊断轮。每组的索引字节数和规范化记录摘要均一致，且与此前冻结摘要相同。子树修复在六组均为三种替代距离适配中最快的一种。上表固定最终查询容器，计入同布局转换。子树修复在 web-Google 两组的转换耗时为 7.22 和 8.26 ms，其余四组不超过 4.97 ms。即使扣除转换，先求替代距离的构建仍更慢

##### 阈值记录与目标目录消融

每层证书与原版共用同一个目标目录和源行映射。它从同一批区间证书展开为每层边 ID 和偏移，逐目标、逐层验证等价后再计时。两种表示均在自然流、高翻转流和故障键重复流上测量。下表时延为高翻转流、含源行定位的预热批平均的五轮中位数

| 图 | 每层证书 / 区间表示的常驻字节比例，两组 | 区间完整接口，两组 ns/条 | 每层完整接口，两组 ns/条 |
| --- | ---: | ---: | ---: |
| email-Eu-core | 47.8% / 50.2% | 10.71 / 12.02 | 13.64 / 13.72 |
| web-Google | 97.7% / 93.8% | 13.68 / 13.91 | 17.27 / 16.65 |
| cit-Patents | 100.1% / 100.4% | 10.22 / 11.69 | 12.63 / 13.91 |

区间的显式边条目更少，高翻转时六组查找时间均较低。email-Eu-core 有大量短或空证书，每层表示的可变长边池省去了固定记录的空槽，因此实际占用更小。物理空间由边条目、目录、固定记录和容器容量共同决定。转换测量从预建的记录开始，直接建表开销需另外测量

##### 长查询流 · 强索引累计成本与在线回本

在同一三图六组 16 源基础上，为每组生成新的 50,000 条不重复自然请求，同时测量约 50% 翻转的条件压力流和重复故障键流。18 个实验单元用同一输入比较九种方法，五轮计时，由独立限跳删边 BFS 逐条验真。每轮的可见请求不同于预热请求。强索引用原生查询布局，包含完整的源行定位；批量分组的排序和恢复答复顺序计入总成本

| 图 | 50,000 条 Direct-Rank 累计时间，两组 ms | 最快原生替代距离索引，两组 ms | 对最强在线参照的稳定回本区间，两组 |
| --- | ---: | ---: | --- |
| email-Eu-core | 4.415 / 5.894 | 9.361 / 13.138 | (20,000, 30,000] / (15,000, 20,000] |
| web-Google | 25.246 / 27.160 | 95.874 / 100.132 | (5,000, 10,000] / (5,000, 10,000] |
| cit-Patents | 25.191 / 31.559 | 164.522 / 182.981 | (5,000, 10,000] / (10,000, 15,000] |

回本区间取每轮最短的对照累计时间，至少四轮领先且配对中位差小于零，并由下一档重复确认。三种原生故障索引的累计时间中，Direct-Rank 在六组自然流的首个 100 条检查点已全部领先，并在 1,000 条得到确认。这个结果回答同任务索引的累计成本。在线参照包括双向限深 BFS、固定容量 LRU、ESTI 过滤和双见证，回答相对于不建立完整故障索引的方案何时值得投入。分组 BFS 另作整批可见的参照

cit-Patents 第一组的批量场景单独扩至 100,000 条，逐字节保留原 50,000 条前缀并复用同一二进制。30,000 条时，原测 Direct-Rank 对批量对照只胜一轮，复测胜四轮。50,000 条时两次均五轮全胜，100,000 条时再次五轮全胜，累计中位数为 26.59 对 84.40 ms。因此两次都支持的保守回本区间为 $(30{,}000,50{,}000]$。其他五组的批量区间与上表在线区间相同

在四种原生故障索引的预热完整接口上，Direct-Rank 自然流领先 5/6 组，高翻转流领先 2/6 组，重复键流领先 0/6 组。自然流上的 Direct-Rank 为 26.37–40.42 ns/条，较最快原生对照的逐组加速比中位数约 1.08 倍。18 组中合计热查领先 7 组。与建表实验合看，当前较稳的优势是建立精确阈值索引的费用及由此带来的累计成本优势

另从每图原来未使用的源候选中独立抽取两个 8 源组，每组测 5,000 条自然请求并测实际可生成的翻转压力流，共 12 个单元、840 条计时记录全部通过。Direct-Rank 建表相对最快原生替代距离索引快 2.61–4.60 倍，12 组的累计成本均领先三种强索引，单看预热查询只在 3/12 组领先。受影响请求、重复键和缓存复用是热查询结论需要注明的条件

##### 复跑入口

在项目根目录、已有规范图和 ESTI 库的 Linux 环境运行。CPU 编号用实际物理拓扑替换。长流实验、先前三图冻结源点和表示消融各写入独立目录。新实验继续核对规范图、请求和真值文件、源码及二进制的指纹

~~~sh
python3 src/baselines/esti/fault_filter.py
python3 src/failure_reachability/break_even.py --cpus 0 1 2 \
  --output cache/failure-reachability/break-even/curves
python3 src/failure_reachability/representation_eval.py --cpus 0 1 2 3 4 \
  --output cache/failure-reachability/break-even/representation
~~~

表示消融读取三图的冻结源组和负载 `cache/failure-reachability/review-validation/paired/`。从干净目录复跑时，先用前述 `review_eval.py --cpus 0 1 2 --output cache/failure-reachability/review-validation/paired` 生成输入。[子树修复测试](../../tests/failure_subtree.cpp)

##### 归因与使用边界

构建归因增加了一个更严格的对照。原版跨源复用构建器，三种替代距离适配目前按源重建工作区。让 Direct-Rank 也对每个源新建同一构建器，仍在三图六组使用相同的规范记录和最终容器，而最快的替代距离对照仍为子树修复。六组新建 Direct-Rank 的建表速度为其 2.27–3.34 倍。cit-Patents 第 1 组复用工作区需 24.48 ms，逐源新建需 51.45 ms，子树修复需 117.03 ms。初始化复用解释一部分收益，其余优势在逐源新建时仍存在

查询归因把同一个子树修复替代距离表分别交给原生树路径回溯与精确例外哈希。哈希用相同的目标寻址和原距离，只把真正改变答案的故障写入，构建时间另计。三种方法在计时区间内共享相同的源行定位与查询域检查。web-Google 两组高翻转流中，回溯分别为 13.12 和 14.10 ns/条，直接例外查找为 14.52 和 14.12 ns/条，Direct-Rank 为 14.88 和 14.89 ns/条。cit-Patents 第二组的回溯为 19.30 ns/条，例外查找为 17.32 ns/条。数值为五轮短流预热回放的批均值，三种布局均逐条核对独立删边真值。查询容器与图结构可影响原生热查排名，构建归因仍由同布局表承担

固定各图同一 16 源和 1,000 条 `k=2` 请求，再比较 `H=2,4,6`。web-Google 的建表中位数约 5.29、11.30、31.92 ms，索引随半径扩张由约 2.67 MB 增至 4.35 MB。cit-Patents 建表约 24.15、24.25、24.69 ms，成品约 11.33–11.38 MB，固定目录和初始化占据更多成本。这个实验隔离了可预知查询预算对建表的影响

复算 email-Eu-core 与 cit-Patents 的同一 5,000 条请求前缀时，输入和答案指纹与原始回执一致，四种索引逐条通过。[工作区复用](../../output/failure-reachability/showcase/workspace-control.tsv) · [故障查找](../../output/failure-reachability/showcase/fault-lookup.tsv) · [构建上限](../../output/failure-reachability/showcase/horizon.tsv)

##### 匹配有效故障的回本

在 email-Eu-core 和 web-Google 各取两个冻结源组。通过同一源点、原距离、跳数与候选树边层级中的目标互换，构造 0% 与 50% 两档故障。保持 $(s,t,k)$ 多重集与有序 $(s,e)$ 序列完全相同，独立删边 BFS 重新标注每条请求。键聚簇对照另对同一条 50% 流排序，只在相同请求集合的终点比较，避免短前缀换了构成

| 图与组 | 独立请求 / 答案翻转 | Direct-Rank 总成本 | 最快原生故障索引总成本 | 双向搜索总成本 |
| --- | ---: | ---: | ---: | ---: |
| email-Eu-core 1 | 7,168 / 3,584 | 2.903 ms | 7.562 ms | 1.602 ms |
| email-Eu-core 2 | 7,700 / 3,850 | 3.878 ms | 9.923 ms | 2.076 ms |
| web-Google 1 | 10,000 / 5,000 | 25.555 ms | 99.388 ms | 96.277 ms |
| web-Google 2 | 10,000 / 5,000 | 26.890 ms | 102.675 ms | 130.425 ms |

表中为 50% 翻转档的末尾请求量，包含原生索引或搜索方案的必要初始化。email 两组没有在可用相异样本数内摊薄相对于双向搜索的建表成本。web-Google 两组在 1,000 条仍落后，在 5,000 和 10,000 条均领先。两档保持故障键的顺序相同，目标访问顺序仍可能变化。将同一条 50% 流聚簇后可单独观察故障键复用行为。email 第一组 0% 与 50% 原顺序的 LRU 均命中 51 次，排序后处理同一批 50% 请求则命中 4,229 次。压力流主要来自跳数临界附近，不能视为实际故障率。分层与原始键审计见 `cache/failure-reachability/showcase/faults/paired/`

##### 四图留出确认

新增四张图的源从既有 64 源池中抽取，与各图最初发表表格的 12 源不相交。三个图用四源，soc-LiveJournal1 主表用一源，另用四源测容量。各单元的四种索引读同一份图、源和查询，以独立删边限跳 BFS 核验答案。每轮使用 64 条不重叠请求预热。在单物理核、8 GiB 进程地址空间上限下交错跑五轮。不同图的源数和查询数各有区别，配对比值只在同图同负载内解释

| 图 | 自然流请求 / 翻转 | 约 50% 压力流请求 / 翻转 | 建表加查询加速，自然 / 压力 | 预热查询领先，自然 / 压力 |
| --- | ---: | ---: | ---: | --- |
| web-BerkStan | 1,000 / 0 | 312 / 156 | 2.98× / 2.95× | 否 / 否 |
| soc-Pokec | 1,000 / 0 | 382 / 192 | 3.97× / 4.16× | 是 / 是 |
| soc-LiveJournal1 | 512 / 0 | 96 / 48 | 3.52× / 3.50× | 否 / 否 |
| wiki-Talk | 1,000 / 0 | 随机组无匹配样本 | 2.84× / — | 否 / — |

加速是相对总时间中位数最低的原生精确索引，对同轮求比值后取五轮中位数。七个可测单元均在五轮中领先全部三种故障索引。最接近实际部署的效应仍需要以查询量、故障键复用和是否保留索引来解释。短压力池主要检验正确性与受控故障对排序的影响。空间同样有取舍，soc-Pokec 的 Direct-Rank 索引约 199.32 MiB，累计最快的对照约 112.20 MiB。在这两档短查询批次上都快，不能据此把更大索引算成空间优势

wiki-Talk 单列按拓扑支持选源的补充组，两个冻结探测中有六跳可达目标的源配两个零支持源。192 条相异请求中 96 条翻转。Direct-Rank 的总成本和热查均领先，对最快原生索引的累计加速为 1.63×。它验证了该图在有足够负载支持时能比较故障响应，抽样条件与主表不同。原随机组的缺口保留在覆盖表中。[逐方法结果](../../output/failure-reachability/showcase/indexed.tsv) · [覆盖及配对效应](../../output/failure-reachability/showcase/)

##### 实验结果复查

先按 [数据准备说明](../workflow/datasets.md) 构建规范图。下面的两项可用新路径分别复跑四图原生索引及代表图匹配故障负载，后者的 CPU 编号替换为当前环境中不同物理核的编号。四图脚本默认从进程允许的 CPU 中选不同物理核，也支持用 --cpus 显式指定。复跑源码与正式原始回执的摘要分开记录，时间以同轮比值比较

~~~sh
python3 src/failure_reachability/showcase_cross.py \
  --out cache/failure-reachability/cross-recheck
python3 src/baselines/esti/fault_filter.py
python3 src/failure_reachability/showcase_faults.py --cpus 0 1 \
  --output cache/failure-reachability/effective-recheck
~~~

[正确性与复杂度](failure-reachability-theory.md) · [坏例与局限](failure-reachability-limitations.md)

##### 加强局部修复后的同布局建表

Direct-Rank 在同一个源上计算所有目标的必经边随跳数的变化。作为更强的对照，支持修复在最短路 DAG 上找出删边后失去全部最短前驱的点，只对这些点求替代距离。它和原子树修复、SSRP 分离器、DSO 近尾四种对照全部输出与 Direct-Rank 相同的记录，并使用相同的 RankRow 查询结构。验证包含所有四点无自环有向图、有自环或平行边的用例与 120 张随机图，合计 19,047,525 次单边故障判定与独立无界删边 BFS 一致 [精确性检验](../../tests/failure_support_repair.cpp) · [等式与证明](failure-reachability-theory.md)

新实验测单个源从零建表。每张图在计时前锁定两个历史源和两个留出源，单元内五种构建方式轮换顺序，各自单独启动子进程，五轮均绑定同一物理核、8 GiB 地址空间。共同图读取在计时外，专属初始化、构建、结果转换和临时结构释放计入建表。从独立的计数轮核对五种方法每个目标的规范记录指纹与有效载荷字节。下表加速为同轮最快对照方法与 Direct-Rank 耗时之比的中位数，对照方法先按该源的五轮总建表时间中位数确定 [源点与图指纹](../../output/failure-reachability/refinement/mechanism-inputs.tsv) · [逐源结果](../../output/failure-reachability/refinement/mechanism-effects.tsv)

| 图 | 源数 / 可达其他顶点的源 | 四个源相对最快对照的加速范围 | 一个有传播的源：Direct-Rank / 支持修复 / 原子树 |
| --- | ---: | ---: | --- |
| email-Eu-core | 4 / 3 | 1.20–1.73 倍 | 留出源 302，0.370 / 0.531 / 0.989 ms |
| web-Google | 4 / 2 | 1.70–2.49 倍 | 留出源 635078，14.79 / 37.19 / 45.54 ms |
| soc-Pokec | 4 / 3 | 1.73–2.55 倍 | 留出源 455220，946.60 / 1,758.15 / 3,617.87 ms |

十二源各五轮均领先四个对照。四个源只能到达自己，传播扫描为零，时间差反映初始化和结果布局开销。八个非平凡源的配对加速比为 1.41–2.55 倍，中位数 1.76 倍。六个留出源中三个只到达自己。这里的样本单位是源，每个源上五次计时描述该单元的波动。原有 2.27–3.34 倍结果使用三张图的多源组和先前的对照，不把两批的差异都归因于新的剪枝

##### 等长绕路怎样改变排名

受控图有六层，每层宽度为 $w$，共 $1+6w$ 个顶点和 $11w$ 条边。每个顶点保留一条最短树路径，把同层附加边换到下一层能增加等长绕路，同时保持点数、边数、出度和源到各点的原距离。取 $w=192,768$。在全部附加边为侧向边时，Direct-Rank 在两个宽度的五轮均领先；全部换成向前的等长边后，支持修复在两个宽度的五轮均领先。另一个物理核独立再跑五轮，两端的排名均复现 [两批独立计时](../../output/failure-reachability/refinement/mechanism-layer-check.tsv)

宽度 768 时，侧向结构的支持修复需要处理 16,128 个故障与目标对，向前结构只剩 768 个，桶内出边扩展降至零。两种构建的首批中位时间分别由侧向结构上的 0.623 / 0.817 ms 变为向前结构上的 0.387 / 0.310 ms（Direct-Rank / 支持修复）。在只把两层边换成向前边的中间结构中，排名还依赖宽度与换边位置；宽度 192、只在末两层换边的配对比值，两次独立观测分别为 1.00 和 1.05 左右，差异接近运行波动。源局部结构可以解释一部分性能变化，单一的整图边密度无法区分这些例子

对 Pokec 留出源 455220，Direct-Rank 扫描约 3,693 万个邻接条目。加强版为构造 BFS 与距离 DAG 各遍历约 2,940 万条边，另计支持传播、边界与修复，总计约 1.17 亿次访问。原子树修复的候选目标对数从约 440 万收缩为真正受影响的 171 万对，足以缩短修复时间。支持计数、数组初始化和不同行为的随机访存也需要时间，邻接访问比不能直接换算成加速比 [故障工作量与阶段诊断](../../output/failure-reachability/refinement/subtree-work.tsv)

##### 复跑同布局实验

在仓库根目录准备七图规范数据，使用 Python 3.11+ 和支持 C++20 的 GCC。下面给出一套可重建的目录。各 CPU 编号需换为当前允许集合中的独立物理核。实测中三张真实图在不同核上并行，单个源内部始终由一个子进程使用单核，五种方法交错执行。结果表中 round 为 −1 的行为诊断，阶段耗时与带统计的总时间只在这一轮解释。源行的 index_bytes 是所有构建器共用的记录载荷，原生索引组级的空间定义另见空间分析

~~~sh
work=cache/failure-reachability/mechanism-recheck
mkdir -p "$work/independent-layered"
g++ -O3 -std=c++20 -Wall -Wextra -Werror src/failure_reachability/mechanism.cpp -o "$work/mechanism"
cp "$work/mechanism" "$work/independent-layered/mechanism"
python3 src/failure_reachability/mechanism.py synthetic --work "$work" --cpu 0
python3 src/failure_reachability/mechanism.py synthetic --work "$work/independent-layered" --cpu 1
python3 src/failure_reachability/mechanism.py email-Eu-core --work "$work" --cpu 0
python3 src/failure_reachability/mechanism.py web-Google --work "$work" --cpu 1
python3 src/failure_reachability/mechanism.py soc-Pokec --work "$work" --cpu 2
python3 src/failure_reachability/mechanism.py summarize --work "$work" \
  --layer-repeat "$work/independent-layered" --out "$work/tables"
~~~

[完整逐轮结果](../../output/failure-reachability/refinement/mechanism-rounds.tsv) · [两种修复方式的工作量](../../output/failure-reachability/refinement/subtree-work.tsv) · [空间代价](failure-reachability-limitations.md#成品空间与实际查询路径)

##### 匹配有效故障流的回本区间

以原始累计成本为准，每个档位在同组同轮比较建表和请求的总耗时。在线组取四种逐条算法中总时间中位数最小者，整批组额外允许按故障键分组。连续两个实测档位均满足五轮至少四胜、差值中位数为负时，将首次达标的档位记为回本区间上端。括号内是相邻的实测请求数。每条独立流与原流保持同一组 16 个源，其源、目标、阈值三元组与原流不重叠，各 10,000 条含 5,000 次翻转 [配对累计曲线](../../output/failure-reachability/refinement/crossover-curves.tsv)

| 每次建表的源与请求条件 | 相对在线及整批对照的实测回本区间 |
| --- | --- |
| web-Google，16 源，第一组 | 原流回放 $(2000,3500]$，独立流 $(1000,2000]$。2,000 条分别胜 3/5 和 4/5 轮 |
| web-Google，16 源，第二组 | 两条流均为 $(1000,2000]$ |
| email-Eu-core，16 源，两组 | 在 7,168、7,700 条相异请求处仍未达标。按原流末档的平均查询节省线性外推，对双向搜索约需 1.45 万、1.62 万条，均超出已观测支持 |
| web-Google，只建源 679830 | $(500,1000]$。500 条胜 3/5 轮，到 1,000 和 2,208 条均胜 5/5 轮，末档累计约 8.11 对 19.90 ms |
| email-Eu-core，只建源 84 | 全部 600 条时五轮均由在线对照领先，累计约 0.240 对 0.129 ms |

单源按原流中相异请求数最多选取，过滤后保持顺序，实际翻转数为 1,116/2,208 和 306/600。这两例直接测量各建一源的费用，不能用组级区间除以 16 代替。在决定建原生索引的场景，上述单源和 Google 两组混合翻转流在预设首档 100 条即领先三个原生索引，并在下一档确认。支持修复属于相同最终布局的建表对照，只纳入前文的构建实验。对双向搜索用旧流五轮的建表差除以末档平均每请求耗时之差，web-Google 两组的线性预测约为 2,362 和 1,751 条，第一组处在请求构成能改变胜负的范围。两张图的差异限制了对业务查询率与故障分布的外推 [组级区间](../../output/failure-reachability/refinement/crossover.tsv) · [单源区间](../../output/failure-reachability/refinement/source-crossover.tsv)

在已有匹配故障负载与冻结二进制的工作树里，可分别运行 crossover_refine.py、source_crossover.py 和 space_diagnostics.py。前两项测新前缀及单源，第三项重建按源占用和访问路径。各入口支持 --help 和独立缓存、结果路径，复跑应使用新缓存目录。首次生成匹配故障负载参照前文的 showcase_faults.py 入口

##### 紧凑记录能否同时节省空间和查询时间

Direct-Rank 已经为同一目标合并了多个跳数的答案，原成品仍为每个目标预留六条故障区间。这里改变的是同一份精确证书的内存布局。一个目标只有一条区间时，把失效边 ID 和末次有效层写入目标自己的 8 字节描述符；有多条时，描述符保存尾池偏移。在窄边 ID 域中把每条尾记录合为一个 32 位值。稀疏或稠密目录、传播与源点选择相同。原生构建直接从传播终态输出；另一条对照先逐源生成原成品再转换。初始记录的计算仍需工作空间，最终索引字节和构建期间峰值分别测量 [实现](../../src/failure_reachability/inline_records.hpp) · [正确性、反例与精确容量预测](failure-reachability-theory.md#在传播前预测每个目标的证书条数与索引大小)

主试验选定 email 两个 16 源组及 Pokec 四源组，门槛为每组索引至少缩小 30%，独立自然与压力流在两批五轮的配对热查耗时中位比均不超过 1.10。门槛是预先选定的工程容差，五轮比值描述计时波动，不能充当对新图的统计等效性检验。每组用新种子生成请求，在同一源组内对历史请求、各确认流和预热流检查四元组交集，三个主要组共得到 4,312 条相异的留出查询。压力流主动构造会翻转的请求；自然流的三个留出组均零翻转。下表的耗时比为紧凑 / 定长，小于 1 表示紧凑更快。两批在相同请求上重新计时，重复访问只增加受测访问次数。每个布局子进程继承共同定长行，候选再转换成相应布局，因此表中索引字节只统计被查询的成品；原生单布局实验另测峰值和首次访问

| 既定源组 | 固定 / 紧凑索引，字节 | 节省 | 独立自然热查比，两批 | 独立压力热查比，两批 | 原生建表后首次遍历，自然 / 压力 |
| --- | ---: | ---: | ---: | ---: | ---: |
| email 第一组 | 420,864 / 129,348 | 69.3% | 0.908 / 0.892 | 0.829 / 1.043 | 1.079 / 1.022 |
| email 第二组 | 484,736 / 153,940 | 68.2% | 0.735 / 0.736 | 0.996 / 1.052 | 0.988 / 0.998 |
| Pokec | 208,999,312 / 81,629,760 | 60.9% | 1.056 / 1.077 | 1.318 / 1.286 | 1.128 / 1.456 |

email 两组通过预设门槛，Pokec 压力流两批均未通过，因此正式默认实现保留定长记录。首次遍历另开新进程，每种方法只保留本方法的原生索引，用相异请求预热后将留出请求逐条写回答案缓冲。Pokec 压力流两种布局的五轮中位数为 72.9 与 106.6 ns/条。反复回放小批请求与第一次访问不同目标是两种使用条件。上述数据描述固定源组和生成器的请求分布，不能估计线上用户流量或单请求尾延迟 [预设门槛与逐批结果](../../output/failure-reachability/inline/layout-gate.tsv) · [原生首次遍历](../../output/failure-reachability/inline/native-first-pass.tsv)

##### 消融与原生构建

单区间是否内联、尾池字段是否合并形成四格实验，另保留定长和此前的分列变长实现。在 Pokec 的 363 条相异留出压力请求中，177 条翻转，350 条进入多区间尾池，只有 13 条可以在描述符中完成单区间判断；320 条自然请求中只有 44 条进入尾池。在同一压力流上，两开关全关的分池实现已是定长的 1.189 / 1.174 倍。相对于分池实现，仅加内联的配对耗时比为 1.033 / 1.037，仅合并字段为 1.056 / 1.058。也就是说，回退中相当一部分在把记录拆到尾池时就已出现，两项细化分别也没有改善这组的热查。email 第一组压力流同样有 365/412 条进入尾池，却通过时延门槛。请求分层揭示的是每种代码路径被使用多少次，无法单独判定缓存缺失或处理器指令的耗时占比 [四格配对对照](../../output/failure-reachability/inline/layout-factorial.tsv) · [查询分层](../../output/failure-reachability/inline/layout-paths.tsv)

在七张图的九个构建组上，直接输出紧凑记录与定长的五轮配对建表耗时中位比为 0.980–1.033。Pokec 的两者约为 3.85 与 3.79 秒；原生紧凑、逐源转换和原定长的进程峰值分别为 455,152、505,632、609,520 KiB，包含共同的驻留图与构建工作区。以变更编码的方式缩小最终产物，并没有按相同比例缩短建表时间。稀疏源也可能主要受目录大小支配：随机 Wiki 四源都只到达自身，紧凑布局总共省 64 字节；同一拓扑的活跃四源节省约 49.9%。全布局计时覆盖七图十一源组，随机 Wiki 缺少匹配压力请求，活跃 Wiki 是单列压力诊断 [构建与峰值](../../output/failure-reachability/inline/construction.tsv) · [七图覆盖](../../output/failure-reachability/inline/layout-support.tsv) · [逐布局结果](../../output/failure-reachability/inline/layout-summary.tsv)

##### 相同查询的访问顺序

同一份压力流中，查询本身和查询抵达索引的先后次序可以分开控制。两边都显式存储 32 份请求，每个四元组出现 32 次，一边循环同一排列，另一边使用 32 个各自打乱的排列。使用同一个计时内核做源定位和答案写出，每种布局单独原生建表。每个源组用两套互不重叠的 32 个排列，在相同二进制上分别复核五轮。选的是最先观察到问题的 Pokec 和作为参照的 email 第一组，结论限于这两个留出压力流

| 源组 | 同一排列，紧凑 / 定长 | 不同排列，紧凑 / 定长 | 访序交互比，两批 |
| --- | ---: | ---: | ---: |
| Pokec 四源，363 条相异请求 | 1.264 / 1.265 | 1.046 / 1.043 | 0.830 / 0.836 |
| email 第一组，412 条相异请求 | 1.167 / 1.162 | 0.997 / 0.978 | 0.855 / 0.836 |

交互比是在同轮比较变序后的布局比与重复排列时的布局比。两图各十轮均小于 1。首批中，排列变化使 Pokec 定长和紧凑的绝对耗时分别上升约 3.55 倍和 2.92 倍，故两个布局之间的差距反而缩小。可归因到实验控制的访问次序；未测硬件性能计数器，不能把这个效应进一步分摊给缓存或分支预测。即使图、请求频率和翻转比例均固定，用同一小批反复回放仍可能给出不同的布局排序或差距。这个追加实验保留最初的晋级判定 [两组种子的结果](../../output/failure-reachability/inline/order.tsv) · [逐轮配对与交互](../../output/failure-reachability/inline/order-pairs.tsv)

##### Pokec 上与原生替代距离索引同场比较

紧凑布局在 Pokec 上慢于定长版，还需要问它与故障查询的其他索引相比如何。固定四源、相异预热 64 条、独立压力请求 363 条（177 条翻转），比较三种成品。每轮每种方法单独建表并只保留自己的索引。三者都定位源点、校验源、目标、故障边和阈值、写回答案并逐条核对；首次遍历之后在同一压力流上热回放。数字为五轮中位数，索引空间包括源目录、行对象和为记录分配的容量，单位 MB 为十进制

| 原生成品 | 索引 MB | 建表秒数 | 首次遍历 ns/条 | 重复热查 ns/条 |
| --- | ---: | ---: | ---: | ---: |
| Direct-Rank 定长 | 209.00 | 3.387 | 72.83 | 6.63 |
| Direct-Rank 紧凑 | 81.63 | 3.393 | 103.22 | 8.17 |
| 子树修复替代距离表 | 117.65 | 14.031 | 125.50 | 9.62 |

在这个源组和压力流上，紧凑成品比原生子树修复索引小 30.6%，重复热查的每条耗时低约 15.1%，建表时间约为其四分之一。定长成品热查最快，紧凑成品最小，因此两种 Direct-Rank 布局在本组三种被测实现的空间–时延平面上均非支配。五轮波动、其他图及其他请求分布需要分别检验 [五轮计时](../../output/failure-reachability/inline/peer-rounds.tsv) · [同口径空间与时延](../../output/failure-reachability/inline/peer.tsv)

另外实际运行了分离器 SSRP 和近尾 DSO 两种限跳构建器。三种替代距离表共用同一个查询实现；对这个四源组逐项核对目标目录、父指针、入边、原距离和六个故障距离，保留容量相等。再把替代表解码成 8,825,240 个有效区间，与 Direct-Rank 在全部 6,531,212 个源与目标位置上核对一致。上表的建表与查询耗时分别属于表中三行；分离器与近尾构建器的原生存储等价性有直接验证，本次不把代表实现的时间填到那两种构建器名下 [逐源等价核对](../../output/failure-reachability/inline/peer-equivalence.tsv) · [校验与实现边界](../../output/failure-reachability/inline/peer.json)

##### 复查记录布局实验

从发布的逐轮表可直接重算各组的查询时延、空间收益、四格消融及晋级判定。运行下列命令将复算表写入独立目录

~~~sh
python3 src/failure_reachability/inline_eval.py audit --out cache/failure-reachability/inline/layout-audit
~~~

公开清单给出规范图指纹、有序源 ID、生成种子、抽样规则及每条流的文件指纹。图按数据准备说明放到相对目录后，可以只生成某个源组的请求和独立删边搜索答案。下面复跑 email 第一组，CPU 号选本机允许的一颗物理核。下列计时写入缓存中的 restored 源组目录。索引大小、规范证书与真值应一致，时钟读数随运行环境变化 [输入清单](../../output/failure-reachability/inline/layout-inputs.json) · [布局复跑入口](../../src/failure_reachability/inline_eval.py)

~~~sh
cpu=0
case_id=email-Eu-core-1
src=src/failure_reachability
python3 "$src/inline_eval.py" restore "$case_id" --cpu "$cpu"
python3 "$src/inline_eval.py" build
python3 "$src/inline_eval.py" measure "$case_id" --cpu "$cpu" --restored
~~~

下面三个程序分别测九组原生建表试验中的一个单元、在已建索引上首次遍历独立请求，以及独立预测同源四种布局的容量。前两项要求目标 TSV 为新文件。单组首次遍历只适用于有独立自然流与压力流的三个主要源组。用于本轮统计的驱动分别为 inline_build.py、inline_first_pass.py、certificate_profile.py；直接调用底层入口可以从公开清单恢复的同组输入核验单元

~~~sh
inputs=cache/failure-reachability/inline/restored/email-Eu-core-1
out=$(mktemp -d)
edges=dataset/prepared/email-Eu-core.edges
n=$(python3 -c 'import json; print(json.load(open("dataset/frozen/email-Eu-core.json"))["nodes"])')
for program in inline_build inline_first_pass certificate_profile; do
  g++ -O3 -std=c++20 -Wall -Wextra -Werror "$src/$program.cpp" -o "$out/$program"
done
taskset -c "$cpu" prlimit --as=8589934592 -- "$out/inline_build" "$n" "$edges" "$inputs/sources.txt" "$out/build.tsv"
taskset -c "$cpu" prlimit --as=8589934592 -- "$out/inline_first_pass" "$n" "$edges" "$inputs/sources.txt" \
  "$inputs/warm.tsv" "$inputs/holdout-natural.tsv" "$inputs/holdout-flip-50.tsv" "$out/first-pass.tsv"
taskset -c "$cpu" prlimit --as=8589934592 -- "$out/certificate_profile" "$n" "$edges" "$inputs/sources.txt" > "$out/profile.tsv"
~~~

##### 新源盲测的同布局构建

每张开发图取 12 个正出度新源，三张确认图各取 8 个，按正出度中位数分层并排除已知历史源；每图另测一个零出度源。直接传播、支持修复、子树修复都生成相同的定长 RankRow。独立诊断轮核对六图 66 个源的规范化记录指纹、可达目标数和索引字节，并对样本查询运行删边 BFS。每个正式单元在同一物理核五轮轮换，图读取在计时外 [源与图清单](../../output/failure-reachability/selection/inputs.json) · [逐轮计时与诊断](../../output/failure-reachability/selection/construction-rounds.tsv)

三个开发图的 36 个正出度源在 180/180 轮均由 Direct-Rank 最快。即便允许在每轮事后免费挑最快构建器，按预定图间等权指标也没有额外收益。实验因此走预设的停止分支，未拟合两层 BFS 或出度阈值，冻结 Direct-Rank 后测确认图。三图另外 24 个正出度源的 120/120 轮均由 Direct-Rank 最快 [冻结决定](../../output/failure-reachability/selection/construction-rule.json) · [确认汇总](../../output/failure-reachability/selection/construction.tsv)

| 确认图 | 源数 | 支持修复耗时 / Direct-Rank | 子树修复耗时 / Direct-Rank |
| --- | ---: | ---: | ---: |
| cit-Patents | 8 | 1.704 | 1.704 |
| web-BerkStan | 8 | 1.947 | 2.189 |
| wiki-Talk | 8 | 1.293 | 1.634 |

比值先取单源五轮配对中位数，再按图对各源取几何均值。用每个源最快的修复对照比较，确认集上的最小到最大比值为 1.166–2.584。Wiki 的支持修复最接近直接传播，源 158973 的可达域超过 235 万点，支持修复与 Direct-Rank 分别约 820.57、703.57 ms。与受控分层图结合，证据支持随机分层源组上的稳定优势，也保留了等长绕路足以翻转排名的构造。这个样本的对照范围为两种局部修复构建器，早期另有四种构建器的同布局比较 [逐源强弱与扫描数](../../output/failure-reachability/selection/construction-sources.tsv)

新源实验也区分了两类耗时。Patents 的源 1691970 只到达 7 个目标，直接传播仅扫描 6 条弧，整次建表仍约 19.54 ms。限跳球大小描述传播负载，初始化走的仍是全图工作区。Wiki 的局部修复相对更接近直接传播，图间排序还取决于后续层在删边后失去最短路径的范围 [逐源诊断](../../output/failure-reachability/selection/construction-sources.tsv) · [建表时间分解](failure-reachability-theory.md#传播次数与建表时间)

两层探测的一个明确限制来自已有合成图。宽度 768 的侧向图和仅改末两层的图在前两跳具有完全相同的拓扑。源出度、两跳扫边数及多紧前驱目标比例因此相同。但两图的支持修复分别有 16,128 和 7,680 个受影响的故障–目标对。浅层探测看不到这部分工作量差异，不能把早期层的统计量当成全六跳的修复负载 [合成图定义](../../src/failure_reachability/mechanism_input.hpp) · [独立计数](../../output/failure-reachability/refinement/subtree-work.tsv)

##### 大图中小可达球的单源冷建

在 cit-Patents 上，源 1691970 六跳内仅能到达 7 个点，原构建器仍为全图顶点初始化两张工作数组。局部构建先读取 CSR 的出度，在最多 256 条弧的预算内尝试收齐六跳传播需要的邻接。成功时在局部编号上运行原传播，再映回原边编号；预算不足就调用原构建器。该路径只用于至少 65,536 个顶点的图，最终仍写原位图秩目录。两项阈值在计时前固定。[等价性与成本](failure-reachability-theory.md#小可达球上的构建与原图边编号) · [实现](../../src/failure_reachability/sparse_build.hpp)

同图、同源、同输出下比较局部构建、原 Direct-Rank、支持修复与子树修复。每种方法独立初始化，含探测、临时工作区和输出编码，不含共享图读取。每源轮换五次，以下逐源加速取同轮原版耗时除以候选耗时的中位数

| 单源冷建的条件 | 实测 | 判断 |
| --- | --- | --- |
| 正出度分层抽取，六图 38 源，其中确认图有 12 个新源 | 12 个确认新源仅 1 个触发局部构建。对三张确认图中超预算的源，候选与原版的耗时比依次为 1.004、1.012、1.004 | 未达到至少 3 个新源、覆盖 2 张确认图的采用门槛 |
| 已知小球，另取与上一组及历史清单无交集的新源 | 在 Google、BerkStan、Patents 按 1–32 条弧、33–256 条弧分层，每图每层 3 个。逐源加速范围分别为 19.22–24.11、15.83–22.75、27.55–31.19 倍 | 三图 18 源的 90 个配对轮次里，局部构建都快于另外三种构建器；定向取样只估计满足条件的收益 |
| 相同 38 源按图连续建表，首源计入分配成本 | 复用同一原构建器在六图的 30 个批次配对中全部最快。Patents 七源累计为复用 20.25 ms、逐源局部候选 29.17 ms、逐源原版 30.84 ms | 批量入口使用原工作区复用；局部构建保留为独立冷建的可选实现 |

Patents 的指定坏例从 18.335 ms 降为 0.618 ms，另一新源 2144936 的六跳球有 36 个点，从 18.475 ms 降为 0.640 ms，两法在后者均输出 709,056 字节。Wiki 源 158973 的六跳球有 2,354,315 个点，探测在两个出弧条目后从度数判断超预算，原版 554.74 ms、候选 556.33 ms，成品均为 76,620,452 字节。前者节省了全图工作区初始化，后者仍需执行大范围传播。定向抽取的 18 源中最大的实际球有 217 条出弧；256 条处的切换另由边界用例验证。上限 256 是本次实测参数，尚未做阈值寻优 [逐源四法](../../output/failure-reachability/bounded-build/sources.tsv) · [分层结果](../../output/failure-reachability/bounded-build/conditional-summary.tsv) · [批量复用](../../output/failure-reachability/bounded-build/batch-summary.tsv)

两项单源实验合计 56 个不同的图源对、1,120 个方法计时轮次，每个图源核对四种方法的目录及全目标有效证书。另取每源 48 个请求位置对独立前向删边 BFS 验真，共 2,688 个位置。新源确认三图的候选热查耗时比分别为 1.016、1.004、1.007；两条构建路径共用同一查询函数。调用单源可选入口 `build_sparse_rank(g, s, H)` 即包含有界探查及超预算回退；成批建立多个源时，创建一个 `RankBuilder` 后对各源调用 `build(s, H)`。这里观察到的收益属于建表。边界回归另核对 1,402,163 次判定，覆盖平行弧、环、跳数边界和预算两侧 [主确认判定](../../output/failure-reachability/bounded-build/decision.json) · [逐轮记录](../../output/failure-reachability/bounded-build/conditional-rounds.tsv) · [边界回归](../../tests/failure_sparse_build.cpp)

只核对发布数据时，在仓库根目录运行下列命令，可从逐轮记录重新计算主抽样、定向抽样和工作区复用三项结果

~~~sh
src=src/failure_reachability
python3 "$src/bounded_build.py" verify
python3 "$src/conditional_build.py" verify
python3 "$src/sparse_batch.py" --audit
~~~

复现这批旧计时须使用测量时的源码提交 `885d797`，因为冻结的程序会校验编译依赖的指纹。当前代码的改动是替代距离基线支持运行期跳数。旧结果可在当前版本直接复算。在测量版本中重新计时时，将正式清单复制到新的结果目录，先跑主抽样，再跑定向抽样，两者使用同一个构建程序。以下 CPU 编号按可用的不同物理核替换

~~~sh
src=src/failure_reachability
base=output/failure-reachability/bounded-build
work=cache/failure-reachability/bounded-recheck
mkdir -p "$work/results"
cp "$base/inputs.json" "$base/conditional-inputs.json" "$work/results/"
python3 "$src/bounded_build.py" run --out "$work/results" --work "$work/main" --cpus 0 1 2
python3 "$src/conditional_build.py" run --out "$work/results" --work "$work/conditional" --cpus 0 1 2
python3 "$src/sparse_batch.py" --manifest "$work/results/inputs.json" --output "$work/results" --work "$work/batch" --cpus 0 1 2
~~~

##### 三种构建器共用局部工作区

局部编号能缩小任何需要分配全图数组的构建器。为判断收益来自工作区还是传播方式，Direct-Rank、支持修复和子树修复分别使用原图工作区和同一套局部编号。局部配置各自支付有界探查、局部 CSR 建立和原边 ID 回映，全部配置均计入成品编码，公共图读取在计时外。比较复用三图 18 个定向小球源，另有 12 个既定一般确认源负责检查回退。同一物理核上轮换各配置五次，另测分阶段诊断。30 源共 900 项正式计时与 180 项诊断，所有配置逐目标输出同一证书、索引目录和成品字节，1,440 个源级请求位置经原图删边搜索核验 [输入和回执](../../output/failure-reachability/bounded-build/factorial-verification.json) · [逐轮记录](../../output/failure-reachability/bounded-build/factorial-rounds.tsv)

| 构建器 | 18 个定向小球从全图切到局部的加速范围 | 局部端到端耗时相对 Direct-Rank | 局部端到端耗时减 Direct-Rank |
| --- | ---: | ---: | ---: |
| Direct-Rank | 16.25–29.75 倍 | 1.000 | 0 |
| 支持修复 | 28.39–59.39 倍 | 0.950 | −8.27 µs |
| 子树修复 | 27.88–62.33 倍 | 0.937 | −10.41 µs |

加速和相对耗时均先对同一源的五轮取配对中位数，再汇总源级结果。绝对差直接从同轮相减后汇总，和比值分别计算。原图工作区下 Direct-Rank 对两种修复分别赢 90/90 轮；共用局部前端后仅分别赢 15/90 和 14/90。局部探查成功时，含回映及全局位图的编码占三种方法诊断总时间的中位数约 71%–74%，构建内核的源级中位差仅约 1.2 µs；阶段诊断每源每配置只取一轮。大幅加速可归因于三种构建器共享的工作区缩减。一般确认样本 1 源进入局部、11 源回退；回退组中三个算法的配对比值中位均在约 1.1% 以内，反映在该样本中增加预算探测的端到端成本较小。定向样本用于估计条件收益，连续建表仍以原有工作区复用对照为准 [源级配对](../../output/failure-reachability/bounded-build/factorial-pairs.tsv) · [按图汇总](../../output/failure-reachability/bounded-build/factorial-summary.tsv)

复算发布表与重新计时分别使用下列命令。重新计时读取同一份冻结源清单，写入独立目录，CPU 编号按机器上可用的不同物理核替换

~~~sh
src=src/failure_reachability
work=cache/failure-reachability/local-factorial-recheck
python3 "$src/local_factorial.py" verify
python3 "$src/local_factorial.py" run --output "$work/results" --work "$work/work" --cpus 0 1 2
~~~

##### 跳数放宽如何改变建表代价

在 Patents、BerkStan、Wiki 的 24 个既定确认源，以及 lateral、forward 各两个宽度的受控分层图上，以 $H=2,4,6$ 比较 Direct-Rank、支持修复和子树修复。三法真正按运行期 $H$ 截断，保存相同的定长成品。原图工作区、共享图读取及内存上限使用相同口径。每配置五轮，阶段诊断在各自独立的子进程中另测。84 个图源跳数组共完成 1,260 项正式计时，三方法逐目标输出相同的有效证书和成品字节。5,040 个请求位置用独立前向删边 BFS 验真，其中 749 个在指定阈值下翻转。24 个实图源在 $H=6$ 的证书指纹与此前归档逐源一致 [理论](failure-reachability-theory.md#替代距离修复按运行期跳数截断) · [冻结输入](../../output/failure-reachability/build-horizon/inputs.json) · [验收](../../output/failure-reachability/build-horizon/verification.json)

| 图 | 源数 | $H=2$ 支持修复多花的时间 | $H=4$ | $H=6$ |
| --- | ---: | ---: | ---: | ---: |
| cit-Patents | 8 | 15.49 ms | 14.71 ms | 15.89 ms |
| web-BerkStan | 8 | 2.21 ms | 2.92 ms | 5.00 ms |
| wiki-Talk | 8 | 10.54 ms | 146.41 ms | 129.09 ms |

先在同源同轮计算支持修复减 Direct-Rank，再取五轮中位数，表中是各图八个源的中位数。原图工作区内，Direct-Rank 对实图两项修复基线的 360 个配对轮次均领先。$H$ 从 2 到 6 时，19 个源的绝对差扩大，5 个缩小。Wiki 上相对倍数同时可以下降，支持修复与 Direct-Rank 的源级中位时间比从 1.82 降至 1.23 [逐源时间和工作量](../../output/failure-reachability/build-horizon/sources.tsv) · [逐轮数据](../../output/failure-reachability/build-horizon/rounds.tsv)

- 差值扩大最多的是 Wiki 源 51583。可达目标由 5,537 增至 2,354,308，支持修复的受影响点对由 11,071 增至 4,880,101。绝对差由 12.39 ms 增至 196.26 ms。$H=6$ 的独立诊断中，支持修复的修复阶段约 461.5 ms，直接传播约 570.4 ms。支持修复还要支付约 218.2 ms 的 BFS 与替代距离表准备、105.6 ms 的紧边 DAG 构造，实际总建表较慢。因此扫边计数可以描述工作量，阶段总时间还取决于每次访问做的操作及访存
- 差值收窄最多的是 Patents 源 2691339。可达目标由 53 增至 217，球内出弧由 56 增至 254，差值从 15.29 ms 收窄为 12.50 ms。阶段诊断的原图工作区与初始化约为 Direct-Rank 17.5–17.8 ms、支持修复 29.8–29.9 ms，两种算法的传播或修复阶段均低于 0.21 ms。这组保留毫秒级的绝对成本为主，差值收窄没有足够证据归到新增的弧或点对
- 受控的 lateral-192 在 $H=2$ 由支持修复领先 2.33 µs，$H=6$ 由 Direct-Rank 领先 42.84 µs，两端各五轮方向一致。固定 $H=6$ 和宽度 192，切换为等长绕路更多的 forward 后，支持修复的受影响点对由 4,032 降到 192，支持修复反超 3.73 µs。宽度 768 的 forward 也有同方向的中位差，但有一个计时轮反向。这组受控变化解释了排名可以翻转。三张实图的既定源没有观察到翻转 [跨跳数汇总](../../output/failure-reachability/build-horizon/summary.tsv)

发布表可从逐轮记录复算。重新计时需要现有规范图，CPU 编号按可用物理核替换。复制冻结输入会使用同一源顺序、图版本、编译选项和验真序列

~~~sh
src=src/failure_reachability
work=cache/failure-reachability/build-horizon-recheck
python3 "$src/horizon_study.py" verify
mkdir -p "$work/results"
cp output/failure-reachability/build-horizon/inputs.json "$work/results/"
python3 "$src/horizon_study.py" run --out "$work/results" --work "$work/timings" --cpus 0 1 2
~~~

##### 研究主张与证据范围

| 主张 | 可以复核的证据 | 写作范围 |
| --- | --- | --- |
| 单边故障判定可用首达跳数和必经边的最后有效层表达 | 必经边递推、删环归约、区间等价、层同步不变式，另有穷举、随机图和删边 BFS 回归 [理论与实现](failure-reachability-theory.md) · [回归入口](../../tests/) | 固定源、静态有向无权图，当前实现 $0\le k\le H\le6$ |
| 直接传播可以更快地产出同一份索引 | 定长同布局比较控制查询代码、输出记录和有效字节。早期三图的八个非平凡源相对最快适配有 1.41–2.55 倍的建表加速 [四种构建对照](../../output/failure-reachability/refinement/mechanism-effects.tsv) · [新源同布局](../../output/failure-reachability/selection/construction.tsv) | 对照是限跳适配。性能结论写明具体源群、图与实现 |
| 结构变化能翻转构建器排名 | 点边数、出度、原距离不变的分层图控制等长绕路。真实跳数截断对照中，三张实图未翻转，lateral-192 在两跳与六跳的五轮均翻转 [受控反例](../../output/failure-reachability/refinement/mechanism-layer-check.tsv) · [跨跳数对照](#跳数放宽如何改变建表代价) | 实图相对收益随图和源变化。受控反例支持排名能翻转，精确的预选规则仍需独立测试 |
| 证书可压缩，空间收益与查询收益可分开验证 | 最短路 DAG 的计数公式在七图 81 个源吻合；四格布局、首轮访序和两组排序种子用于区分空间、间接读取与请求顺序 [容量预测](../../output/failure-reachability/inline/profile.tsv) · [布局门槛](../../output/failure-reachability/inline/layout-gate.tsv) · [访序对照](../../output/failure-reachability/inline/order.tsv) | 定长是默认查询布局。布局的空间前沿、首次查询和重复热查须按各自的输入和协议报告 |
| 性能优势取决于累计使用成本 | 七图原生索引前沿、长流回本、原生替代距离同场比较、快照重建和真实删边检查分别给出直接证据 [空间–热查](../../output/failure-reachability/refinement/space-pareto.tsv) · [回本](../../output/failure-reachability/refinement/crossover.tsv) · [同场强索引](../../output/failure-reachability/inline/peer.tsv) · [重建](../../output/failure-reachability/inline/lifecycle.tsv) · [删边后旧表](../../output/failure-reachability/inline/lifecycle-drift.tsv) · [盲测准入](failure-reachability-limitations.md#只看上一快照的请求量能否决定建表) | 累计成本按源、请求和版本计量。热查批均值描述单线程协议，线上故障率、服务尾延迟和路径恢复保留各自的评价条件 |
| 完整的小可达球可以减少冷建时的工作区初始化 | 三种算法分别用原图和同一局部编号构建同一份证书。三法均获得大幅加速，同一局部前端下修复方法的耗时中位数更低 [同前端消融](#三种构建器共用局部工作区) · [冷建与批建对照](#大图中小可达球的单源冷建) | 小球收益归于共享的工作区缩减，适用于完整取到小球且独立冷建的源 |

单源替代距离可导出完全相同的阈值区间，因此它适合做同布局构建对照。EVE 使用限跳简单路径上的共有顶点及分层传播，这里针对的是固定源的故障边判定。工作主张是用共有边变化直接构建全部目标的故障阈值记录，并用同输出实验检验代价。DISO 的目标是故障集合下的距离查询，本项目将其作为故障索引背景与实验规模参考。现有实测对照是六跳适配、原生替代表及逐条搜索 [有向 SSRP](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ICALP.2020.81) · [EVE](https://arxiv.org/abs/2304.12656) · [DISO](https://islab.kaist.ac.kr/chungcw/interJournal_papers/tkde%202021.pdf)

##### 复跑新源与快照实验

在 Linux 仓库根目录准备规范图，使用评测随附的有序源 ID、图指纹和生成种子。正式清单中的历史排除项已经固定，复查时可直接复制这份清单。先完成开发图和规则冻结，再运行确认图。下面的 CPU 编号按可用物理核替换 [冻结输入](../../output/failure-reachability/selection/inputs.json) · [构建器规则](../../output/failure-reachability/selection/construction-rule.json) · [建表准入规则](../../output/failure-reachability/selection/window-rule.json)

~~~sh
src=src/failure_reachability
work=cache/failure-reachability/selection-recheck
mkdir -p "$work/results"
cp output/failure-reachability/selection/inputs.json "$work/results/inputs.json"
python3 "$src/selection_run.py" compile --work "$work"
python3 "$src/selection_run.py" construct --work "$work" --part dev --cpus 0 1 2
python3 "$src/selection_construction.py" train --work "$work" --out "$work/results"
python3 "$src/selection_run.py" construct --work "$work" --part test --rules "$work/rules.tsv" --cpus 0 1 2
python3 "$src/selection_construction.py" evaluate --work "$work" --out "$work/results"
python3 "$src/selection_run.py" generate --work "$work" --cpus 0 1 2 3
python3 "$src/selection_run.py" window --work "$work" --part dev --cpus 0 1
python3 "$src/selection_windows.py" train --work "$work" --out "$work/results"
threshold=$(python3 -c 'import json,sys; x=json.load(open(sys.argv[1]))["threshold"]; print(x if x is not None else 4294967295)' "$work/results/window-rule.json")
taskset -c 0 "$work/selection" decision "$threshold" "$work/decision-cost.tsv"
python3 "$src/selection_run.py" window --work "$work" --part test --shard-windows --cpus 0 1 2 3 4
python3 "$src/selection_windows.py" assess --work "$work" --out "$work/results"
~~~

运行 `python3 src/failure_reachability/selection_verify.py` 可从归档表独立核验选择规则、逐窗成本与结果指纹；加上 `--work` 和已再生的请求目录根路径，还会核对两窗请求文件。复跑以各配置的答案校验、输入指纹和条件覆盖为准。若要严格复核本次选择器，使用随结果冻结的两个规则及其对应开发表。重新计时可能改变开发阈值，需当作另一次完整实验。查询到达规则使用实测配对成本做重放，同一个后窗前缀在不同流量场景间复用。十二键 LRU 的最坏代价是填充许多六跳距离球，Wiki-Talk 占大部分运行时间。当前入口统一采用确认阶段的 LRU 连续前缀计时，整批分组对单例键用双向搜索。归档的开发局部计时来自课程实验中先前运行的逐前缀 LRU 和全距离球分组，冻结的准入线以直接建表和双向搜索的开发计时计算
