# P10 Text-to-SQL 状态机

`backend.text2sql.orchestrator.QueryOrchestrator` 是 P6-P10 全链路的顶层串行状态机。

## ASCII 状态图

```
                              ┌─────────────┐
                              │  RECEIVED   │  入口
                              └──────┬──────┘
                                     │
                              ┌──────▼──────┐
                              │ NORMALIZED  │  text 归一
                              └──────┬──────┘
                                     │
              ┌──────────────────────▼──────────────────────┐
              │     GRAPH_PLANNED                          │  (ENTITY_LINKED + SCHEMA_RETRIEVED 合并)
              │  (QueryContextBuilder.build 完成)         │
              └──────────────────────┬──────────────────────┘
                                     │
                          ┌──────────▼──────────┐
                          │  IntentRouter.route │
                          └──────────┬──────────┘
                                     │
                ┌────────────────────┼────────────────────┐
                │                    │                    │
       ┌────────▼────────┐  ┌────────▼────────┐  ┌────────▼────────┐
       │  template 命中  │  │  model 通道     │  │ need_clarif.    │
       │ 槽位全填        │  │ (fallback)      │  │ (信息不足)      │
       └────────┬────────┘  └────────┬────────┘  └────────┬────────┘
                │                    │                    │
                └────────────────────┼────────────────────┘
                                     │
                              ┌──────▼──────┐
                              │SQL_GENERATED│  拿到 SQL
                              └──────┬──────┘
                                     │
                ┌────────────────────▼────────────────────┐
                │     SQL_VALIDATED (validator + EXPLAIN) │
                │     失败: 模板不修复 / model 可重试 1 次  │
                └────────────────────┬────────────────────┘
                                     │
                              ┌──────▼──────┐
                              │ QUERY_EXECUTED│
                              │ (SET LOCAL   │
                              │  READ ONLY)  │
                              └──────┬──────┘
                                     │
                              ┌──────▼──────────┐
                              │RESULT_VALIDATED │ (ResultValidator)
                              └──────┬──────────┘
                                     │
                              ┌──────▼──────────┐
                              │ANSWER_RENDERED  │ (ResponseRenderer)
                              └─────────────────┘

异常流:
  NEED_CLARIFICATION   (槽位不足 + 不可 fallback)
  SQL_REJECTED         (validate/EXPLAIN 失败,模板 / 修复失败)
  SQL_EXECUTION_FAILED (DB 报错)
  QUERY_TIMEOUT        (执行超时)
  NO_RESULT            (空结果)
  SYSTEM_ERROR         (context / generate / render 异常)
```

## 7 步链路时序

```
[Client] ─POST /t2sql/query─▶ [t2sql_router]
                                  │
                                  ▼
                       [QueryOrchestrator.process]
                                  │
              ┌───────────────────┼───────────────────┐
   1.normalize│                   │                   │
              ▼                   │                   │
   2.QueryContextBuilder.build    │                   │  (graph + expand + plan + mschema)
              │                   │                   │
              ▼                   │                   │
   3.IntentRouter.route           │                   │  (template / model)
              │                   │                   │
              ▼                   │                   │
   3.TemplateRenderer / PromptBuilder + Generator + SqlExtractor
              │                   │                   │
              ▼                   │                   │
   4.SqlGlotValidator.validate + ExplainChecker.check
              │                   │                   │
              │           (一次修复 _try_fix_sql)       │
              ▼                   │                   │
   5.ReadOnlyExecutor.execute     │                   │  (SET LOCAL ... READ ONLY)
              │                   │                   │
              ▼                   │                   │
   6.ResultValidator.validate     │                   │  (空 / 异常 / Top-K)
              │                   │                   │
              ▼                   │                   │
   7.ResponseRenderer.render      │                   │  (客服模板)
              │                   │                   │
              ▼                   │                   │
   [QueryOrchestratorResult]      │                   │
                                  │                   │
              ┌───────────────────┼───────────────────┐
              ▼                   ▼                   ▼
        [QueryLogger.log]   [KafkaEmitter.emit]   [Prometheus metrics]
                                                          │
                                                          ▼
                                                  [t2sql_metrics]
```

## 一次修复 (repair_attempt=1)

触发条件:SQL 通道是 `model` 且 `SqlGlotValidator.valid=False` 或 `ExplainChecker.acceptable=False`。

修复动作:
1. 把原 SQL + 错误信息追加到 prompt 末尾
2. 再调一次 generator → SqlExtractor.extract
3. 重新走 validator + explain
4. 任一仍失败 → `SQL_REJECTED` (不再重试)

**模板通道不走修复** — 模板 SQL 已经验证过,直接拒绝并让用户重写。

## 降级链路

| 阶段     | 异常 → 状态                          | 指标                  |
|----------|--------------------------------------|-----------------------|
| graph    | context_builder 异常 → SYSTEM_ERROR  | inc_error             |
| generate | generator 返空 → NEED_CLARIFICATION  | inc_rejected(generate)|
| validate | 模板失败 → SQL_REJECTED              | inc_rejected(validate)|
| validate | model 失败 + 修复失败 → SQL_REJECTED | inc_rejected(validate)|
| execute  | DB 错误 → SQL_EXECUTION_FAILED       | inc_rejected(execute) |
| execute  | 超时 → QUERY_TIMEOUT                 | inc_rejected(execute) |
| render   | 渲染异常 → SYSTEM_ERROR              | inc_error             |

任何阶段异常都不让服务挂 — 全部 catch + 走对应 error state + 落 log + 推 Kafka + Prometheus 计数。

## Prometheus 指标

- `t2sql_requests_total{channel}` — 请求总数(按 channel 分类)
- `t2sql_success_total` — 成功执行总数
- `t2sql_rejected_total{stage}` — 被拒绝总数(按 stage)
- `t2sql_template_hits_total{intent}` — 模板命中(按 intent)
- `t2sql_errors_total{error_type}` — 错误总数
- `t2sql_latency_ms{stage, channel}` — 阶段耗时直方图

stages: `total / graph / generate / validate / execute`

## 调用入口

- `POST /api/v1/t2sql/query` — 同步,等全跑完返 `QueryOrchestratorResult` dict
- `POST /api/v1/t2sql/stream` — SSE 流式(event: status / sql / result / answer / error)
- `POST /api/v1/t2sql/feedback` — 写 FeedbackEvent 到 Kafka(feedback.events)
- `GET  /api/v1/t2sql/health` — health + backend 类型
- `GET  /api/v1/t2sql/metrics` — Prometheus exposition
