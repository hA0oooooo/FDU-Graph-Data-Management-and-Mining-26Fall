##### 数据集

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

~~~sh
python3 src/freeze.py email-Eu-core
python3 src/freeze.py
~~~

第一行准备一张图，第二行准备全部七张。程序复用本地原始压缩包，或按[数据清单](../../dataset/catalogue.json)下载，再校验原件、规范边表和编号映射的 SHA-256。输出分别位于 dataset/raw/ 和 dataset/prepared/。[逐图版本指纹](../../dataset/frozen/)

七图短流实验从每张图的冻结均匀工作负载中读取源点池，用固定种子选出 12 个源。测量程序再为每个源生成 86 条正式请求，构成 1,032 条，并独立生成同规模预热流。按图和负载记录两套请求及真值的 SHA-256，各方法用同一份输入。[源点池](../../dataset/workloads/) · [实验口径](../research/failure-reachability.md#实验口径)
