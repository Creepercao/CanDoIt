async function submitRun(payload, request, signal) {
  signal?.throwIfAborted()
  // Never retry a POST whose outcome is unknown. If Stop is clicked during
  // submission, wait for the ID so we can also stop the job on the server.
  const response = await request('/api/runs', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload), signal: AbortSignal.timeout(30000),
  })
  if (!response.ok) throw new Error('提交任务失败 ' + response.status)
  const { run_id, cancel_token } = await response.json()
  if (!run_id || !cancel_token) throw new Error('服务端未返回完整的运行信息')
  return { run_id, cancel_token }
}

export async function startChatRun(payload, onEvent, {
  signal, request = fetch, delay, resume, onSubmitted,
} = {}) {
  // On a page reload replay the retained events into a fresh view. Cursor
  // retries within that view are still incremental.
  const handle = resume ?? await submitRun(payload, request, signal)
  const { run_id, cancel_token } = handle
  if (!run_id || !cancel_token) throw new Error('无法恢复运行，缺少运行信息')
  if (!resume) onSubmitted?.(handle)
  onEvent('submitted', { run_id })
  try {
    await followRun(run_id, onEvent, { signal, request, delay })
  } catch (error) {
    if (signal?.aborted) {
      try {
        const result = await request('/api/runs/' + encodeURIComponent(run_id) + '/cancel', {
          method: 'POST', headers: { 'X-Cancel-Token': cancel_token }, signal: AbortSignal.timeout(5000),
        })
        if (!result.ok) throw new Error()
      } catch {
        throw new Error('未能确认后台任务停止，运行编号 ' + run_id)
      }
    }
    throw error
  }
}

// Only a complete SSE frame advances the cursor. Discard a torn tail on EOF.
export async function* readRunFrames(body, onChunk) {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) return
      onChunk?.()
      buffer += decoder.decode(value, { stream: true })
      const frames = buffer.split(/\r?\n\r?\n/)
      buffer = frames.pop()
      for (const frame of frames) {
        const lines = frame.split(/\r?\n/)
        const data = lines.filter(s => s.startsWith('data:')).map(s => s.slice(5).trimStart())
        if (!data.length) continue
        const id = lines.find(s => s.startsWith('id:'))?.slice(3).trim()
        const event = lines.find(s => s.startsWith('event:'))?.slice(6).trim()
        if (!event || !/^\d+-\d+$/.test(id)) throw new Error('运行事件缺少有效编号或类型')
        yield { id, event, data: JSON.parse(data.join('\n')) }
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

function newer(id, cursor) {
  if (!cursor) return true
  const [a, b] = id.split('-').map(BigInt)
  const [x, y] = cursor.split('-').map(BigInt)
  return a > x || (a === x && b > y)
}

function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    signal?.throwIfAborted()
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', abort)
      resolve()
    }, ms)
    function abort() {
      clearTimeout(timer)
      reject(signal.reason)
    }
    signal?.addEventListener('abort', abort, { once: true })
  })
}

export async function followRun(runId, onEvent, { signal, request = fetch, delay = wait } = {}) {
  const url = '/api/runs/' + encodeURIComponent(runId) + '/events'
  let cursor = ''
  let retries = 0
  let receivedFinal = false
  let warned = false
  while (true) {
    signal?.throwIfAborted()
    const headers = { Accept: 'text/event-stream' }
    if (cursor) headers['Last-Event-ID'] = cursor
    const connection = new AbortController()
    const abort = () => connection.abort()
    signal?.addEventListener('abort', abort, { once: true })
    let timer
    function resetTimeout() {
      clearTimeout(timer)
      timer = setTimeout(abort, 45000)
    }
    resetTimeout()
    let retryable = true
    try {
      const response = await request(url, { headers, signal: connection.signal, cache: 'no-store' })
      if (!response.ok) {
        retryable = response.status >= 500 || [408, 429].includes(response.status)
        throw new Error(response.status === 404 ? '运行不存在或已过期' : '连接运行失败 ' + response.status)
      }
      if (!warned && response.headers.get('X-Run-History') === 'partial') {
        warned = true
        onEvent('history_gap', { run_id: runId })
      }
      for await (const frame of readRunFrames(response.body, resetTimeout)) {
        if (!newer(frame.id, cursor)) continue
        retryable = false
        onEvent(frame.event, frame.data)
        cursor = frame.id
        retries = 0
        if (frame.event === 'error') return
        if (frame.event === 'final') receivedFinal = true
        if (frame.event === 'done') {
          if (!receivedFinal) throw new Error('运行已结束，但未收到最终结果')
          return
        }
        retryable = true
      }
    } catch (error) {
      signal?.throwIfAborted()
      if (!retryable) throw error
    } finally {
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
    }
    if (receivedFinal) return
    if (retries >= 5) throw new RunDisconnectedError('连接中断，任务可能仍在运行。运行编号 ' + runId)
    onEvent('reconnecting', { attempt: ++retries, run_id: runId })
    await delay(500 * 2 ** (retries - 1), signal)
  }
}

export class RunDisconnectedError extends Error {}
