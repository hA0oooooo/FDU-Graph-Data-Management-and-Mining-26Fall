##### ULKR 的单标签有向特例

You Peng、Xuemin Lin、Ying Zhang、Wenjie Zhang、Lu Qin 的《Answering reachability and K-reach queries on large graphs with label constraints》发表于 The VLDB Journal 31（2022），101–127 页，2021 年在线发表。期刊正文将其跳数查询算法称为 ULKR（Upper-Lower LCKR）。本仓库根据第 7–8 节实现，作者早期仓库及其链接的源码包提供求最小标签集的普通可达性入口，本实现按期刊伪代码独立编写。[期刊全文与算法](https://link.springer.com/article/10.1007/s00778-021-00695-0) · [作者早期仓库](https://github.com/unswpy/Answering-BillionScale-LabelConstrained-Reachability-Queries-within-Microsecond)

所有有向边赋予同一标签 $a$，查询允许集合取 $\{a\}$。每条原图路径都满足标签约束，保留边方向和边数后，答案恰为 $d_G(s,t)\le k$。原文测试了随查询变化的允许标签集，本表测量一组标签全部允许的情形

##### 索引与查询

按入度与出度之和降序选根，度相同时按点号升序。每个根执行正反两次 BFS，将根到点和点到根的路径长度分别写入有向两跳标签。构建上界时，若已有共同 hub 提供长度至多 $\lfloor1.7d\rfloor$ 的路径，其中 $d$ 是当前 BFS 深度，就省略该条目并停止该分支。本复现固定 $\alpha=1.7$，每条保留记录都来自实际路径，因此两段相接所得 $U(v,t)$ 可直接证真。所用参数落在原文第 10.4 节的考察范围内

原文通过合并边标签得到虚拟标签，在放宽约束的图上求下界。这里仅有标签 $a$，合并前后的合法路径完全相同。本实现对这个虚拟标签图构造精确两跳索引，即使用 $\alpha=1$。于是 $L(v,t)=d_G(v,t)$，它单独就能回答查询。这一退化说明了为什么已有的有向 PLL 正好是强对照。完整 ULKR 专化仍同时构建两份索引并执行算法 9–11 的分层遍历，两种实现的开销分别记录

从 $s$ 开始沿出边逐层访问。深度 $i$ 到达 $v$ 时，遇到 $t$ 或找到 $U(v,t)\le k-i$ 的实际路径就返回真；$L(v,t)>k-i$ 则丢弃这个候选，其余候选留给下一层。一个点首次访问已是最浅可用深度。整层都丢弃或跳数用尽就返回假。这与逐层检查候选上界的最小值及下界的最小值在判定上等价。本实验保留了这段搜索，测试的是原有分层机制在无标签约束时的真实成本

##### 结果口径

完整的两索引查询记录在 [逐图结果](../../output/baselines/ulkr/main.tsv)。原图与查询哈希、构建秒数、两份索引的有效载荷与分配空间、进程内存、预热一轮后五次测量批次的耗时中位数及同核 BiBFS 均可逐图复查。表中的 mean_us 为该中位数除以批内查询数，单位为微秒。索引未建设完成的配置不填查询延迟。原始回执保留逐条预测，同核 BiBFS 与 ULKR 都须逐条通过冻结的独立真值

单标签下界和同根序 PLL 的标签记录相同，两者均沿根的排序追加相同的变长整数。按当前每行向量的存储方式，即使暂不计上界索引，soc-Pokec 的下界向量容量已达 66,262,743,606 字节，soc-LiveJournal1 的下界编码本身达 117,246,964,353 字节。两项均高于 48 GiB。主表记录实际下界测量支持的容量约束，其范围限于本实现与当前内存上限。这两图上可单独查阅 [历史基线记录](../../output/baselines/coverage.tsv) 中的精确 PLL 压力组，它们是下界索引独立回答的测量

[构建与查询实现](../../src/baselines/ulkr/ulkr.hpp) · [实验入口](../../src/baselines/ulkr/run.py) · [四点有向图穷举检验](../../src/baselines/ulkr/check.cpp)

##### 运行入口

在已准备原图的仓库根目录运行下面的命令。首个参数构建程序并对四个顶点的全部 4,096 个无自环有向图做 Floyd 对照，后续图名可连续填写。单独使用 `--build` 只编译和自检。已有完整公开表时，子集查询回执汇总到 `runs/partial.tsv`，压力子集汇总到 `runs/pressure-partial.tsv`，已有公开表保留。仅运行汇总时直接执行脚本，公开的 [下界容量证据](../../output/baselines/ulkr/lower-capacity.tsv) 可用于复查两张大图的 48 GiB 判定

```sh
python3 src/baselines/ulkr/run.py --build GO-sub
```

超过主表预算时，压力组可使用既有的位并行 PLL 构建相同的精确下界。上界的根序、剪枝规则和查询代码保持一致。构建结束后直接移动两套已编码行，查询仍固定单核。下列示例为一次八核构建，参数 CPU 表示进程获准使用的第一个核心，运行时应替换为实际分配。压力组记录在对应内存目录中

```sh
python3 src/baselines/ulkr/run.py --build --build-threads 8 --cpu "$FIRST_CORE" --memory-gib 160 soc-Pokec
```

压力表的 $B$ 包含完整构建与实际发生的索引写入、载入；$S$ 取两份索引分配的总字节数；$t$ 取单核五批中位数除以查询数。预先生成上界可以错开两张大图的内存高峰，完整构建后才会产生带 $t$ 的结果。需要分步运行时，先用 `prepare_upper.py` 指定图名、单核和内存，再对同图用 `run.py --reuse-upper --build --build-threads 8` 续建下界。入口同时核对原图 SHA-256、上界文件 SHA-256 与历史 PLL 下界标签的有效载荷。[主组容量核验](../../output/baselines/ulkr/lower-capacity.tsv)
