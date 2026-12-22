import test from 'node:test'
import assert from 'node:assert/strict'
import { selectEvents, summarize } from '../src/utils/collaboration.js'

function event(id, phase, extra = {}) {
  return {
    run_id: 'r', event_id: id + ':' + phase, phase, sender: 'analyst', receiver: 'research',
    kind: 'ask', parent_task_id: 'root', task_id: 'child', message_id: 'request:child', ...extra,
  }
}

test('续读保留不同运行与重试，去除重叠的事件和重复回复', () => {
  const first = [event(1, 'requested'), event(1, 'received'), event(1, 'reply', { reply_id: 'a', duration_ms: 6 })]
  const retry = [event(2, 'requested'), event(2, 'reply', { reply_id: 'a', duration_ms: 1 })]
  const list = selectEvents([...first, ...first, ...retry])
  assert.equal(list.length, 5)
  assert.equal(selectEvents([...list, { ...first[0], run_id: 'other' }]).length, 6)
  const stats = summarize(list)
  assert.equal(stats.messages, 2)
  assert.equal(stats.requests, 2)
  assert.equal(stats.duration, 7)
  assert.equal(stats.successRate, '100%')
})

test('按父子任务筛选，未完成请求不计入成功率', () => {
  const list = [event(1, 'requested'), event(1, 'blocked'), event(2, 'requested'),
    event(2, 'timeout'), event(3, 'requested'), event(4, 'requested', { task_id: 'other' })]
  assert.equal(selectEvents(list, 'root').length, 6)
  const stats = summarize(selectEvents(list, 'child'))
  assert.equal(stats.routes[0].pending, 1)
  assert.equal(stats.routes[0].errors, 2)
  assert.equal(stats.blocked, 1)
  assert.equal(stats.successRate, '0%')
  assert.equal(summarize(list.slice(0, 1)).successRate, '—')
})

test('协作决策耗时不重复计入请求，缺失用量与零值分开', () => {
  const list = [event(1, 'round', { tokens: null, duration_ms: 10 })]
  assert.equal(summarize(list).tokens, null)
  const stats = summarize([...list, event(2, 'round', { tokens: 0 })])
  assert.equal(stats.tokens, 0)
  assert.equal(stats.measured, 1)
  assert.equal(stats.rounds, 2)
  assert.equal(stats.duration, 0)
  assert.equal(stats.routes.length, 0)
})
