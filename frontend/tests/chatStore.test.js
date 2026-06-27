import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const mockApi = vi.hoisted(() => ({
  listUsers: vi.fn().mockResolvedValue([]),
  createUser: vi.fn(),
  getUserProfile: vi.fn(),
  updateUserProfile: vi.fn(),
  uploadAvatar: vi.fn(),
  registerUser: vi.fn(),
  loginUser: vi.fn(),
  getAuthToken: vi.fn(() => ''),
  setAuthToken: vi.fn(),
  clearAuthToken: vi.fn(),
  createSession: vi.fn(),
  fetchAgentStream: vi.fn(),
  listSessions: vi.fn(),
  getSessionMessages: vi.fn(),
  deleteSession: vi.fn(),
  submitFeedback: vi.fn(),
  getSessionFeedback: vi.fn(),
}))

vi.mock('../src/api/agent.js', () => ({
  ...mockApi,
  STORAGE_KEYS: {
    accessToken: 'yunxi.access_token',
    userId: 'yunxi.user_id',
    username: 'yunxi.username',
  },
}))

import { useChatStore } from '../src/stores/chatStore.js'
import { useUserStore } from '../src/stores/userStore.js'

describe('chatStore regressions', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.clearAllMocks()
    mockApi.getAuthToken.mockReturnValue('')
    mockApi.listUsers.mockResolvedValue([])
    mockApi.listSessions.mockResolvedValue([])
    mockApi.getSessionMessages.mockResolvedValue([])
    mockApi.getSessionFeedback.mockResolvedValue([])
  })

  it('keeps assistant text after trace rows are inserted before it', async () => {
    const chatStore = useChatStore()
    const userStore = useUserStore()

    userStore.currentUser = { id: 'u1', username: 'tester' }
    chatStore.currentSessionId = 's1'
    chatStore.sessions = { s1: [] }
    chatStore.sessionList = [{ id: 's1', title: '旧会话', updated_at: '2026-06-24T01:00:00' }]
    chatStore.loadedForUser = 'u1'

    mockApi.listSessions.mockResolvedValue([
      { id: 's1', title: 'UI_CHAT_OK', updated_at: '2026-06-24T01:42:00' },
    ])
    mockApi.fetchAgentStream.mockImplementation(async (_sessionId, _prompt, onEvent) => {
      onEvent('trace', {
        round: 1,
        stage: 'reasoning_start',
        content: '开始推理',
        status: 'running',
      })
      onEvent('text', 'UI_CHAT_OK')
      onEvent('trace', {
        round: 1,
        stage: 'reasoning_end',
        content: '本轮结束',
        status: 'success',
      })
    })

    await chatStore.sendMessage('请只回复 UI_CHAT_OK')

    const messages = chatStore.sessions.s1
    expect(messages.find((msg) => msg.role === 'assistant')?.content).toBe('UI_CHAT_OK')
    expect(messages.find((msg) => msg.role === 'trace_round')?.events).toHaveLength(2)
    expect(chatStore.sessionList[0]?.title).toBe('UI_CHAT_OK')
  })

  it('refreshes session list after creating a new session even when cache is warm', async () => {
    const chatStore = useChatStore()
    const userStore = useUserStore()

    userStore.currentUser = { id: 'u1', username: 'tester' }
    chatStore.loadedForUser = 'u1'
    chatStore.sessionList = [{ id: 's-old', title: '旧会话', updated_at: '2026-06-24T01:00:00' }]

    mockApi.createSession.mockResolvedValue('s-new')
    mockApi.listSessions.mockResolvedValue([
      { id: 's-new', title: '新会话', updated_at: '2026-06-24T01:45:00' },
      { id: 's-old', title: '旧会话', updated_at: '2026-06-24T01:00:00' },
    ])

    await chatStore.newSession()

    expect(mockApi.listSessions).toHaveBeenCalledTimes(1)
    expect(chatStore.currentSessionId).toBe('s-new')
    expect(chatStore.sessionList[0]?.id).toBe('s-new')
  })
})
