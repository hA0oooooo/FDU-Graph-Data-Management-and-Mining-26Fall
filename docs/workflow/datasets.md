
##### 数据集

从原始压缩包到可复现实验共有三步。先把公开边表转换成方向和编号一致的图，再用固定的源点和随机种子生成请求，最后由独立的删边搜索算出正确答案。只有图文件、边编号、请求和真值都对齐，才能比较两次运行的耗时

七张图均取自 SNAP 的有向边表。实验保留方向和原有自环，去除重复有向边，并按原顶点编号从小到大生成稠密编号。所有跳数及故障边都定义在该边表上

| 数据集 | 顶点数 | 有向边数 | 类型 |
| --- | ---: | ---: | --- |
| [email-Eu-core](https://snap.stanford.edu/data/email-Eu-core.html) | 1,005 | 25,571 | 通信 |
| [web-Google](https://snap.stanford.edu/data/web-Google.html) | 875,713 | 5,105,039 | 网页链接 |
| [cit-Patents](https://snap.stanford.edu/data/cit-Patents.html) | 3,774,768 | 16,518,948 | 专利引用 |
| [web-BerkStan](https://snap.stanford.edu/data/web-BerkStan.html) | 685,230 | 7,600,595 | 网页链接 |
| [wiki-Talk](https://snap.stanford.edu/data/wiki-Talk.html) | 2,394,385 | 5,021,410 | 讨论 |
| [soc-Pokec](https://snap.stanford.edu/data/soc-Pokec.html) | 1,632,803 | 30,622,564 | 社交 |
| [soc-LiveJournal1](https://snap.stanford.edu/data/soc-LiveJournal1.html) | 4,847,571 | 68,993,773 | 社交 |

##### 数据准备

例如原始边表有两行相同的 $10\to 30$，还有一行 $30\to 10$。去重后保留两个方向各一条边。这样删去前一条边时就不会因为原始数据里有重复行而留下副本

~~~sh
python3 src/freeze.py email-Eu-core
python3 src/freeze.py
~~~

第一行准备一张图，第二行准备全部七张。程序复用本地原始压缩包，或按[数据清单](../../dataset/catalogue.json)下载，再校验原件、规范边表和编号映射的 SHA-256。输出分别位于 dataset/raw/ 和 dataset/prepared/。[逐图版本指纹](../../dataset/frozen/)

七图短流实验从每张图的冻结均匀工作负载中读取源点池，用固定种子选出 12 个源。测量程序再为每个源生成 86 条正式请求，构成 1,032 条，并独立生成同规模预热流。按图和负载记录两套请求及真值的 SHA-256，各方法用同一份输入。[源点池](../../dataset/workloads/) · [实验口径](../research/experiments/failure-reachability.md#实验口径)


##### 单边故障与独立验真

边编号决定“究竟删哪条边”。例如 $u\to v$ 与 $v\to u$ 是两条不同的弧，假设第一条失效时，反向的那条仍能用。真值程序直接在规范图上跳过相应边，再按 BFS 层数判断

按每条边的起点分组，把同一起点的出边连续排在一个数组中，再为每个点记录这一段的起止位置。这种表示叫压缩稀疏行（CSR）。一条边在正向数组中的位置就是它的 ID。删除一条边只屏蔽该 ID。反向邻接表只存前驱，访问故障终点时跳过一条匹配的入弧。平行弧的端点和代价相同，去掉其中任一份都保留相同的邻接关系与最短距离。若两条弧均为同一父点到子点的紧边，另一份仍能维持原距离

[独立正向 BFS](../../src/failure_reachability/forward_truth.hpp) 将同源的 86 条查询分别放在一个 128 位掩码的不同位上。第 $i$ 位只沿 ID 不等于 $e_i$ 的出边传播，整层扫描结束后才统一更新各点的已达集合。归纳到第 $k_i$ 层时，目标点的第 $i$ 位正好是 $d_{G-e_i}(s,t_i)\le k_i$ 的答案。每位独立到期，前沿提前为空时仍按已达集合读取后续阈值。该实现与双向搜索逐条比对，真值生成不计入性能时间

[七图核验表](../../output/failure-reachability/short-truth.tsv)按图和负载给出输入、源点、请求、答案及验证程序指纹。重新加载冻结图与源池，按种子 317 抽取 12 个源，正式流和预热流分别生成 21,672 条请求。43,344 个位置均完成独立验真，四类指纹共 84 项与原始记录一致

原结果中的 forward_checked 记录原测量时的抽查数，核验表中的 cold_checked 和 warm_checked 记录本次全量核验数。六种方法冷热各五轮共 1,300,320 次正式答复核对，重复轮次复用请求

均匀流正式请求的 7,224 个位置没有发生答案翻转。两种路径负载共用源、目标与阈值，改变等长路径的父边选择，两者各有 2,038 个位置翻转，逐图答案指纹相同。分析不同故障构造时，按图和源配对，不将两种路径负载当作独立重复


##### 版本与复核

复算旧表、重新生成旧请求、用当前代码计时是三件不同的事。旧版缺少可完整还原的二进制依赖，仍能用已归档的逐轮记录复算结果，也能对同一批请求重新验证答案

七图[短流计时](../../output/failure-reachability/summary.tsv)保留原始协议。同一批 21 份协议均记录了源文件指纹，但未保存二进制指纹。历史提交 `df30244` 中，`lifetime.cpp` 引用了 `es_tree.hpp`，该头文件指纹与归档一致，六方法表未选用其中的 bounded-es。该提交的 `lifetime.py` 扫描目录下的多份源码

归档中的 `dyn_bfs.hpp`、`pair_detour.hpp`、`query_io.hpp`、`benchmark.cpp`、`study.py` 在当前历史中未找到同指纹版本。归档的 `lifetime.cpp`、`lifetime.py`、`compact_eval.py` 也未匹配该提交，故不能据目录扫描记录判定这些文件全部参与了编译，或精确还原旧二进制

在准备好七图和 ESTI 适配库后，依次重生成真值、复算归档的三张表并检查缺组、重复、源错配和答案篡改。第一条命令写入缓存，重新编译的二进制指纹可能随工具链和依赖路径变化，校验对象为源、请求与答案

~~~sh
python3 src/failure_reachability/verify_short.py --jobs 2
python3 src/failure_reachability/compact_eval.py --summarize-from output/failure-reachability --output cache/failure-reachability/short-summary
python3 tests/failure_short.py
g++ -O3 -std=c++20 tests/failure_search.cpp -o cache/failure-reachability/failure_search
cache/failure-reachability/failure_search
~~~

[多重图回归](../../tests/failure_search.cpp)在三个顶点上保留自环，每条非自环有向弧取 0、1 或 2 份，覆盖 $3^6=729$ 张图。按边表逐轮松弛的朴素真值分别核对单向搜索、双向搜索、位并行真值与子树修复，在全部源、目标、故障边和 $0\le k\le 6$ 下共核对 413,343 个查询位置


##### 当前实现的四图复测

四图复测换用一份可核对的现有程序，重新处理这四张图上的原有请求。它可以检查实现版本对排名的影响。图和请求沿用原组，复测轮数不会增加新的独立样本

按测量成本选取 email-Eu-core、web-Google、web-BerkStan 和 cit-Patents，在相同的 12 组输入上用同一份新二进制运行全部六种方法。每次并发三组，各组独占一个单线程测量进程，地址空间上限 48 GiB。每组冷热各五轮，共在计时区间外核对 743,040 次正式答复。四图针对实现和名次的复查不增加独立查询样本，另三张图只完成了真值回放

| 同一组输入上的 Direct-Rank 表现 | 原始四图 | 当前四图 |
| --- | ---: | ---: |
| [热查询延迟](../../output/failure-reachability/short-replay/pareto.tsv)最低 | 10/12 | 9/12 |
| 索引大小与热查询延迟非支配 | 12/12 | 12/12 |
| [冷启动累计耗时](../../output/failure-reachability/short-replay/summary.tsv)按同轮配对中位数优于五种对照中最快者 | 4/12 | 3/12 |
| 冷启动累计耗时中位数均低于两种替代距离索引 | 12/12 | 12/12 |

web-Google 均匀故障上，当前 Direct-Rank 热查为 23.60 ns，近尾索引为 23.34 ns。该图独立路径负载上，Direct-Rank 相对缓存搜索的冷启动降幅从 7.45% 变为 −1.77%。接近持平的单项排名对实现与测量条件敏感，现有复测无法将差异归因于单一改动

~~~sh
for graph in cit-Patents web-BerkStan web-Google email-Eu-core; do
  python3 src/failure_reachability/compact_eval.py --graph "$graph" --jobs 3 --output cache/failure-reachability/short-replay
done
~~~

[逐组记录](../../output/failure-reachability/short-replay/)以 protocol.json 中的 code 和 binary_sha256 确定实际版本，base_commit 只记录开发起点。七图正式汇总要求完整的 21 组，四图复测表由上述命令分别测量后自动汇总，[归档检查](../../tests/failure_short.py)另行校验这 12 组的范围和逐轮记录
