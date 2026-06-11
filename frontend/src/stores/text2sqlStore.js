/**
 * 模块: text2sqlStore.js
 *
 * 功能描述: Text-to-SQL Tab 的前端状态管理。
 * - 流式:逐帧 dispatch stages/sql/result/error
 * - Abort:用户点停止 → controller.abort()
 * - 与 chatStore 完全解耦,切换 Tab 不会互相打断
 */
import { defineStore } from 'pinia'
import { ElMessage } from 'element-plus'
import { fetchT2sqlStream, postT2sqlFeedback } from '../api/t2sql.js'

/**
 * 后端 stage 名 → 前端关键节点的映射。
 * 后端会推: RECEIVED / NORMALIZED / GRAPH_PLANNED / SQL_GENERATED / SQL_VALIDATED / QUERY_EXECUTED / RESULT_VALIDATED / ANSWER_RENDERED
 * 前端只关心 5 个关键节点。
 */
const STAGE_LABELS = {
  RECEIVED: '请求接收',
  NORMALIZED: '问题解析',
  GRAPH_PLANNED: 'Schema 路径规划',
  SQL_GENERATED: 'SQL 生成',
  SQL_VALIDATED: 'SQL 安全校验',
  QUERY_EXECUTED: '查询执行',
  RESULT_VALIDATED: '结果校验',
  ANSWER_RENDERED: '结果渲染',
  DONE: '完成',
}

const KEY_STAGES = [
  'RECEIVED',
  'GRAPH_PLANNED',
  'SQL_GENERATED',
  'SQL_VALIDATED',
  'QUERY_EXECUTED',
]

const ROW_DISPLAY_LIMIT = 50

const formatMs = (ms) => {
  if (ms === null || ms === undefined || Number.isNaN(Number(ms))) return '-'
  const n = Number(ms)
  if (n < 1000) return `${Math.round(n)}ms`
  return `${(n / 1000).toFixed(2)}s`
}

