/**
 * P11: Text-to-SQL Tab 烟囱测。
 * - fetchT2sqlStream 解析 5 帧 SSE
 * - text2sqlStore.runQuery 累加 stages/sql/result
 * - text2sqlStore.abort 触发 controller.abort
 * - Text2SqlView.vue mount 显示空状态 chip
 * - Text2SqlView.vue 模拟 runQuery 完成 → 渲染 SQL + 结果表
 */

import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h } from 'vue'
import { fetchT2sqlStream, __test__ } from '../src/api/t2sql.js'
import { useText2sqlStore } from '../src/stores/text2sqlStore.js'
import Text2SqlView from '../src/views/Text2SqlView.vue'

// ============== Mock fetchT2sqlStream 用的 SSE 帧生成器 ==============

function makeSseStream(frames) {
  const text = frames
    .map(f => {
      if (f.__done) return 'data: [DONE]\n\n'
      return `event: ${f.event}\ndata: ${JSON.stringify(f.data)}\n\n`
    })
    .join('')
  const encoder = new TextEncoder()
  // 模拟一个 Response: ok=true, body 用 getReader 流式喂数据
  return {
    ok: true,
    status: 200,
    statusText: 'OK',
    body: {
      getReader() {
        const chunks = [encoder.encode(text)]
        let i = 0
        return {
          async read() {
            if (i >= chunks.length) return { value: undefined, done: true }
            const value = chunks[i++]
            return { value, done: false }
          },
          releaseLock() {},
          cancel() { return Promise.resolve() },
        }
      },
    },
  }
}

// ============== 1) fetchT2sqlStream — async iterator 解析 5 帧 SSE ==============

describe('fetchT2sqlStream', () => {
  it('parses 5 SSE frames via async iterator and stops at [DONE]', async () => {
    const events = []
    const frameList = [
      { event: 'status', data: { stage: 'RECEIVED', latency_ms: 5 } },
      { event: 'status', data: { stage: 'GRAPH_PLANNED', latency_ms: 80, latency_detail: { graph_ms: 80, total_ms: 80 } } },
      { event: 'sql', data: { generated_sql: 'SELECT 1', channel: 'template' } },
      { event: 'result', data: { columns: ['x'], rows: [{ x: 1 }], row_count: 1, summary: 'ok', execution_time_ms: 12, truncated: false } },
      { __done: true },
    ]
    const response = makeSseStream(frameList)
    globalThis.fetch = vi.fn(async () => response)

    for await (const evt of fetchT2sqlStream({ question: 'test' })) {
      events.push(evt)
    }
    expect(events).toHaveLength(4)
    expect(events[0]).toEqual({ event: 'status', data: { stage: 'RECEIVED', latency_ms: 5 } })
    expect(events[1].event).toBe('status')
    expect(events[2]).toEqual({ event: 'sql', data: { generated_sql: 'SELECT 1', channel: 'template' } })
    expect(events[3].event).toBe('result')
    expect(events[3].data.columns).toEqual(['x'])
  })

  it('parseSseEventBlock handles event: + data: lines and [DONE]', () => {
    const { parseSseEventBlock } = __test__
    const statusBlock = 'event: status\ndata: {"stage":"RECEIVED","latency_ms":1}\n\n'
    const parsed = parseSseEventBlock(statusBlock)
    expect(parsed.event).toBe('status')
    expect(parsed.data.stage).toBe('RECEIVED')
    expect(parseSseEventBlock('data: [DONE]\n\n')).toEqual({ __done: true })
    expect(parseSseEventBlock('not sse')).toBe(null)
  })
})

// ============== 2) text2sqlStore.runQuery — 累加 stages/sql/result ==============

describe('text2sqlStore.runQuery', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('accumulates stages, sql, result, latency across 4 SSE events', async () => {
    const store = useText2sqlStore()
    const frames = [
      { event: 'status', data: { stage: 'RECEIVED', latency_ms: 5 } },
      { event: 'status', data: { stage: 'GRAPH_PLANNED', latency_ms: 80, latency_detail: { graph_ms: 80, generate_ms: 200, validate_ms: 5, execute_ms: 12, total_ms: 297 } } },
      { event: 'sql', data: { generated_sql: 'SELECT name FROM products', channel: 'model' } },
      { event: 'result', data: { columns: ['name'], rows: [{ name: 'iPhone' }, { name: 'iPad' }], row_count: 2, summary: '共 2 件商品', execution_time_ms: 12, truncated: false } },
      { __done: true },
    ]
    globalThis.fetch = vi.fn(async () => makeSseStream(frames))

    await store.runQuery('查询商品')

    expect(store.loading).toBe(false)
    expect(store.query).toBe('查询商品')
    // 关键节点:RECEIVED / GRAPH_PLANNED / SQL_GENERATED / QUERY_EXECUTED
    const reached = store.stages.map(s => s.stage)
    expect(reached).toContain('RECEIVED')
    expect(reached).toContain('GRAPH_PLANNED')
    expect(reached).toContain('SQL_GENERATED')
    expect(reached).toContain('QUERY_EXECUTED')
    expect(store.generatedSql).toBe('SELECT name FROM products')
    expect(store.channel).toBe('model')
    expect(store.result.columns).toEqual(['name'])
    expect(store.result.rows).toEqual([{ name: 'iPhone' }, { name: 'iPad' }])
    expect(store.result.summary).toBe('共 2 件商品')
    expect(store.latencyDetail.total_ms).toBe(297)
    expect(store.hasResult).toBe(true)
  })
})

