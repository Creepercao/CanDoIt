// A tab can follow one chat run. Never put cancellation credentials in
// localStorage, the message transcript, or the server-side session history.
const key = 'multiagent_active_run'

export function rememberRun({ run_id, cancel_token }, sessionId, turn) {
  try {
    sessionStorage.setItem(key, JSON.stringify({
      run_id, cancel_token, sessionId, timestamp: turn.timestamp,
    }))
    return true
  } catch {
    return false
  }
}

export function activeRun(sessionId, turn) {
  try {
    const record = JSON.parse(sessionStorage.getItem(key))
    if (typeof record?.run_id !== 'string' || !record.run_id ||
        typeof record.cancel_token !== 'string' || !record.cancel_token ||
        record.sessionId !== sessionId || turn?.role !== 'user' ||
        !Number.isFinite(turn.timestamp) || turn.timestamp !== record.timestamp) return null
    return record
  } catch {
    return null
  }
}

export function forgetRun(runId) {
  try {
    if (JSON.parse(sessionStorage.getItem(key))?.run_id === runId) sessionStorage.removeItem(key)
  } catch { /* Storage may be disabled. */ }
}
