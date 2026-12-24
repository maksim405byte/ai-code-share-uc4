import { type Actor } from './client'
export const effectivenessDemo = import.meta.env.VITE_USE_EFFECTIVENESS_API !== 'true'
const base = effectivenessDemo
  ? '/demo-fr4'
  : (import.meta.env.VITE_API_BASE || '/api/v1') + '/effectiveness'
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
export const defaults = [20, 15, 10, 15, 15, 8, 12, 5]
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
  comparison: Summary[]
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
export async function request<T>(
  path: string,
  signal: AbortSignal,
  body?: object,
): Promise<T> {
  const response = await fetch(base + path, {
    signal,
    ...(body
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }
      : {}),
  })
  if (!response.ok || !response.headers.get('content-type')?.includes('json'))
    throw Error('Не удалось получить данные. Проверьте подключение к API.')
  return response.json()
}
