import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizeApproval, pendingItems } from '../src/utils/approvals.js'

test('图审批与安全面板沿用同一编号和阶段', () => {
  const request = { approval_id: 'a', run_id: 'r', requested_at: 10, gate: 'plan' }
  const normalized = normalizeApproval(request, 14000)
  assert.equal(normalized.id, 'a')
  assert.equal(normalized.stage, 'plan')
  assert.equal(normalized.age_seconds, 4)
  const list = pendingItems({ pending: [{ id: 'a' }, { id: 'b' }], run_pending: [request] })
  assert.deepEqual(list.map(item => item.id), ['a', 'b'])
  assert.equal(list[0].run_id, 'r')
  assert.equal(list[1].approval_id, undefined)
})
