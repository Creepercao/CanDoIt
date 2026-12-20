import test from 'node:test'
import assert from 'node:assert/strict'
import { planScenarioRestore } from '../src/utils/supportScenarioRestore.js'

const saved = [
  { id: 'd', archived_at: 'archive-d' },
  { id: 'c', archived_at: null },
  { id: 'b', archived_at: 'archive-b' },
  { id: 'a', archived_at: null },
]

test('默认仅勾选可复测场景，区分已归档和缺失项', () => {
  const plan = planScenarioRestore(['a', 'b', 'unknown', 'c'], saved)
  assert.deepEqual(plan.selected, ['a', 'c'])
  assert.deepEqual(plan.archived, [saved[2]])
  assert.deepEqual(plan.missing, ['unknown'])
  assert.deepEqual(plan.restoreArchives, {})
})

test('按原批次顺序插回确认过的归档项，不带入范围外的选择', () => {
  const plan = planScenarioRestore(['c', 'b', 'a'], saved, ['d', 'b', 'a'])
  assert.deepEqual(plan.selected, ['c', 'b', 'a'])
  assert.deepEqual(plan.restoreArchives, { b: 'archive-b' })
})

test('全部已归档时默认没有可提交的选择', () => {
  assert.deepEqual(planScenarioRestore(['b', 'd'], saved).selected, [])
})
