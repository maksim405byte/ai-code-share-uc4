import { useEffect, useRef, useState } from 'react'
import {
  explain,
  names,
  tabs,
  type Group,
  type Report,
  type Filter,
  type Detail,
  type Tab,
} from '../api/client'
import { num, pct } from '../format'

function name(g: Group) {
  if (g.key && typeof g.key === 'object') {
    if (g.key.file_path) return g.key.file_path
    return '!' + g.key.iid + ' · ' + (g.label ?? 'Проект ' + g.key.project_id)
  }
  return g.label ?? String(g.key ?? 'Без значения')
}
export function Breakdown({
  data,
  filter,
  open,
}: {
  data: Report['data']
  filter: Filter
  open: (d: Detail) => void
}) {
  const [tab, select] = useState<Tab>('project')
  const [query, search] = useState('')
  const [sort, order] = useState<'lines' | 'ai' | 'name'>('lines')
  const added = filter.measure === 'added'
  const lines = (g: Group) => (added ? g.added_lines : g.churn_lines)
  const rows = (data[tab] ?? []).filter((g) =>
    tab === 'author'
      ? g.actor_type === 'ai_agent'
      : tab !== 'file' || name(g).toLowerCase().includes(query.toLowerCase()),
  )
  rows.sort((a, b) =>
    sort === 'name'
      ? name(a).localeCompare(name(b))
      : sort === 'ai'
        ? (b.ai ?? -1) - (a.ai ?? -1)
        : lines(b) - lines(a),
  )
  return (
    <section className="panel">
      <h2>Детализация</h2>
      <nav>
        {(Object.keys(tabs) as Tab[])
          .filter((t) => data[t])
          .map((t) => (
            <button
              key={t}
              aria-pressed={tab === t}
              onClick={() => {
                select(t)
                order('lines')
              }}
            >
              {tabs[t]}
            </button>
          ))}
      </nav>
      {tab === 'file' && (
        <div className="tools">
          <input
            type="search"
            aria-label="Поиск файла"
            placeholder="Поиск по пути"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
          <select
            aria-label="Сортировка"
            value={sort}
            onChange={(e) => order(e.target.value as typeof sort)}
          >
            <option value="lines">Сначала больше строк</option>
            <option value="ai">Сначала выше доля AI</option>
            <option value="name">По имени</option>
          </select>
        </div>
      )}
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>{tabs[tab]}</th>
              {tab === 'mr' ? (
                <>
                  <th>Автор</th>
                  <th>Тип</th>
                </>
              ) : (
                <th>MR</th>
              )}
              <th>{added ? 'Добавлено' : 'Изменено'} строк</th>
              <th>Доля AI</th>
              <th>Вклад в выборку</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((g) => {
              const click = () => open({ title: name(g), tab, key: g.key })
              return (
                <tr onClick={click} key={JSON.stringify(g.key)}>
                  <td>
                    <button>
                      {name(g)}
                      {g.role && ' · ' + g.role}
                    </button>
                  </td>
                  {tab === 'mr' ? (
                    <>
                      <td>{g.author ?? '—'}</td>
                      <td>{g.actor_type ? names[g.actor_type] : '—'}</td>
                    </>
                  ) : (
                    <td>{g.mr_count}</td>
                  )}
                  <td>{num(lines(g))}</td>
                  <td>{pct(g.ai)}</td>
                  <td>{pct(g.share_of_slice)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {!rows.length && <p>{query ? 'Файлы не найдены' : 'Нет данных · н/д'}</p>}
      {filter.measure === 'mr_count' && (
        <aside>
          Разбивки по файлам и расширениям доступны для строк. Один MR может
          менять несколько файлов.
        </aside>
      )}
    </section>
  )
}

export function Trace({
  filter,
  detail,
  close,
}: {
  filter: Filter
  detail: Detail
  close: () => void
}) {
  const modal = useRef<HTMLDialogElement>(null)
  const [rows, show] = useState<Awaited<ReturnType<typeof explain>>>()
  const [error, fail] = useState('')
  useEffect(() => {
    const c = new AbortController()
    modal.current?.showModal()
    explain(filter, detail, c.signal)
      .then(show)
      .catch((e) => {
        if (!c.signal.aborted) fail(e.message)
      })
    return () => c.abort()
  }, [filter, detail])
  return (
    <dialog ref={modal} onClose={close} aria-label={detail.title}>
      <div className="heading">
        <h2>{detail.title}</h2>
        <button onClick={() => modal.current?.close()}>Закрыть</button>
      </div>
      {error ? (
        <p role="alert">{error}</p>
      ) : !rows ? (
        <p>Загрузка…</p>
      ) : !rows.length ? (
        <p>Нет данных · н/д</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>MR</th>
                <th>Файл</th>
                <th>Добавлено</th>
                <th>Изменено</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={[r.project_id, r.iid, r.file_path].join(':')}>
                  <td>!{r.iid}</td>
                  <td>{r.file_path}</td>
                  <td>{num(r.added_lines)}</td>
                  <td>{num(r.churn_lines)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </dialog>
  )
}
