import { useEffect, useRef, useState } from 'react'
import {
  metrics,
  request,
  type Source,
  type Filters,
} from '../api/effectiveness'
const status: Record<string, string> = {
  success: 'Успех',
  failed: 'Ошибка',
  not_configured: 'Не настроено',
  missing: 'Нет запуска',
  merged: 'Влито',
  closed: 'Закрыто',
  opened: 'Открыто',
}
export function Sources({
  filters,
  index,
  label,
  close,
}: {
  filters: Filters
  index: number
  label: string
  close: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [rows, set] = useState<Source[]>()
  const [error, fail] = useState('')
  useEffect(() => {
    ref.current?.showModal()
    const c = new AbortController()
    request<Source[]>(
      '/explain?' + new URLSearchParams({ ...filters, metric: String(index) }),
      c.signal,
    )
      .then(set)
      .catch((e) => {
        if (!c.signal.aborted) fail(e.message)
      })
    return () => c.abort()
  }, [filters, index])
  return (
    <dialog ref={ref} onClose={close} aria-label={metrics[index]}>
      <div className="heading">
        <h2>
          {label} · {metrics[index]}
        </h2>
        <button onClick={() => ref.current?.close()}>Закрыть</button>
      </div>
      {error ? (
        <p role="alert">{error}</p>
      ) : !rows ? (
        <p>Загрузка…</p>
      ) : !rows.length ? (
        <p>Нет записей</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Проект / MR</th>
                <th>Автор</th>
                <th>Источник</th>
                <th>Результат</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td>
                    {r.project} !{r.mr}
                    <small>{r.title}</small>
                  </td>
                  <td>{r.actor}</td>
                  <td>{r.source}</td>
                  <td>{status[r.status] ?? r.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </dialog>
  )
}
