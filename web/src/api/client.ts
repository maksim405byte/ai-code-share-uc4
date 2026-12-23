export const names = {
  ai_agent: 'AI-агенты',
  human: 'Люди',
  unknown: 'Неизвестно',
}
export const measures = {
  churn: 'Изменённые строки',
  added: 'Добавленные строки',
  mr_count: 'Число MR',
}
export const tabs = {
  project: 'Проекты',
  author: 'Агенты',
  role: 'Роли',
  extension: 'Расширения',
  file: 'Файлы',
  mr: 'MR',
}
export type Actor = keyof typeof names
export type Tab = keyof typeof tabs
export type Filter = {
  release: string
  coverage: 'all' | 'merged'
  measure: keyof typeof measures
}
type Counts = { churn_lines: number; added_lines: number; mr_count: number }
type Share = number | null
type Totals = Counts & { categories: Record<Actor, Counts & { share: Share }> }
type Key =
  | number
  | string
  | null
  | { project_id: number; iid?: number; file_path?: string }
export type Group = Counts & {
  key: Key
  label?: string
  author?: string
  role?: string
  actor_type?: Actor
  ai: Share
  share_of_slice: Share
}
type Point = {
  release_tag: string
  shares: Record<Actor, Share>
  ai_delta_pp: Share
  mr_count: number
  churn_lines: number
}
type Meta = {
  metric_version: string
  contract_version: string
  dataset_sha256: string
}
type Slice = { totals: Totals } & Partial<Record<Tab, Group[]>>
export type Report = { data: Slice; trend: Point[]; meta: Meta }
export type Detail = { title: string; actor?: Actor; tab?: Tab; key?: Key }
type Row = {
  project_id: number
  iid: number
  file_path: string
  churn_lines: number
  added_lines: number
  actor_type: Actor
  author_id: number
  role: string
  extension: string
  state: string
  release_tag: string | null
}
export const demo = import.meta.env?.VITE_USE_API !== 'true'
const base = import.meta.env?.VITE_API_BASE || '/api/v1'
async function get<T>(url: string, signal: AbortSignal): Promise<T> {
  const res = await fetch(url, { signal })
  if (!res.ok) throw Error('Запрос отклонён (' + res.status + ')')
  if (!res.headers.get('content-type')?.includes('json'))
    throw Error('Сервер не вернул JSON')
  return res.json()
}
export function exportUrl(f: Filter, format: string) {
  return base + '/export/ai-share?' + new URLSearchParams({ ...f, format })
}
export async function load(f: Filter, signal: AbortSignal): Promise<Report> {
  if (demo) {
    const scope = f.release === 'all' ? f.coverage : 'merged'
    const [data, trend, meta] = await Promise.all([
      get<Slice>(
        '/demo/' + [f.release, scope, f.measure].join('-') + '.json',
        signal,
      ),
      get<Point[]>('/demo/trend.json', signal),
      get<Meta>('/demo/meta.json', signal),
    ])
    return { data, trend, meta }
  }
  const groups = (Object.keys(tabs) as Tab[]).filter(
    (t) => f.measure !== 'mr_count' || (t !== 'file' && t !== 'extension'),
  )
  const [reports, trend, meta] = await Promise.all([
    Promise.all(
      groups.map((group_by) =>
        get<{
          totals: Totals
          groups: (Group & { categories: Totals['categories'] })[]
        }>(
          base + '/ai-share?' + new URLSearchParams({ ...f, group_by }),
          signal,
        ),
      ),
    ),
    get<{ points: Point[] }>(base + '/ai-share/trend', signal),
    get<Meta>(base + '/meta', signal),
  ])
  const data: Slice = { totals: reports[0].totals }
  reports.forEach(
    (r, i) =>
      (data[groups[i]] = r.groups.map((g) => ({
        ...g,
        ai: g.categories.ai_agent.share,
      }))),
  )
  return { data, trend: trend.points, meta }
}
export async function explain(
  f: Filter,
  d: Detail,
  signal: AbortSignal,
): Promise<Row[]> {
  if (!demo) {
    const params = new URLSearchParams(f)
    if (d.actor) params.set('actor_type', d.actor)
    if (d.tab) {
      params.set('group_by', d.tab)
      params.set('group_key', JSON.stringify(d.key))
    }
    const result = await get<{ rows: (Row & { files?: Row[] })[] }>(
      base + '/ai-share/explain?' + params,
      signal,
    )
    return result.rows.flatMap((r) =>
      r.files ? r.files.map((file) => ({ ...r, ...file })) : r,
    )
  }
  const rows = await get<Row[]>('/demo/rows.json', signal)
  return rows.filter((r) => {
    if (f.coverage === 'merged' && r.state !== 'merged') return false
    if (
      f.release !== 'all' &&
      (r.state !== 'merged' || (r.release_tag ?? 'unreleased') !== f.release)
    )
      return false
    if (d.actor && r.actor_type !== d.actor) return false
    const k = d.key
    switch (d.tab) {
      case 'project':
        return r.project_id === k
      case 'author':
        return r.author_id === k
      case 'role':
        return r.role === k
      case 'extension':
        return r.extension === k
      case 'mr':
      case 'file':
        return (
          typeof k === 'object' &&
          k !== null &&
          k.project_id === r.project_id &&
          (d.tab === 'mr' ? k.iid === r.iid : k.file_path === r.file_path)
        )
      default:
        return true
    }
  })
}
