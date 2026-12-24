import test from 'node:test'
import assert from 'node:assert/strict'
import { createPinia } from 'pinia'
import axios from 'axios'
import { rememberRun } from '../src/api/activeRun.js'

function storage() {
  const data = new Map()
  return {
    getItem: k => data.get(k) ?? null,
    setItem: (k, v) => data.set(k, v),
    removeItem: k => data.delete(k),
  }
}

test('恢复会话时只订阅一次，审批正确配对，完成后再次加载不重复回答', async t => {
  const adapter = axios.defaults.adapter
  const saved = []
  axios.defaults.adapter = async config => {
    if (config.method === 'put') saved.push(config.data)
    return { data: { sessions: [{ id: 's' }] }, status: 200, config }
  }
  const local = storage()
  const tab = storage()
  const turn = { role: 'user', timestamp: 42, content: 'question' }
  local.setItem('multiagent_sid', 's')
  local.setItem('multiagent_msgs', JSON.stringify([turn]))
  for (const [key, value] of Object.entries({ localStorage: local, sessionStorage: tab })) {
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, key)
    Object.defineProperty(globalThis, key, { configurable: true, value })
    t.after(() => {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor)
      else delete globalThis[key]
    })
  }
  t.after(() => { axios.defaults.adapter = adapter })
  rememberRun({ run_id: 'run_42', cancel_token: 'private' }, 's', turn)
  const request = t.mock.method(globalThis, 'fetch', async () => new Response([
    'id: 0-1\nevent: approval_required\ndata: {"approval_id":"a","run_id":"run_42"}',
    'id: 0-2\nevent: approval_resolved\ndata: {"approval_id":"a","status":"approved"}',
    'id: 0-3\nevent: final\ndata: {"response":"done","run_id":"run_42"}',
    'id: 0-4\nevent: done\ndata: {}',
  ].join('\n\n') + '\n\n'))
  const { useChatStore } = await import('../src/stores/chat.js')
  const first = useChatStore(createPinia())
  await first.loadSessions()
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(first.activeTab, 'chat')
  assert.equal(first.messages[1].thinkSteps.length, 1)
  assert.equal(first.messages[1].thinkSteps[0].status, 'approved')
  assert.equal(first.pendingApprovals.length, 0)
  assert.equal(tab.getItem('multiagent_active_run'), null)
  assert.equal(saved.length, 1)
  assert.ok(!saved[0].includes('private'))
  const next = useChatStore(createPinia())
  await next.loadSessions()
  assert.deepEqual(next.messages.map(m => m.content), ['question', 'done'])
  assert.equal(request.mock.callCount(), 1)
  assert.equal(request.mock.calls[0].arguments[0], '/api/runs/run_42/events')
})
