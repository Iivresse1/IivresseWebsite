# ADR 0001: 用 LangGraph Send() 做子Agent派发，而不是线程池封装

日期：2026-11-29
状态：已接受

## 背景

为助手引入一个新的 parallel 执行者，可在单轮内将任务拆成最多 3 个子任务，并行派给同质 worker（Jason、Wage、Muck）。需要决定子 agent 的运行时形态。

## 决策

用 LangGraph 的 `Send()` 做显式 fan-out / fan-in：`parallel_fanout` 节点产出 `Send` 列表，各子任务由独立子节点执行，`parallel_join` 节点汇总结果。不用线程池封装 `React.run`。

## 理由

- 图结构显式表达并行拓扑，状态流经 LangGraph 的 reducer 管理而不是手工同步。
- 子 agent 的输入/输出走图 schema，类型可检查。
- 代价是图节点数增加、需要新增 reducer；但换来结构透明和 LangGraph 原生 fan-in 语义。
- 当前 LangGraph 版本（1.2.15）的 `Send` 位于 `langgraph.types`。

## 后果

- 新增 `parallel_fanout`、`subagent_{jason|wage|muck}`、`parallel_join` 共 5 个节点。
- `AgentState` 增加 `subagent_results` 字段，需要追加 reducer。
- 子 agent 活动事件需加 worker 标识，避免并发冲突。
