// Временный сервер демонстрации UC-3. Не входит в клиентскую сборку.
import { readFileSync } from 'node:fs'
const raw = JSON.parse(
  readFileSync(
    new URL(
      '../../data/raw/dataset_case_effectiveness_2.json',
      import.meta.url,
    ),
    'utf8',
  ),
)
const byId = (items) => new Map(items.map((item) => [item.id, item]))
const users = byId(raw.users),
  projects = byId(raw.projects)
const tags = new Set(raw.releases.map((r) => r.tag))
const checks = ['lint_status', 'test_status', 'sast_status']
const records = raw.merge_requests.map((m) => {
  const user = users.get(m.author.id),
    project = projects.get(m.project_id)
  const pipeline = raw.pipelines.find((p) => p.mr_iid === m.iid)
  const threads = []
  for (const t of raw.discussions.filter((t) => t.mr_iid === m.iid)) {
    const notes = t.notes.filter((n) => !n.system && n.resolvable)
    if (!notes.length) continue
    const resolved = notes.every((n) => n.resolved)
    const resolver = resolved ? notes[0].resolved_by?.id : null
    threads.push({
      id: t.id,
      resolved,
      self: resolved && resolver === user.id,
      resolver: users.get(resolver)?.username,
    })
  }
  return {
    iid: m.iid,
    title: m.title,
    date: m.created_at.slice(0, 10),
    actor: user.username,
    type: user.actor_type,
    role: user.role,
    project: project.path,
    group: project.group_path,
    state: m.state,
    release:
      m.state === 'merged' && tags.has(m.release_tag) ? m.release_tag : null,
    threads,
    checks: checks.map((k) => pipeline?.[k] ?? 'missing'),
  }
})
const dimensions = ['actor', 'type', 'role', 'project', 'group']
const unique = (rows, key) => [...new Set(rows.map((m) => m[key]))].sort()
const catalog = Object.fromEntries(
  dimensions.map((k) => [k, unique(records, k)]),
)
function select(f) {
  return records.filter(
    (m) =>
      dimensions.every((k) => !f[k] || f[k] === m[k]) &&
      (!f.from || m.date >= f.from) &&
      (!f.to || m.date < f.to),
  )
}
function fraction(rows, match) {
  const n = rows.filter(match).length,
    d = rows.length
  return { n, d, value: d ? (100 * n) / d : null }
}
function summarize(rows, label, weights) {
  const threads = rows.flatMap((m) => m.threads)
  const resolved = threads.filter((t) => t.resolved)
  const metrics = [
    fraction(rows, (m) => m.state === 'merged'),
    fraction(rows, (m) => m.release),
    fraction(rows, (m) => m.state === 'closed'),
    fraction(threads, (t) => !t.resolved),
    fraction(resolved, (t) => t.self),
    ...checks.map((_, i) => {
      const values = rows.map((m) => m.checks[i])
      const count = (s) => values.filter((v) => v === s).length
      return {
        ...fraction(
          values.filter((s) => s === 'success' || s === 'failed'),
          (s) => s === 'success',
        ),
        failed: count('failed'),
        missing: count('missing'),
        unconfigured: count('not_configured'),
      }
    }),
  ]
  const sum = weights.reduce((a, b) => a + b, 0)
  const incomplete = metrics.some((m, i) => weights[i] > 0 && m.value === null)
  const contributions = metrics.map(({ value }, i) =>
    !weights[i]
      ? 0
      : value === null
        ? null
        : (weights[i] / sum) * (i === 2 || i === 3 ? 100 - value : value),
  )
  const score = incomplete ? null : contributions.reduce((a, b) => a + b, 0)
  return {
    label,
    count: rows.length,
    opened: rows.filter((m) => m.state === 'opened').length,
    unknownResolvers: resolved.filter((t) => !t.resolver).length,
    metrics,
    score,
    contributions,
  }
}
export function report({ filters, weights }) {
  if (
    !Array.isArray(weights) ||
    weights.length !== 8 ||
    weights.some((w) => !Number.isFinite(w) || w < 0) ||
    !weights.some(Boolean) ||
    !Number.isFinite(weights.reduce((a, b) => a + b, 0))
  )
    throw Error('Проверьте веса')
  const rows = select(filters)
  const groups = {}
  for (const key of ['type', 'actor', 'role', 'project']) {
    const labels =
      key === 'type' ? ['ai_agent', 'human', 'unknown'] : unique(rows, key)
    groups[key] = labels.map((label) => {
      const group = rows.filter((m) => m[key] === label)
      const summary = summarize(group, label, weights)
      if (key === 'actor')
        Object.assign(summary, { role: group[0].role, type: group[0].type })
      return summary
    })
  }
  // В профиле сохраняем ограничения проекта, роли и периода для всех групп.
  const cohort = select({ ...filters, actor: '', type: '' })
  const comparison = groups.type.map(({ label }) =>
    summarize(
      cohort.filter((m) => m.type === label),
      label,
      weights,
    ),
  )
  return {
    comparison,
    catalog,
    groups,
    filters,
    weights,
    total: rows.length,
    method: 'demo-fr4-draft',
  }
}
export function install(server) {
  server.middlewares.use('/demo-fr4', async (req, res) => {
    res.setHeader('Content-Type', 'application/json; charset=utf-8')
    try {
      const url = new URL(req.url, 'http://localhost')
      if (url.pathname === '/explain') {
        const filters = Object.fromEntries(url.searchParams)
        const i = Number(filters.metric)
        const items = select(filters).flatMap((m) => {
          const base = {
            mr: m.iid,
            project: m.project,
            actor: m.actor,
            title: m.title,
          }
          if (i === 3 || i === 4)
            return m.threads
              .filter((t) => i === 3 || t.resolved)
              .map((t) => ({
                ...base,
                source: t.id,
                status: t.resolved
                  ? t.self
                    ? 'Сам автор'
                    : (t.resolver ?? 'Автор неизвестен')
                  : 'Не разрешён',
              }))
          return [
            {
              ...base,
              source: i >= 5 ? checks[i - 5] : 'MR',
              status:
                i >= 5
                  ? m.checks[i - 5]
                  : i === 1
                    ? (m.release ?? 'Без релиза')
                    : m.state,
            },
          ]
        })
        return res.end(JSON.stringify(items))
      }
      if (
        !['/score', '/export'].includes(url.pathname) ||
        req.method !== 'POST'
      ) {
        res.statusCode = 404
        return res.end('{}')
      }
      let body = ''
      for await (const part of req) {
        body += part
        if (body.length > 32000) throw Error('Слишком большой запрос')
      }
      res.end(JSON.stringify(report(JSON.parse(body))))
    } catch {
      res.statusCode = 400
      res.end('{}')
    }
  })
}
