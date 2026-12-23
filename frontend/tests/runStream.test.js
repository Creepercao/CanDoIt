import assert from 'node:assert/strict'
import test from 'node:test'
import { followRun } from '../src/api/runStream.js'

const frame = (n, type, data = {}) =>
  'id: 0-' + n + '\r\nevent: ' + type + '\r\ndata: ' + JSON.stringify(data) + '\r\n\r\n'
const delay = async () => {}

test('中文分片、心跳和断线半帧仅从最后完整事件恢复', async () => {
  const calls = [], events = []
  const request = async (url, { headers }) => {
    calls.push(headers['Last-Event-ID'])
    if (calls.length === 1) {
      const bytes = new TextEncoder().encode(': heartbeat\n\n' + frame(9, 'token', { text: '中文' }) + 'id: 0-10\ndata: {')
      return new Response(new ReadableStream({
        start(c) {
          for (const b of bytes) c.enqueue(Uint8Array.of(b))
          c.close()
        },
      }))
    }
    return new Response(frame(9, 'token') + frame(10, 'a2a') + frame(11, 'final') + frame(12, 'done'))
  }
  await followRun('r', (event, data) => events.push([event, data.text]), { request, delay })
  assert.deepEqual(calls, [undefined, '0-9'])
  assert.deepEqual(events.map(e => e[0]), ['token', 'reconnecting', 'a2a', 'final', 'done'])
  assert.equal(events[0][1], '中文')
})

test('暂时不可用时限次退避，过期或回调报错立即停止', async () => {
  let count = 0
  await assert.rejects(followRun('r', () => {}, { delay,
    request: async () => { count++; return new Response('', { status: 503 }) },
  }), /连接中断/)
  assert.equal(count, 6)
  await assert.rejects(followRun('r', () => {}, { delay,
    request: async () => new Response('', { status: 404 }),
  }), /已过期/)
  await assert.rejects(followRun('r', () => { throw new Error('render') }, { delay,
    request: async () => new Response(frame(1, 'token')),
  }), /render/)
})

test('停止信号中断重连等待，错误终态不再重连', async () => {
  const controller = new AbortController()
  await assert.rejects(followRun('r', () => controller.abort(), {
    signal: controller.signal, request: async () => new Response(''),
  }), { name: 'AbortError' })
  const events = []
  await followRun('r', e => events.push(e), { request: async () => new Response(frame(1, 'error')) })
  assert.deepEqual(events, ['error'])
})
