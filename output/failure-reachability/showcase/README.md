##### Direct-Rank 对照实验结果

这些表对应静态有向无权图、固定源点集合、单边失效、$0\le k\le H\le 6$ 的精确可达判定。与 [方法、实验及复跑说明](../../../docs/research/failure-reachability.md#实验结果复查) 一起使用

| 表 | 内容 |
| --- | --- |
| [indexed.tsv](indexed.tsv) | 七图上四种精确索引在对应协议末尾查询量的建表、热查、总时间和空间 |
| [cross-coverage.tsv](cross-coverage.tsv) / [cross-effects.tsv](cross-effects.tsv) | 四张留出图的实际源数、压力池支持情况及五轮配对效应 |
| [effective-faults.tsv](effective-faults.tsv) / [effective-support.tsv](effective-support.tsv) | 两图四组匹配压力流与分组复用的独立样本数、原生索引及在线／批量对照 |
| [workspace-control.tsv](workspace-control.tsv) / [fault-lookup.tsv](fault-lookup.tsv) | 工作区复用控制和同标签原生／哈希查找对照 |
| [horizon.tsv](horizon.tsv) / [index-reload.tsv](index-reload.tsv) | 同一 $k=2$ 查询流上的建表上限，以及新进程中加载与重建 |
| [variable-records.tsv](variable-records.tsv) | 变长记录两批独立计时和原版对照 |
| [manifest.json](manifest.json) | 冻结提交、源结果摘要和发布表摘要 |

cold 是把必要的初始化或建表与该前缀查询相加的累计成本。warm-replay 是预热后正式请求的单线程批均值，表中热查结果取五轮中位数。index_bytes 统计辅助索引，workspace_bytes 统计查询工作区，peak_kib 是计时子进程峰值。各组只在同一图、源集合与请求协议内作配对比较

四图随机留出主表有八个计划单元、七个通过验真；wiki-Talk 缺匹配压力流，在覆盖表保留原状态，另用实际有六跳内可达目标的源补做诊断。前三图的长查询流和四图的留出短流分别标记。变长记录未达预设复测门槛，原定长布局保留为默认入口
