# 限跳单边故障可达性

给定静态有向无权图、固定源点集合和每次查询指定的一条失效边，精确判断源点能否在 $k$ 跳内到达目标。direct-rank 将能改变答案的失效边及其有效阈值存成索引，一份索引服务多个目标和跳数阈值

在 7 张真实图、3 种故障负载上，候选在 19/21 组热查询最快，21/21 组进入辅助索引空间与热查询延迟的帕累托前沿。计入建索引后，1,032 条请求的短负载在 4/21 组更快。[方法与逐图结果](docs/research/failure-reachability.md)

##### 目录

| 位置 | 内容 |
| --- | --- |
| [src/failure_reachability/](src/failure_reachability/) | 候选索引、公共计时程序和实验入口 |
| [src/baselines/](src/baselines/) | 基线和作者实现适配 |
| [dataset/](dataset/) | 图身份、来源和冻结查询 |
| [output/failure-reachability/](output/failure-reachability/) | 验收覆盖、冷启动、热查询及逐轮记录 |
| [tests/](tests/) | 删边后限跳可达性与替代距离核验 |

##### 复查实验

在 Linux 仓库根目录执行。需要 Python 3.11+、GCC（支持 C++20），按[数据准备说明](docs/workflow/datasets.md#数据准备)生成对应原图的规范边表。以下命令复跑 email-Eu-core 的独立路径故障组，将复跑输出写入缓存目录

~~~sh
python3 src/baselines/esti/fault_filter.py
python3 src/failure_reachability/compact_eval.py --jobs 1 --graph email-Eu-core \
  --profile independent-path --output cache/failure-reachability/recheck
~~~

完整复跑用同一入口，去掉图和负载筛选，指定单独的 `--output`。默认入口检查并续跑正式结果目录中的缺失组
