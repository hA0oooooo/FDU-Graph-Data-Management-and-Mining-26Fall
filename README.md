# FDU Graph Data Management and Mining

静态有向图上的精确 K-hop 可达性研究，包含九类基础对照、ULKR 和 WKRI 系列的有向特例，以及按需分层距离索引。根据搜索中的剩余跳数，分别为关键点的入向、出向确定预处理深度，并在原图上保证精确查询

| 目录 | 内容 |
| --- | --- |
| `src/` | 算法实现、数据处理和实验入口 |
| `dataset/` | 图数据清单及冻结查询 |
| `docs/` | 基线、评测规范、研究分析和使用说明 |
| `tests/` | 独立正确性测试与实验复查 |
| `output/` | 按方法与实验用途保存的结果表 |

在 Linux 的仓库根目录运行。需要 Python 3.11 以上、GCC、GNU time、prlimit 和数据准备工具

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
python3 tests/check_radius_benchmark.py
python3 src/run_baselines.py wiki-Vote
```

已在 15 张图上验证 193 项基线配置，其余两项 K-Reach 配置有容量证明。自适应、统一半径与双向 BFS 已在全部 15 张图完成五对部署，构建消融与新源点另按各自图集评估。公开结果和冻结查询可直接复核。重新构建索引需要按数据说明准备原图。正式结果可直接查看[基线覆盖](output/baselines/coverage.tsv)、[九类方法排名](output/baselines/ranking/metrics.tsv)和[15 图配对实测](output/adaptive-radius/coverage/main.tsv)、[ULKR](output/baselines/ulkr/main.tsv)、[GWKRI 与 LWKRI](output/baselines/wkri/main.tsv)、[Scalable K-Reach 混合查询](output/baselines/scalable/mixed.tsv)及[不同预算与查询量的对比](output/adaptive-radius/benchmark/comparison.tsv)。原始图、编译缓存与机器专用回执保留本地

[最终方法与结果](docs/research/hotspot-distance-index.md) · [目录与运行入口](docs/workflow/layout.md) · [数据集](docs/workflow/datasets.md) · [九类基线](docs/baselines/overview.md) · [评测标准](docs/workflow/evaluation.md) · [前期方法](docs/research/adaptive-radius.md)
