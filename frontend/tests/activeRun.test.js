import test from 'node:test'
import assert from 'node:assert/strict'
import { rememberRun, activeRun, forgetRun } from '../src/api/activeRun.js'
import { startChatRun } from '../src/api/runStream.js'

const handle = { run_id: 'run_42', cancel_token: 'private' }
const turn = { role: 'user', content: 'prompt', timestamp: 123 }

test('恢复记录只适用于原会话和未答复的原消息，旧任务结束不会清除新任务', t => {
  let value = ''
  globalThis.sessionStorage = {
    setItem: (_, data) => { value = data },
    getItem: () => value,
    removeItem: () => { value = '' },
  }
  t.after(() => { delete globalThis.sessionStorage })
  assert.ok(rememberRun(handle, 's', turn))
  assert.ok(!value.includes('prompt'))
  assert.equal(activeRun('other', turn), null)
  assert.equal(activeRun('s', { ...turn, timestamp: 124 }), null)
  assert.equal(activeRun('s', { ...turn, role: 'assistant' }), null)
  forgetRun('old')
  assert.equal(activeRun('s', turn).run_id, 'run_42')
  forgetRun(handle.run_id)
  assert.equal(activeRun('s', turn), null)
  value = '{'
  assert.equal(activeRun('s', turn), null)
})

test('重新打开原运行只读事件流，不再次提交或传递取消令牌', async () => {
  const calls = [], events = []
  await startChatRun({}, (name, data) => events.push([name, data]), {
    resume: handle,
    request: async (url, init) => {
      calls.push([url, init.method || 'GET'])
      return new Response('id: 0-1\nevent: final\ndata: {"response":"done"}\n\nid: 0-2\nevent: done\ndata: {}\n\n')
    },
  })
  assert.deepEqual(calls, [['/api/runs/run_42/events', 'GET']])
  assert.equal(events[1][1].response, 'done')
  assert.ok(!JSON.stringify(events).includes('private'))
})

test('恢复后仍可停止原任务', async () => {
  const controller = new AbortController()
  const calls = []
  await assert.rejects(startChatRun({}, () => controller.abort(), {
    signal: controller.signal, resume: handle,
    request: async (url, init) => {
      calls.push([url, init.headers['X-Cancel-Token']])
      return Response.json({ status: 'cancelling' })
    },
  }), { name: 'AbortError' })
  assert.deepEqual(calls, [['/api/runs/run_42/cancel', 'private']])
})
