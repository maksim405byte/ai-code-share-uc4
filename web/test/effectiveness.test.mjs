import test from 'node:test'
import assert from 'node:assert/strict'
import {
  payload,
  defaults,
  limits,
  sources,
  compare,
  summary,
  downloadReport,
} from '../src/api/effectiveness.ts'
const directory = {
  people: [{ author_id: 8 }, { author_id: 2 }, { author_id: 5 }],
  authors: new Map([
    [8, 'QA'],
    [2, 'Human'],
    [5, 'Planner'],
  ]),
  projects: new Map([
    [101, 'web'],
    [103, 'api'],
  ]),
  parents: new Map([
    [101, 'shop'],
    [103, 'shop'],
  ]),
}
const params = {
  filters: {
    actor: 'QA',
    project: 'api',
    group: 'shop',
    from: '2026-02-01',
    to: '2026-03-01',
  },
  weights: defaults,
  limits,
}
const signal = new AbortController().signal
test('фильтры и профиль У5 в формате FastAPI', () => {
  const b = payload(params, directory, 'actor')
  assert.deepEqual(b.author_ids, [8])
  assert.deepEqual(b.project_ids, [103])
  assert.equal(b.created_from, '2026-02-01T00:00:00Z')
  assert.equal(b.created_to, '2026-03-01T00:00:00Z')
  assert.equal(b.group_by, 'author')
  assert.deepEqual(Object.values(b.weights), [15, 10, 5, 20, 20, 10, 15, 5])
  assert.deepEqual(
    Object.values(b.thresholds).map((x) => x.min_denominator),
    [5, 5, 5, 5, 1, 5, 5, 5],
  )
})
test('сравнение исключает выбранного автора, сохраняет период, проект и веса', async (t) => {
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    assert.equal(url, '/api/v1/effectiveness/score')
    const b = JSON.parse(init.body)
    assert.deepEqual(b, {
      ...payload(params, directory, 'type'),
      author_ids: [2, 5],
      actor_types: ['human', 'ai_agent'],
    })
    return Response.json({ groups: [] })
  })
  await compare(params, directory, 'QA', signal)
})
test('выгрузка передаёт формат в query и те же настройки, что оценка', async (t) => {
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    assert.equal(url, '/api/v1/effectiveness/export?format=xlsx')
    assert.deepEqual(
      JSON.parse(init.body),
      payload(params, directory, 'project'),
    )
    return new Response('xlsx')
  })
  assert.equal(
    await (await downloadReport(params, directory, 'project', 'xlsx')).text(),
    'xlsx',
  )
})
test('E5 учитывает всех разрешивших и исключает individual_note, проверки привязаны к проекту и IID', () => {
  const a = { iid: 1, project_id: 101, author_id: 8 },
    b = { ...a, project_id: 103, author_id: 2 }
  const note = { resolvable: true, resolved: true, resolved_by: 8 }
  const thread = {
    ...a,
    discussion_id: 'd1',
    notes: [note, { ...note, resolved_by: 2 }],
  }
  const trace = {
    rows: [a, b],
    threads: [
      thread,
      { ...thread, individual_note: true },
      { ...thread, notes: [note, { ...note, system: true, resolved_by: 2 }] },
    ],
    pipelines: [{ ...b, lint: 'failed' }],
  }
  assert.deepEqual(
    sources(trace, directory, 4).map((x) => x.status),
    ['Автор неизвестен', 'Сам автор'],
  )
  assert.deepEqual(
    sources(trace, directory, 5).map((x) => x.status),
    ['missing', 'failed'],
  )
})
test('малый срез скрывает балл и поясняет пороги, доли переводятся в проценты', () => {
  const metrics = Object.fromEntries(
    defaults.map((_, i) => [
      'E' + (i + 1),
      { value: 0.25, denominator: 4, coverage: {}, reasons: [] },
    ]),
  )
  metrics.E8 = {
    ...metrics.E8,
    value: null,
    min_denominator: 5,
    reasons: [{ code: 'min_denominator' }],
  }
  const row = summary({ mr_count: 3, metrics, score: null }, 'QA', params)
  assert.equal(row.metrics[0].value, 25)
  assert.equal(row.metrics[7].value, null)
  assert.equal(row.score, null)
  assert.deepEqual(row.reasons, ['MR: 3 из 5', 'Треды: 4 из 5', 'SAST: 4 из 5'])
})

function singleMetric(code, mrCount, threads) {
  const weights = defaults.map((_, i) => (i + 1 === code ? 1 : 0))
  const metrics = Object.fromEntries(
    weights.map((weight, i) => [
      'E' + (i + 1),
      {
        value: weight ? 0.5 : null,
        denominator: i === 3 ? threads : i === 4 ? 1 : mrCount,
        coverage: {},
        reasons: [],
        contribution: weight * 50,
      },
    ]),
  )
  return summary({ mr_count: mrCount, metrics, score: 50 }, 'QA', {
    ...params,
    weights,
  })
}

test('только E1: отсутствие тредов и проверок не скрывает балл', () => {
  const row = singleMetric(1, 5, 0)
  assert.equal(row.score, 50)
  assert.deepEqual(row.reasons, [])
  assert.equal(row.contributions[7], 0)
})

test('только E4: минимум MR не применяется', () => {
  assert.equal(singleMetric(4, 1, 5).score, 50)
})

test('только E5: порог учитывает все подходящие треды, включая открытые', () => {
  const row = singleMetric(5, 1, 4)
  assert.equal(row.score, null)
  assert.deepEqual(row.reasons, ['Треды: 4 из 5'])
  assert.equal(singleMetric(5, 1, 5).score, 50)
})
