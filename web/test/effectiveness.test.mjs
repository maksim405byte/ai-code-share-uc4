import { test } from 'node:test'
import assert from 'node:assert/strict'
import { report } from '../mock/effectiveness.mjs'
const weights = [20, 15, 10, 15, 15, 8, 12, 5]
test('E1–E8 по контрольным данным UC-3', () => {
  const data = report({ filters: {}, weights })
  assert.equal(data.total, 260)
  assert.deepEqual(
    data.groups.type.map((g) => g.metrics.map((m) => [m.n, m.d])),
    [
      [
        [90, 177],
        [80, 177],
        [43, 177],
        [301, 629],
        [64, 328],
        [80, 102],
        [78, 113],
        [62, 62],
      ],
      [
        [34, 74],
        [31, 74],
        [20, 74],
        [116, 296],
        [68, 180],
        [39, 46],
        [34, 55],
        [24, 24],
      ],
      [
        [2, 9],
        [2, 9],
        [2, 9],
        [16, 37],
        [3, 21],
        [5, 6],
        [4, 6],
        [5, 5],
      ],
    ],
  )
  const sast = data.groups.type[0].metrics[7]
  assert.deepEqual([sast.failed, sast.unconfigured, sast.missing], [0, 103, 12])
})
test('границы периода, отсутствие результатов и нулевой вес', () => {
  const filters = {
    actor: 'ai-frontend-bot',
    project: 'shop/api',
    from: '2026-02-01',
    to: '2026-02-02',
  }
  const a = report({ filters, weights }).groups.actor[0]
  assert.equal(a.count, 1)
  assert.equal(a.metrics[5].value, null)
  assert.equal(a.score, null)
  assert.equal(
    report({ filters, weights: [1, 0, 0, 0, 0, 0, 0, 0] }).groups.actor[0]
      .score,
    100,
  )
  assert.equal(
    report({ filters: { ...filters, to: filters.from }, weights }).total,
    0,
  )
})
test('веса, обратное направление E3 и профиль на общей выборке', () => {
  const filters = { actor: 'ai-qa-bot' }
  const r = report({ filters, weights: [0, 0, 1, 0, 0, 0, 0, 0] })
  assert.equal(r.comparison[1].count, 74)
  assert.equal(
    r.groups.actor[0].score,
    100 - r.groups.actor[0].metrics[2].value,
  )
  assert.throws(() => report({ filters, weights: Array(8).fill(0) }))
  assert.throws(() => report({ filters, weights: [-1, ...weights.slice(1)] }))
})
