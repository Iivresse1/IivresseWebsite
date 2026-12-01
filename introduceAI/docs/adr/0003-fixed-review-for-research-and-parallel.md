# ADR 0003: 直出主执行，固定复核 research 与 parallel

日期：2026-12-01
状态：已接受

## 背景

原有 primary、research 和 parallel 都先产出候选回复，再统一经过复核节点。该设计增加状态、延迟和命名复杂度；但资料研究类回复和并行合并回复更容易出现证据、出处或合并偏差。当前唯一的敏感写操作是聊天待办，已有独立人工确认检查点。

## 决策

simple 和 primary 的执行回复直接提交到会话。research 和 parallel 固定进入现有 `verify` 节点，沿用复核通过、失败重试、兜底答复、复核不可用及成功网页搜索跳过复核的处理。使用 `reply` 表示执行回复，`stream_chunks` 仅用于传输。应用中只在这两个执行路径使用 Verifier。

## 后果

- 主图存在两条提交路径：simple/primary 直出，research/parallel 复核后直出。
- 复核延迟和 token 成本固定保留在 research 与 parallel。
- primary 不再有自动回复复核和 revised_answer 兜底。
- 不需要复核开关和对应配置分支。
- 旧检查点中的 candidate_reply 中间态不做兼容清理。
- 复核代码必须使用待审回复术语，不得重新引入 candidate。
