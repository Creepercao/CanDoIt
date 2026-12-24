export function normalizeApproval(item, now = Date.now()) {
  const requested = Number(item.requested_at)
  return {
    ...item,
    id: item.approval_id || item.id,
    stage: item.stage || item.gate,
    age_seconds: item.age_seconds ?? (requested ? Math.max(0, now / 1000 - requested) : 0),
  }
}

export function pendingItems(result) {
  const byId = new Map()
  for (const entry of [...(result.pending || []), ...(result.run_pending || [])]) {
    const item = normalizeApproval(entry)
    if (item.id) byId.set(item.id, item)
  }
  return [...byId.values()]
}
