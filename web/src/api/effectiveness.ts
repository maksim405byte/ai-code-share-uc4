import type { Actor } from './client'
const base = import.meta.env?.VITE_API_BASE || '/api/v1'
export const metrics = [
  'Успешность MR',
  'В релизе',
  'Закрыты без слияния',
  'Открытые замечания',
  'Самостоятельность',
  'Lint',
  'Тесты',
  'SAST',
]
export const defaults = [15, 10, 5, 20, 20, 10, 15, 5]
export const dimensions = {
  actor: 'Автор',
  type: 'Тип',
  role: 'Роль',
  project: 'Проект',
  group: 'Группа',
}
export type Dimension = keyof typeof dimensions
export type Filters = Partial<Record<Dimension | 'from' | 'to', string>>
export type GroupBy = Exclude<Dimension, 'group'>
export type Summary = {
  reasons: string[]
  label: string
  count: number
  opened: number
  unknownResolvers: number
  role?: string
  type?: Actor
  score: number | null
  contributions: (number | null)[]
  metrics: {
    value: number | null
    n: number
    d: number
    failed?: number
    missing?: number
    unconfigured?: number
  }[]
}
export type Result = {
  directory: Directory
  catalog: Record<Dimension, string[]>
  groups: Record<GroupBy, Summary[]>
  total: number
}
export type Source = {
  mr: number
  project: string
  actor: string
  title: string
  source: string
  status: string
}
type Person = { author_id: number; actor_type: Actor; roles: string[] }
type Labels = { groups: { key: number; label: string }[] }
export type Directory = {
  people: Person[]
  authors: Map<number, string>
  projects: Map<number, string>
  parents: Map<number, string>
}
export type Params = { filters: Filters; weights: number[]; limits: number[] }
export const limits = [5, 5, 5]
const keys = {
  type: 'actor_type',
  actor: 'author',
  project: 'project',
  role: 'role',
}
const codes = metrics.map((_, i) => 'E' + (i + 1))
type Metric = {
  min_denominator: number
  value: number | null
  numerator: number
  denominator: number
  coverage: Record<string, number>
  contribution: number | null
  reasons: { code: string; actual: number; required: number }[]
}
type Score = {
  mr_count: number
  metrics: Record<string, Metric>
  score: number | null
}
type ResponseData = {
  totals: Score
  groups: { key: string | number | null; score: Score }[]
}
async function send(path: string, signal: AbortSignal, body?: object) {
  const r = await fetch(base + path, {
    signal,
    ...(body
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }
      : {}),
  })
  if (!r.ok || r.headers.get('content-type')?.includes('text/html'))
    throw Error(
      'Ошибка API (' +
        r.status +
        '). Проверьте запуск FastAPI и параметры запроса.',
    )
  return r
}
async function get<T>(
  path: string,
  signal: AbortSignal,
  body?: object,
): Promise<T> {
  return (await send(path, signal, body)).json()
}
async function directory(signal: AbortSignal): Promise<Directory> {
  const [{ actors }, authors, projects] = await Promise.all([
    get<{ actors: Person[] }>('/actors', signal),
    get<Labels>('/ai-share?coverage=all&group_by=author', signal),
    get<Labels>('/ai-share?coverage=all&group_by=project', signal),
  ])
  return {
    people: actors,
    authors: new Map(
      actors.map((a) => [
        a.author_id,
        (authors.groups.find((g) => g.key === a.author_id)?.label || 'Автор') +
          ' #' +
          a.author_id,
      ]),
    ),
    projects: new Map(
      projects.groups.map((g) => [g.key, g.label + ' #' + g.key]),
    ),
    parents: new Map(projects.groups.map((g) => [g.key, g.label])),
  }
}
function ids(map: Map<number, string>, label: string) {
  return [...map].filter(([, v]) => v === label).map(([id]) => id)
}
export function scope(f: Filters, d: Directory) {
  const projects = [...d.projects.keys()].filter(
    (id) =>
      (!f.project || d.projects.get(id) === f.project) &&
      (!f.group || d.parents.get(id) === f.group),
  )
  return {
    ...(f.actor && { author_ids: ids(d.authors, f.actor) }),
    ...(f.type && { actor_types: [f.type] }),
    ...(f.role && { roles: [f.role === 'Без роли' ? null : f.role] }),
    ...(f.project || f.group ? { project_ids: projects } : {}),
    ...(f.from && { created_from: f.from + 'T00:00:00Z' }),
    ...(f.to && { created_to: f.to + 'T00:00:00Z' }),
  }
}
export function payload(p: Params, d: Directory, key: GroupBy) {
  const [mr, threads, runs] = p.limits
  return {
    ...scope(p.filters, d),
    group_by: keys[key],
    weights: Object.fromEntries(codes.map((k, i) => [k, p.weights[i]])),
    thresholds: Object.fromEntries(
      codes.map((k, i) => [
        k,
        {
          min_denominator: i < 3 ? mr : i === 3 ? threads : i === 4 ? 1 : runs,
        },
      ]),
    ),
  }
}
export function summary(s: Score, label: string, p: Params): Summary {
  const ms = codes.map((k) => s.metrics[k])
  const reasons: string[] = []
  if (p.weights.slice(0, 3).some((w) => w > 0) && s.mr_count < p.limits[0])
    reasons.push('MR: ' + s.mr_count + ' из ' + p.limits[0])
  if (
    (p.weights[3] > 0 || p.weights[4] > 0) &&
    ms[3].denominator < p.limits[1]
  )
    reasons.push('Треды: ' + ms[3].denominator + ' из ' + p.limits[1])
  ms.forEach((m, i) => {
    if (i >= 4 && p.weights[i] > 0 && m.reasons.length)
      reasons.push(
        metrics[i] +
          ': ' +
          (m.reasons.some((r) => r.code === 'min_denominator')
            ? m.denominator + ' из ' + m.min_denominator
            : 'нет данных о покрытии'),
      )
  })
  if (s.score === null && !reasons.length)
    reasons.push('Недостаточно данных для оценки')
  return {
    label,
    count: s.mr_count,
    opened: ms[0].coverage.opened,
    unknownResolvers: ms[4].coverage.unknown,
    score: reasons.length ? null : s.score,
    reasons,
    contributions: ms.map((m) => (reasons.length ? null : m.contribution)),
    metrics: ms.map((m) => ({
      n: m.numerator,
      d: m.denominator,
      value: m.value === null ? null : m.value * 100,
      failed: m.coverage.failed,
      missing: m.coverage.missing,
      unconfigured: m.coverage.not_configured,
    })),
  }
}
export async function loadReport(
  p: Params,
  signal: AbortSignal,
): Promise<Result> {
  const d = await directory(signal)
  const catalog = {
    actor: [...d.authors.values()],
    type: [...new Set(d.people.map((a) => a.actor_type))],
    role: [
      ...new Set(
        d.people.flatMap((a) => (a.roles.length ? a.roles : ['Без роли'])),
      ),
    ],
    group: [...new Set(d.parents.values())],
    project: [...d.projects.values()],
  }
  const groups = {} as Result['groups']
  let total = 0
  await Promise.all(
    (Object.keys(keys) as GroupBy[]).map(async (key) => {
      const result = await get<ResponseData>(
        '/effectiveness/score',
        signal,
        payload(p, d, key),
      )
      if (key === 'type') total = result.totals.mr_count
      groups[key] = result.groups.map((g) => {
        const id = Number(g.key)
        const name =
          key === 'actor'
            ? d.authors.get(id)
            : key === 'project'
              ? d.projects.get(id)
              : undefined
        const row = summary(g.score, name ?? String(g.key ?? 'Без роли'), p)
        const a = key === 'actor' && d.people.find((x) => x.author_id === id)
        if (a) {
          row.type = a.actor_type
          row.role = a.roles.join(', ') || 'Без роли'
        }
        return row
      })
    }),
  )
  return { catalog, groups, total, directory: d }
}
export async function compare(
  p: Params,
  d: Directory,
  label: string,
  signal: AbortSignal,
) {
  const filters = { ...p.filters, actor: '', type: '' }
  const body = payload({ ...p, filters }, d, 'type')
  const others = d.people
    .filter((a) => d.authors.get(a.author_id) !== label)
    .map((a) => a.author_id)
  const result = await get<ResponseData>('/effectiveness/score', signal, {
    ...body,
    author_ids: others,
    actor_types: ['human', 'ai_agent'],
  })
  return result.groups.map((g) =>
    summary(g.score, g.key === 'human' ? 'Люди' : 'Другие AI-агенты', p),
  )
}
export async function downloadReport(
  p: Params,
  d: Directory,
  key: GroupBy,
  format: string,
) {
  const r = await send(
    '/effectiveness/export?format=' + format,
    new AbortController().signal,
    payload(p, d, key),
  )
  return r.blob()
}
type Ref = { project_id: number; iid: number }
type Note = {
  system: boolean
  resolvable: boolean
  resolved: boolean
  resolved_by: number | null
}
type Trace = {
  rows: (Ref & {
    state: string
    release_tag: string | null
    author_id: number
  })[]
  threads: (Ref & {
    discussion_id: string
    individual_note: boolean
    notes: Note[]
  })[]
  pipelines: (Ref & Record<'lint' | 'tests' | 'sast', string>)[]
}
const ref = (m: Ref) => m.project_id + ':' + m.iid
export function sources(trace: Trace, d: Directory, i: number): Source[] {
  const mrs = new Map(trace.rows.map((m) => [ref(m), m]))
  const baseRow = (m: Trace['rows'][number]) => ({
    mr: m.iid,
    actor: d.authors.get(m.author_id) ?? 'Неизвестно',
    project: d.projects.get(m.project_id) ?? String(m.project_id),
    title: '',
  })
  if (i === 3 || i === 4)
    return trace.threads.flatMap((t) => {
      const m = mrs.get(ref(t))
      const notes = t.notes.filter((n) => !n.system && n.resolvable)
      if (!m || t.individual_note || !notes.length) return []
      const resolved = notes.every((n) => n.resolved)
      if (i === 4 && !resolved) return []
      const resolvers = new Set(notes.map((n) => n.resolved_by))
      const id = notes[0].resolved_by
      const status = !resolved
        ? 'Не разрешён'
        : resolvers.size !== 1 || id == null
          ? 'Автор неизвестен'
          : id === m.author_id
            ? 'Сам автор'
            : (d.authors.get(id) ?? 'Автор #' + id)
      return [{ ...baseRow(m), source: t.discussion_id, status }]
    })
  const pipelines = new Map(trace.pipelines.map((x) => [ref(x), x]))
  const check = (['lint', 'tests', 'sast'] as const)[i - 5]
  return trace.rows.map((m) => ({
    ...baseRow(m),
    source: check ?? 'MR',
    status: check
      ? (pipelines.get(ref(m))?.[check] ?? 'missing')
      : i === 1
        ? (m.release_tag ?? 'Без релиза')
        : m.state,
  }))
}
export async function explain(
  f: Filters,
  d: Directory,
  i: number,
  signal: AbortSignal,
) {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(scope(f, d))) {
    for (const v of Array.isArray(value) ? value : [value])
      if (v !== null) query.append(key, String(v))
  }
  const trace = await get<Trace>('/effectiveness/explain?' + query, signal)
  if (f.role === 'Без роли')
    trace.rows = trace.rows.filter((m) => !(m as { role?: string }).role)
  return sources(trace, d, i)
}