// ============== 3) text2sqlStore.abort — controller.abort 触发 ==============

describe('text2sqlStore.abort', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('aborts the current controller', () => {
    const store = useText2sqlStore()
    // 模拟一个 controller
    const abortFn = vi.fn()
    store.controller = { abort: abortFn }
    store.loading = true
    store.abort()
    expect(abortFn).toHaveBeenCalledTimes(1)
    expect(store.loading).toBe(false)
    expect(store.controller).toBe(null)
  })
})

// ============== 4) Text2SqlView.vue mount — 空状态 chip + 点击填入 ==============

describe('Text2SqlView', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('mounts and shows 3 sample chips; clicking fills query', async () => {
    const wrapper = mount(Text2SqlView, {
      global: {
        stubs: {
          // Element Plus 不在测试环境,直接 stub 掉 ElMessage 等副作用
          'el-message': true,
        },
      },
    })
    // 初始应展示 3 个示例 chip
    const chips = wrapper.findAll('.t2sql-chip')
    expect(chips).toHaveLength(3)
    expect(chips[0].text()).toContain('iPhone')
    // 点击第一个 chip,store.query 应被填入
    await chips[0].trigger('click')
    const store = useText2sqlStore()
    expect(store.query).toContain('iPhone')
    // 至少有一个 textarea 绑定到 store.query
    expect(wrapper.find('.t2sql-textarea').exists()).toBe(true)
  })
})

// ============== 5) Text2SqlView.vue — 模拟 runQuery 完成 → 渲染 SQL + 结果表 ==============

describe('Text2SqlView after query', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('renders SQL block and result table when store has data', async () => {
    const store = useText2sqlStore()
    // 直接 mutate store state,模拟流式累加完成
    store.query = '查询 iPhone 库存'
    store.generatedSql = 'SELECT name, stock FROM products'
    store.channel = 'model'
    store.stages = [
      { stage: 'RECEIVED', latencyMs: 5 },
      { stage: 'GRAPH_PLANNED', latencyMs: 80 },
      { stage: 'SQL_GENERATED', latencyMs: 200 },
      { stage: 'QUERY_EXECUTED', latencyMs: 12 },
    ]
    store.latencyDetail = { graph_ms: 80, generate_ms: 200, validate_ms: 5, execute_ms: 12, total_ms: 297 }
    store.result = {
      columns: ['name', 'stock'],
      rows: [
        { name: 'iPhone 15', stock: 100 },
        { name: 'iPhone 14', stock: 50 },
      ],
      row_count: 2,
      summary: '共 2 条结果',
      execution_time_ms: 12,
      truncated: false,
    }
    store.answer = 'iPhone 15 还有 100 台库存,iPhone 14 还有 50 台。'

    const wrapper = mount(Text2SqlView, {
      global: {
        stubs: { 'el-message': true },
      },
    })
    await wrapper.vm.$nextTick()

    // SQL 框显示
    const sqlPre = wrapper.find('.t2sql-sql-pre')
    expect(sqlPre.exists()).toBe(true)
    expect(sqlPre.text()).toContain('SELECT name, stock FROM products')

    // 通道 tag(model → 蓝色 class)
    const channelTag = wrapper.find('.t2sql-channel-model')
    expect(channelTag.exists()).toBe(true)

    // 阶段条:5 个关键节点 pill
    const stagePills = wrapper.findAll('.t2sql-stage')
    expect(stagePills.length).toBe(5)
    const donePills = wrapper.findAll('.t2sql-stage-done')
    expect(donePills.length).toBe(4)

    // 结果表:列头 2 个,行 2 个
    const ths = wrapper.findAll('.t2sql-table thead th')
    expect(ths).toHaveLength(2)
    expect(ths[0].text()).toBe('name')
    const trs = wrapper.findAll('.t2sql-table tbody tr')
    expect(trs).toHaveLength(2)

    // 客服回复
    expect(wrapper.find('.t2sql-answer-text').text()).toContain('iPhone 15')

    // latency 摘要
    const latency = wrapper.find('.t2sql-latency')
    expect(latency.exists()).toBe(true)
    expect(latency.text()).toContain('total: 297ms')
  })
})
