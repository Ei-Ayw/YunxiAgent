import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import MessageBubble from '../src/components/chat/MessageBubble.vue'
import ChatView from '../src/views/ChatView.vue'
import { useChatStore } from '../src/stores/chatStore.js'
import { useUserStore } from '../src/stores/userStore.js'

describe('ChatView NL2SQL hints', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
  })

  it('shows data-query empty state and SQL toggle', async () => {
    const chatStore = useChatStore()
    const userStore = useUserStore()

    userStore.currentUser = { id: 'u1', username: 'tester' }
    chatStore.currentSessionId = 's1'
    chatStore.sessions = { s1: [] }
    chatStore.initSession = vi.fn().mockResolvedValue()

    const wrapper = mount(ChatView, {
      global: {
        stubs: {
          SessionSidebar: true,
          MessageBubble: true,
        },
      },
    })

    expect(wrapper.text()).toContain('用自然语言查询数据')
    expect(wrapper.text()).toContain('查询销量最高的 10 个商品')
    expect(wrapper.find('.sql-toggle').exists()).toBe(true)
  })
})

describe('MessageBubble SQL toggle', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('renders SQL result card only when showSql is enabled', () => {
    const message = {
      id: 'm1',
      role: 'assistant',
      content: '查询完成',
      tool_results: {
        sql: {
          generated_sql: 'SELECT 1 AS a',
          columns: ['a'],
          rows: [[1]],
          exec_ms: 12,
          row_count: 1,
        },
      },
    }

    const hidden = mount(MessageBubble, {
      props: { message },
      global: {
        provide: {
          showSql: false,
        },
      },
    })
    expect(hidden.text()).not.toContain('SELECT 1 AS a')

    const shown = mount(MessageBubble, {
      props: { message },
      global: {
        provide: {
          showSql: true,
        },
      },
    })
    expect(shown.text()).toContain('SELECT 1 AS a')
  })
})
