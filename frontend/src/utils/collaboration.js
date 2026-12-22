const terminal = new Set(['reply', 'delivered', 'failed', 'timeout', 'cancelled', 'blocked'])

// The stream cursor changes on redelivery. Use the logical event identity.
export function acceptEvent(seen, event) {
  if (!event?.run_id || !event.event_id) return false
  const key = JSON.stringify([event.run_id, event.event_id])
  if (seen.has(key)) return false
  seen.add(key)
  return true
}

export function selectEvents(events, task = '') {
  const seen = new Set()
  return events.filter(e => acceptEvent(seen, e) &&
    (!task || e.task_id === task || e.parent_task_id === task))
}

export function summarize(events) {
  const messages = new Set()
  const routes = new Map()
  let requests = 0, completed = 0, successes = 0, blocked = 0, duration = 0
  let rounds = 0, tokens = 0, measured = 0
  for (const e of events) {
    if (e.phase === 'round') {
      rounds++
      if (Number.isFinite(e.tokens)) {
        tokens += e.tokens
        measured++
      }
      continue
    }
    const key = JSON.stringify([e.sender, e.receiver])
    if (!routes.has(key)) {
      routes.set(key, { key, from: e.sender, to: e.receiver, requests: 0, pending: 0, errors: 0 })
    }
    const edge = routes.get(key)
    if (e.phase === 'requested') {
      requests++
      edge.requests++
      edge.pending++
    }
    if (e.phase === 'received') messages.add(JSON.stringify([e.run_id, e.message_id]))
    if (e.kind !== 'send' && e.reply_id) messages.add(JSON.stringify([e.run_id, e.reply_id]))
    if (!terminal.has(e.phase)) continue
    edge.pending = Math.max(0, edge.pending - 1)
    completed++
    duration += e.duration_ms ?? 0
    if (e.phase === 'reply' || e.phase === 'delivered') successes++
    else edge.errors++
    if (e.phase === 'blocked') blocked++
  }
  return {
    messages: messages.size, requests, completed, successes, blocked, duration,
    rounds, tokens: measured ? tokens : null, measured, routes: [...routes.values()],
    successRate: completed ? Math.round(100 * successes / completed) + '%' : '—',
  }
}
