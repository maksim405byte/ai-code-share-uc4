import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { explain, load, exportUrl } from '../src/api/client.ts'
import { pct } from '../src/format.ts'

const filters = { coverage: 'merged', measure: 'churn', release: 'all' }
const signal = new AbortController().signal
test.beforeEach((t) => {
  t.mock.method(globalThis, 'fetch', async (path) =>
    Response.json(JSON.parse(await readFile('public' + path, 'utf8'))),
  )
})
test('доли в карточках по релизам', async () => {
  for (const [release, expected] of [
    ['all', ['69,6 %', '28,9 %', '1,5 %']],
    ['v1.1.0', ['58,4 %', '29,3 %', '12,3 %']],
    ['v1.3.0', ['82,6 %', '17,4 %', '0,0 %']],
  ]) {
    const { data } = await load({ ...filters, release }, signal)
    assert.deepEqual(
      ['ai_agent', 'human', 'unknown'].map((a) =>
        pct(data.totals.categories[a].share),
      ),
      expected,
    )
  }
  assert.equal(pct(null), 'н/д')
})
test('без релиза учитываются только влитые MR', async () => {
  const { data } = await load(
    { ...filters, coverage: 'all', release: 'unreleased' },
    signal,
  )
  assert.equal(data.totals.mr_count, 13)
  assert.equal(data.totals.churn_lines, 6341)
})
test('трассировка неизвестного автора и MR 1', async () => {
  const f = { ...filters, release: 'v1.1.0' }
  const rows = await explain(f, { actor: 'unknown' }, signal)
  assert.deepEqual(new Set(rows.map((r) => r.iid)), new Set([6, 24]))
  assert.equal(
    rows.reduce((n, r) => n + r.churn_lines, 0),
    1045,
  )
  const files = await explain(
    f,
    { tab: 'mr', key: { project_id: 103, iid: 1 } },
    signal,
  )
  assert.deepEqual(
    files.map((r) => r.churn_lines).sort((a, b) => a - b),
    [47, 260],
  )
})
test('параметры экспорта совпадают с фильтрами', () => {
  const f = { coverage: 'all', release: 'all', measure: 'added' }
  const url = new URL(exportUrl(f, 'xlsx'), 'http://localhost')
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    ...f,
    format: 'xlsx',
  })
})
test('все комбинации фильтров открываются, суммы по категориям совпадают', async () => {
  const { trend } = await load(filters, signal)
  for (const release of ['all', ...trend.map((p) => p.release_tag)])
    for (const coverage of ['merged', 'all'])
      for (const measure of ['churn', 'added', 'mr_count']) {
        const f = { release, coverage, measure }
        const { data } = await load(f, signal)
        for (const [actor, c] of Object.entries(data.totals.categories)) {
          const rows = await explain(f, { actor }, signal)
          assert.equal(
            new Set(rows.map((r) => r.project_id + ':' + r.iid)).size,
            c.mr_count,
          )
          for (const field of ['added_lines', 'churn_lines'])
            assert.equal(
              rows.reduce((n, r) => n + r[field], 0),
              c[field],
            )
        }
      }
})
