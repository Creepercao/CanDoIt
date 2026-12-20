// Preserve the historical batch order even when the saved list is sorted by creation time.
export function planScenarioRestore(ids, scenarios, approved = []) {
  const byId = new Map(scenarios.map(row => [row.id, row]))
  const archived = []
  const missing = []
  const selected = []
  const restoreArchives = {}
  for (const id of ids) {
    const row = byId.get(id)
    if (!row) {
      missing.push(id)
      continue
    }
    if (row.archived_at) {
      archived.push(row)
      if (!approved.includes(id)) continue
      restoreArchives[id] = row.archived_at
    }
    selected.push(id)
  }
  return { archived, missing, selected, restoreArchives }
}
