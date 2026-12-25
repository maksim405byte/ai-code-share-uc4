import { useEffect, useState } from 'react'
import { Header } from '../components/Header'

import { names, type Actor } from '../api/client'
import {
  metrics,
  dimensions,
  defaults,
  loadReport,
  compare,
  downloadReport,
  limits,
  type Dimension,
  type Filters,
  type GroupBy,
  type Result,
  type Summary,
} from '../api/effectiveness'
import { pct } from '../format'
import { Sources } from '../components/Sources'
import './effectiveness.css'

const title = (key: string) =>
  Object.hasOwn(names, key) ? names[key as Actor] : key
const score = (x: number | null) =>
  x === null ? 'н/д' : x.toLocaleString('ru', { maximumFractionDigits: 2 })
const initial = { filters: {} as Filters, weights: defaults, limits }
const groups = {
  type: 'Типы',
  actor: 'Авторы',
  role: 'Роли',
  project: 'Проекты',
}
export default function Effectiveness() {
  const [params, apply] = useState(initial)
  const [draft, edit] = useState<Filters>({})
  const [weights, setWeights] = useState(defaults)
  const [minimum, changeLimits] = useState(limits)
  const [profiles, save] = useState<Record<string, number[]>>({})
  const [role, setRole] = useState('')
  const [data, setData] = useState<Result>()
  const [catalog, setCatalog] = useState<Result['catalog']>()
  const [error, fail] = useState('')
  const [group, change] = useState<GroupBy>('type')
  const [metric, pick] = useState(0)
  const [sort, order] = useState({ key: 8, desc: true })
  const [focus, select] = useState('')
  const [trace, inspect] = useState<{
    filters: Filters
    label: string
    index: number
  }>()
  const [exportError, warn] = useState('')
  useEffect(() => {
    const c = new AbortController()
    fail('')
    setData(undefined)
    warn('')
    loadReport(params, c.signal)
      .then((r) => {
        if (!c.signal.aborted) {
          setData(r)
          setCatalog(r.catalog)
        }
      })
      .catch((e) => {
        if (!c.signal.aborted) fail(e.message)
      })
    return () => c.abort()
  }, [params])
  const actors = data?.groups.actor ?? []
  const current = actors.find((a) => a.label === focus)
  const profile = current ?? (actors.length === 1 ? actors[0] : undefined)
  const [comparison, setComparison] = useState<Summary[]>([])
  const [comparisonError, comparisonFail] = useState('')
  useEffect(() => {
    setComparison([])
    comparisonFail('')
    if (!profile || !data) return
    const c = new AbortController()
    compare(params, data.directory, profile.label, c.signal)
      .then((result) => {
        if (!c.signal.aborted) setComparison(result)
      })
      .catch((e) => {
        if (!c.signal.aborted) comparisonFail(e.message)
      })
    return () => c.abort()
  }, [params, data, profile])
  const invalid =
    minimum.some((n) => !Number.isSafeInteger(n) || n < 1) ||
    weights.some((w) => !Number.isFinite(w) || w < 0) ||
    !weights.some(Boolean)
  const dates = draft.from && draft.to && draft.from >= draft.to
  function detail(row: Summary, key: GroupBy, index: number) {
    inspect({
      filters: { ...params.filters, [key]: row.label },
      label: title(row.label),
      index,
    })
  }
  function sortedValue(a: Summary) {
    return sort.key === 8
      ? a.count
      : sort.key === 9
        ? a.score
        : a.metrics[sort.key].value
  }
  const sorted = [...actors].sort((a, b) => {
    const x = sortedValue(a),
      y = sortedValue(b)
    return x === y
      ? 0
      : x === null
        ? 1
        : y === null
          ? -1
          : (x - y) * (sort.desc ? -1 : 1)
  })
  async function download(format: string) {
    if (!data) return
    warn('')
    try {
      const blob = await downloadReport(params, data.directory, group, format)
      const link = document.createElement('a')
      link.href = URL.createObjectURL(blob)
      link.download = 'effectiveness.' + format
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 1000)
    } catch (e) {
      warn(String(e))
    }
  }
  return (
    <main className="eff">
      <Header active="effectiveness">
        {['json', 'csv', 'xlsx'].map((format) => (
          <button
            key={format}
            disabled={!data?.total}
            onClick={() => download(format)}
          >
            Скачать {format.toUpperCase()}
          </button>
        ))}
      </Header>
      <div className="heading">
        <h1>Эффективность</h1>
        <span>
          {data && data.total + ' MR · '}
          UC-3 · FastAPI
        </span>
      </div>
      {params.weights[3] === 0 && params.weights[4] > 0 && params.limits[1] > 1 && (
        <p role="status">
          При отключённой E4 сервер не проверяет общий минимум тредов для E5.
          В выгрузке может появиться балл, который скрыт в отчёте из-за нехватки
          тредов.
        </p>
      )}
      {exportError && <p role="alert">{exportError}</p>}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          select('')
          apply({ filters: draft, weights, limits: minimum })
        }}
      >
        <div className="criteria">
          {(Object.keys(dimensions) as Dimension[]).map((k) => (
            <label key={k}>
              {dimensions[k]}
              <select
                value={draft[k] ?? ''}
                onChange={(e) => edit({ ...draft, [k]: e.target.value })}
              >
                <option value="">Все</option>
                {catalog?.[k].map((v) => (
                  <option key={v} value={v}>
                    {title(v)}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <label>
            С даты · UTC
            <input
              type="date"
              value={draft.from ?? ''}
              onChange={(e) => edit({ ...draft, from: e.target.value })}
            />
          </label>
          <label>
            До даты · исключая
            <input
              type="date"
              value={draft.to ?? ''}
              onChange={(e) => edit({ ...draft, to: e.target.value })}
            />
          </label>
          <div className="buttons">
            <button className="primary" disabled={!!dates || invalid}>
              Применить
            </button>
            <button
              type="button"
              onClick={() => {
                edit({})
                changeLimits(limits)
                setWeights(defaults)
                setRole('')
                select('')
                apply({ ...initial })
              }}
            >
              Сбросить
            </button>
          </div>
        </div>
        <details>
          <summary>Веса оценки и пороги · E1–E8</summary>
          <div className="weights">
            {['Минимум MR', 'Минимум тредов', 'Запусков каждой проверки'].map(
              (name, i) => (
                <label key={name}>
                  {name}
                  <input
                    type="number"
                    min="1"
                    required
                    value={Number.isNaN(minimum[i]) ? '' : minimum[i]}
                    onChange={(e) =>
                      changeLimits(
                        minimum.map((n, j) =>
                          i === j ? e.target.valueAsNumber : n,
                        ),
                      )
                    }
                  />
                </label>
              ),
            )}
          </div>
          <p>
            Один набор весов для всех авторов. Для E3 и E4 меньше — лучше.
            Нулевой вес исключает метрику из оценки. Минимум MR действует для
            E1–E3, минимум тредов — для E4–E5, пока в группе есть хотя бы один
            положительный вес. Для E5 нужен хотя бы один разрешённый тред.
            Порог запусков применяется к каждой включённой проверке отдельно.
            Профили хранятся до ухода со страницы.
          </p>
          <div className="weights">
            {metrics.map((m, i) => (
              <label key={m}>
                E{i + 1} · {m}
                <input
                  type="number"
                  step="any"
                  min="0"
                  required
                  value={Number.isNaN(weights[i]) ? '' : weights[i]}
                  onChange={(e) =>
                    setWeights(
                      weights.map((w, j) =>
                        j === i ? e.target.valueAsNumber : w,
                      ),
                    )
                  }
                />
              </label>
            ))}
          </div>
          <div className="buttons">
            <select
              aria-label="Профиль весов"
              value={role}
              onChange={(e) => {
                setRole(e.target.value)
                setWeights(profiles[e.target.value] ?? defaults)
              }}
            >
              <option value="">Базовые веса</option>
              {catalog?.role.map((r) => (
                <option key={r} value={r}>
                  {r}
                  {profiles[r] ? ' ✓' : ''}
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!role || invalid}
              onClick={() => save({ ...profiles, [role]: weights })}
            >
              Сохранить для роли
            </button>
            <button
              type="button"
              onClick={() => {
                setRole('')
                setWeights(defaults)
              }}
            >
              Вернуть базовые
            </button>
            <button disabled={invalid || !!dates}>Пересчитать</button>
          </div>
        </details>
        {invalid && (
          <p role="alert">
            Пороги должны быть целыми и положительными. Укажите неотрицательные
            веса. Хотя бы один вес должен быть больше нуля.
          </p>
        )}
        {dates && <p role="alert">Конец периода должен быть позже начала.</p>}
        {JSON.stringify({ filters: draft, weights, limits: minimum }) !==
          JSON.stringify(params) && (
          <small>
            Изменения не применены. Отчёт и экспорт сохраняют предыдущие
            параметры.
          </small>
        )}
      </form>
      {error ? (
        <p role="alert">
          {error}{' '}
          <button onClick={() => apply({ ...params })}>Повторить</button>
        </p>
      ) : !data ? (
        <p role="status">Загрузка отчёта…</p>
      ) : !data.total ? (
        <p role="status">Нет MR по заданным условиям. Измените фильтры.</p>
      ) : (
        <>
          <section className="cards">
            {data.groups.type.map((row) => (
              <button
                key={row.label}
                className={row.label}
                disabled={!row.count}
                onClick={() => detail(row, 'type', 0)}
              >
                <strong>
                  <i />
                  {title(row.label)} · {row.count} MR
                </strong>
                <b>{pct(row.metrics[0].value)}</b>
                <span>
                  Влито {row.metrics[0].n} из {row.count} · В релизе{' '}
                  {row.metrics[1].n}
                </span>
              </button>
            ))}
          </section>
          <section className="panel">
            <div className="heading">
              <h2>Сравнение</h2>
              <select
                aria-label="Метрика сравнения"
                value={metric}
                onChange={(e) => pick(+e.target.value)}
              >
                {metrics.map((m, i) => (
                  <option key={m} value={i}>
                    E{i + 1} · {m}
                  </option>
                ))}
              </select>
            </div>
            <nav>
              {Object.entries(groups).map(([k, v]) => (
                <button
                  key={k}
                  aria-pressed={group === k}
                  onClick={() => change(k as GroupBy)}
                >
                  {v}
                </button>
              ))}
            </nav>
            {data.groups[group].map((row) => {
              const m = row.metrics[metric]
              return (
                <button
                  key={row.label}
                  className={
                    'bar ' +
                    (group === 'type' ? row.label : (row.type ?? 'ai_agent'))
                  }
                  onClick={() => detail(row, group, metric)}
                >
                  <strong>{title(row.label)}</strong>
                  <span className="rail">
                    <span style={{ width: (m.value ?? 0) + '%' }} />
                  </span>
                  <span>
                    {m.n} из {m.d}
                  </span>
                  <b>{pct(m.value)}</b>
                </button>
              )
            })}
            <aside>
              {[2, 3].includes(metric)
                ? 'Меньше — лучше. '
                : 'Больше — лучше. '}
              {metric >= 5 ? 'Учитываются только выполненные проверки. ' : ''}
              Нажмите на строку, чтобы увидеть исходные записи.
            </aside>
          </section>
          <section className="panel">
            <h2>Авторы</h2>
            <aside>
              Выберите имя для сравнения с группами. Нажмите на процент для
              детализации.
            </aside>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Автор / роль</th>
                    {[8, 0, 1, 2, 3, 4, 5, 6, 7, 9].map((i) => (
                      <th key={i}>
                        <button
                          title={metrics[i]}
                          onClick={() =>
                            order({
                              key: i,
                              desc: sort.key === i ? !sort.desc : true,
                            })
                          }
                        >
                          {i === 8 ? 'MR' : i === 9 ? 'Балл' : 'E' + (i + 1)}
                          {sort.key === i ? (sort.desc ? ' ↓' : ' ↑') : ''}
                        </button>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {sorted.map((a) => (
                    <tr key={a.label}>
                      <td>
                        <button
                          onClick={() => {
                            select(a.label)
                            requestAnimationFrame(() =>
                              document
                                .getElementById('profile')
                                ?.scrollIntoView(),
                            )
                          }}
                        >
                          {a.label}
                        </button>
                        <small>
                          {a.role} · {title(a.type!)}
                        </small>
                      </td>
                      <td>{a.count}</td>
                      {a.metrics.map((m, i) => (
                        <td key={i}>
                          <button
                            aria-label={a.label + ' · ' + metrics[i]}
                            onClick={() => detail(a, 'actor', i)}
                          >
                            {pct(m.value)}
                          </button>
                        </td>
                      ))}
                      <td>
                        {a.score === null ? (
                          <button
                            title={a.reasons.join('; ')}
                            onClick={() => select(a.label)}
                          >
                            н/д
                          </button>
                        ) : (
                          score(a.score)
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <aside>
              {metrics.map((m, i) => 'E' + (i + 1) + ' ' + m).join(' · ')}
            </aside>
            {actors.some((a) => a.score === null) && (
              <p>
                Недостаточно данных для оценки по всем выбранным метрикам. Балл
                не присвоен.
              </p>
            )}
          </section>
          {profile && (
            <section id="profile" className="panel">
              <div className="heading">
                <h2>
                  {profile.label} · {profile.role}
                </h2>
                <strong>
                  {profile.score === null
                    ? 'Балл не присвоен'
                    : 'Балл ' + score(profile.score) + ' / 100'}
                </strong>
              </div>
              <p>
                {profile.reasons.length > 0 && (
                  <strong>
                    Недостаточно данных · {profile.reasons.join(' · ')}
                    <br />
                  </strong>
                )}
                {title(profile.type!)} · {profile.count} MR · Влито{' '}
                {profile.metrics[0].n} · Открыто {profile.opened} · Закрыто{' '}
                {profile.metrics[2].n} · В релизе {profile.metrics[1].n}
              </p>
              <aside>
                Выбранный автор исключён из групп сравнения. Сохранены роль,
                проект, группа и период. Фильтры автора и типа к ним не
                применяются.
                {comparisonError ||
                  (!comparison.length && ' Нет данных для сравнения.')}
              </aside>
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Метрика</th>
                      <th>Автор</th>
                      {comparison.map((t) => (
                        <th key={t.label}>
                          {title(t.label)} · {t.count} MR
                        </th>
                      ))}
                      <th>Вес</th>
                      <th>Вклад</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>Балл</td>
                      <td>{score(profile.score)}</td>
                      {comparison.map((t) => (
                        <td key={t.label}>
                          {score(t.score)}
                          <small>{t.reasons.join(' · ')}</small>
                        </td>
                      ))}
                      <td colSpan={2} />
                    </tr>
                    {profile.metrics.map((m, i) => (
                      <tr key={i}>
                        <td>
                          <button onClick={() => detail(profile, 'actor', i)}>
                            {metrics[i]}
                          </button>
                        </td>
                        <td>
                          {pct(m.value)} · {m.n}/{m.d}
                        </td>
                        {comparison.map((t) => (
                          <td key={t.label}>{pct(t.metrics[i].value)}</td>
                        ))}
                        <td>{params.weights[i]}</td>
                        <td>{score(profile.contributions[i])}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <aside>
                Неизвестный автор разрешения у {profile.unknownResolvers} из{' '}
                {profile.metrics[4].d} разрешённых тредов.
              </aside>
              {profile.metrics.slice(5).map((m, i) => (
                <p key={i}>
                  {metrics[i + 5]} · Успех {m.n} из {m.d} выполненных · Ошибка{' '}
                  {m.failed} · Не настроено {m.unconfigured} · Без запуска{' '}
                  {m.missing}
                </p>
              ))}
            </section>
          )}
          <footer>
            Отбор по дате создания MR в UTC. Статусы на момент выгрузки.
            Сложность задач не учитывается. Базовые веса и пороги
            предварительные, по методике У5.
          </footer>
        </>
      )}
      {trace && data && (
        <Sources
          directory={data.directory}
          {...trace}
          close={() => inspect(undefined)}
        />
      )}
    </main>
  )
}