export const useText2sqlStore = defineStore('text2sql', {
  state: () => ({
    /** 输入框 query 文本 */
    query: '',
    /** 是否在流式中 */
    loading: false,
    /** 已累计的阶段(只追加 key 节点,去重) */
    stages: [],
    /** 后端返回的 SQL */
    generatedSql: '',
    /** template | model */
    channel: '',
    /** 完整 result 对象 */
    result: null,
    /** 客服回复文案 */
    answer: '',
    answerConfidence: 0,
    sqlStatus: '',
    /** 错误对象: { type, message } */
    error: null,
    /** 阶段耗时: { graph_ms, generate_ms, validate_ms, execute_ms, total_ms } */
    latencyDetail: null,
    /** 本次 request_id */
    requestId: '',
    /** 流式 AbortController */
    controller: null,
  }),

  getters: {
    hasResult: (state) => Boolean(state.result && state.result.columns),
    isError: (state) => Boolean(state.error),
    /**
     * 前端兜底截断:即使后端没截断,前端最多展示 50 行。
     */
    displayedRows: (state) => {
      if (!state.result || !Array.isArray(state.result.rows)) return []
      return state.result.rows.slice(0, ROW_DISPLAY_LIMIT)
    },
    /** 总行数(后端报) */
    totalRowCount: (state) => {
      if (!state.result) return 0
      return state.result.row_count || (Array.isArray(state.result.rows) ? state.result.rows.length : 0)
    },
    /** 后端是否已截断 */
    isTruncated: (state) => Boolean(state.result?.truncated),
    /** 后端 stage 状态 → 关键节点状态映射,5 节点 */
    keyStageMap: (state) => {
      const set = new Set(state.stages.map(s => s.stage))
      return KEY_STAGES.map(stage => ({
        stage,
        label: STAGE_LABELS[stage] || stage,
        reached: set.has(stage),
        latency: state.stages.find(s => s.stage === stage)?.latencyMs,
      }))
    },
    /** 可读的 latency 摘要 */
    latencySummary: (state) => {
      if (!state.latencyDetail) return null
      return {
        graph: formatMs(state.latencyDetail.graph_ms),
        generate: formatMs(state.latencyDetail.generate_ms),
        validate: formatMs(state.latencyDetail.validate_ms),
        execute: formatMs(state.latencyDetail.execute_ms),
        total: formatMs(state.latencyDetail.total_ms),
      }
    },
  },

  actions: {
    /**
     * 重置除 query 之外的所有结果字段。
     */
    reset() {
      this.stages = []
      this.generatedSql = ''
      this.channel = ''
      this.result = null
      this.answer = ''
      this.answerConfidence = 0
      this.sqlStatus = ''
      this.error = null
      this.latencyDetail = null
      this.requestId = ''
    },

    /**
     * 累计阶段:对 key 节点去重,保留首次 latency。
     */
    pushStage(stage, latencyMs) {
      if (!stage) return
      if (!KEY_STAGES.includes(stage)) {
        // 关键节点之外(如 ANSWER_RENDERED / DONE)也记录,便于完整展示
        this.stages.push({ stage, latencyMs: latencyMs || 0 })
        return
      }
      if (this.stages.some(s => s.stage === stage)) return
      this.stages.push({ stage, latencyMs: latencyMs || 0 })
    },

    /**
     * 友好错误提示(可读建议)。
     */
    setError(type, message) {
      this.error = { type: type || 'SYSTEM_ERROR', message: message || '未知错误' }
      try {
        let hint = ''
        if (type === 'SQL_REJECTED') {
          hint = '查询被安全规则拒绝,可换种问法或简化条件'
        } else if (type === 'NEED_CLARIFICATION') {
          hint = '信息不足,请补充商品/时间/仓库等关键信息'
        } else if (type === 'system_error' || type === 'SYSTEM_ERROR') {
          hint = '服务异常,请重试'
        } else {
          hint = '查询失败,请稍后重试'
        }
        ElMessage?.error?.(`${hint}: ${message || type}`) || (() => {})()
      } catch (_) { /* ElMessage 不可用时静默 */ }
    },

    /**
     * 启动一次查询。同步流式消费 fetchT2sqlStream。
     */
    async runQuery(question) {
      const q = String(question || '').trim()
      if (!q) {
        this.setError('BAD_REQUEST', '请输入查询问题')
        return
      }
      if (this.loading) return

      // 先 abort 上一轮
      if (this.controller) {
        try { this.controller.abort() } catch (_) {}
        this.controller = null
      }

      this.reset()
      this.query = q
      this.loading = true

      const controller = new AbortController()
      this.controller = controller

      // 本地生成 request_id
      const requestId = (typeof crypto !== 'undefined' && crypto.randomUUID)
        ? `t2sql_${crypto.randomUUID()}`
        : `t2sql_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
      this.requestId = requestId

      try {
        for await (const { event, data } of fetchT2sqlStream({
          question: q,
          requestId,
          signal: controller.signal,
        })) {
          this._dispatchEvent(event, data)
        }
      } catch (err) {
        if (err?.name === 'AbortError') {
          // 用户主动中止,不当作错误弹
          return
        }
        const type = err?.status === 401 ? 'AUTH_ERROR' : 'NETWORK_ERROR'
        this.setError(type, err?.message || '网络异常')
      } finally {
        this.loading = false
        if (this.controller === controller) {
          this.controller = null
        }
      }
    },

    /**
     * 事件分发:根据 event 名,落到对应 state。
     */
    _dispatchEvent(event, data) {
      if (!data) return
      switch (event) {
        case 'status': {
          const stage = data.stage
          const latencyMs = Number(data.latency_ms) || 0
          this.pushStage(stage, latencyMs)
          // 后端在终态会一次性推 latency_detail,通过 last status 顺带捎上
          if (data.latency_detail) {
            this.latencyDetail = data.latency_detail
          }
          break
        }
        case 'sql': {
          this.generatedSql = data.generated_sql || ''
          this.channel = data.channel || ''
          this.pushStage('SQL_GENERATED', this.latencyDetail?.generate_ms)
          break
        }
        case 'result': {
          this.result = {
            columns: data.columns || [],
            rows: data.rows || [],
            row_count: data.row_count || (Array.isArray(data.rows) ? data.rows.length : 0),
            summary: data.summary || '',
            execution_time_ms: data.execution_time_ms || 0,
            truncated: Boolean(data.truncated),
          }
          if (data.latency_detail) {
            this.latencyDetail = data.latency_detail
          }
          this.pushStage('QUERY_EXECUTED', data.execution_time_ms)
          break
        }
        case 'answer': {
          this.answer = data.text || ''
          this.answerConfidence = data.confidence || 0
          this.sqlStatus = data.sql_status || ''
          break
        }
        case 'error': {
          this.setError(data.error_type || 'SYSTEM_ERROR', data.error_message || data.error || '查询失败')
          break
        }
        default:
          // 未知事件:暂存 raw 以便排查
          break
      }
    },

    /**
     * 用户点停止:中止当前流式请求。
     */
    abort() {
      if (this.controller) {
        try { this.controller.abort() } catch (_) {}
        this.controller = null
      }
      this.loading = false
    },

    /**
     * 提交反馈(👍/👎)。
     */
    async submitFeedback(rating, comment = '') {
      if (!this.requestId) {
        try { ElMessage?.warning?.('暂无结果可反馈') } catch (_) {}
        return
      }
      try {
        const res = await postT2sqlFeedback({
          messageId: this.requestId,
          rating,
          comment,
          traceId: this.requestId,
        })
        try { ElMessage?.success?.('反馈已提交') } catch (_) {}
        return res
      } catch (err) {
        try { ElMessage?.error?.(`反馈失败: ${err?.message || err}`) } catch (_) {}
        throw err
      }
    },
  },
})
