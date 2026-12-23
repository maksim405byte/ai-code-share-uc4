import { useEffect, useState } from 'react'
import { BarChart, Bar, ResponsiveContainer, YAxis } from 'recharts'
import {
  load,
  demo,
  exportUrl,
  measures,
  names,
  type Actor,
  type Filter,
  type Report,
  type Detail,
} from '../api/client'
import '@fontsource-variable/jetbrains-mono'
import '../style.css'

import { num, pct } from '../format'
import { Breakdown, Trace } from '../components/Breakdown'
const releaseName = (tag: string) => (tag === 'unreleased' ? 'Без релиза' : tag)
const actors = Object.keys(names) as Actor[]
export default function ReportPage() {
  const [dark, setDark] = useState(
    document.documentElement.dataset.theme === 'dark',
  )
  function toggleTheme() {
    const theme = dark ? 'light' : 'dark'
    document.documentElement.dataset.theme = theme
    setDark(!dark)
    try {
      localStorage.setItem('report-theme', theme)
    } catch {
      // При отключённом хранилище выбор действует до перезагрузки.
    }
  }

  const [filter, set] = useState<Filter>({
    release: 'all',
    coverage: 'merged',
    measure: 'churn',
  })
  const [releases, setReleases] = useState<string[]>([])
  const fixedCoverage = demo && filter.release !== 'all'
  function selectRelease(release: string) {
    set({
      ...filter,
      release,
      coverage: demo && release !== 'all' ? 'merged' : filter.coverage,
    })
  }
  const [report, show] = useState<Report>()
  const [error, fail] = useState('')
  const [detail, open] = useState<Detail>()
  const [attempt, retry] = useState(0)
  useEffect(() => {
    const c = new AbortController()
    show(undefined)
    open(undefined)
    fail('')
    load(filter, c.signal)
      .then((r) => {
        if (c.signal.aborted) return
        setReleases(r.trend.map((point) => point.release_tag))
        show(r)
      })
      .catch((e) => {
        if (!c.signal.aborted) fail(e.message)
      })
    return () => c.abort()
  }, [filter, attempt])
  const totals = report?.data.totals
  const added = filter.measure === 'added'
  return (
    <main>
      <header>
        <span>
          <b className="mark">/</b> shop　 /　 Аналитика релизов
        </span>
        <div className="actions">
          {demo && <small>Локальные данные</small>}
          <button className="theme" onClick={toggleTheme}>
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              aria-hidden="true"
            >
              {dark ? (
                <>
                  <circle cx="12" cy="12" r="4" />
                  <path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" />
                </>
              ) : (
                <path d="M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z" />
              )}
            </svg>
            {dark ? 'Светлая тема' : 'Тёмная тема'}
          </button>
          <button onClick={() => window.print()}>Печать</button>
          {['CSV', 'XLSX', 'JSON'].map((x) =>
            demo ? (
              <button
                key={x}
                disabled
                title="Экспорт доступен при подключении API"
              >
                {x}
              </button>
            ) : (
              <a key={x} href={exportUrl(filter, x.toLowerCase())} download>
                {x}
              </a>
            ),
          )}
        </div>
      </header>
      <h1>Доля AI-кода</h1>
      <section className="filters">
        <label>
          Релиз
          <select
            value={filter.release}
            disabled={!releases.length}
            onChange={(e) => selectRelease(e.target.value)}
          >
            <option value="all">Все релизы</option>
            {releases.map((t) => (
              <option key={t} value={t}>
                {releaseName(t)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Охват
          <select
            disabled={fixedCoverage}
            aria-describedby={fixedCoverage ? 'coverage-note' : undefined}
            value={filter.coverage}
            onChange={(e) =>
              set({ ...filter, coverage: e.target.value as Filter['coverage'] })
            }
          >
            <option value="merged">Только merged</option>
            <option value="all">Все MR</option>
          </select>
        </label>
        <label>
          Мера
          <select
            value={filter.measure}
            onChange={(e) =>
              set({ ...filter, measure: e.target.value as Filter['measure'] })
            }
          >
            {Object.entries(measures).map(([v, n]) => (
              <option key={v} value={v}>
                {n}
              </option>
            ))}
          </select>
        </label>
      </section>
      {fixedCoverage && (
        <aside id="coverage-note">
          В выбранном срезе учитываются только влитые MR. Чтобы включить «Все
          MR», выберите «Все релизы».
        </aside>
      )}
      {error ? (
        <p role="alert">
          {error} <button onClick={() => retry(attempt + 1)}>Повторить</button>
        </p>
      ) : !report || !totals ? (
        <p role="status">Загрузка отчёта…</p>
      ) : (
        <>
          <section className="panel">
            <div className="heading">
              <h2>Состав изменений</h2>
              <span>
                {num(added ? totals.added_lines : totals.churn_lines)} строк ·{' '}
                {totals.mr_count} MR
              </span>
            </div>
            <div className="cards">
              {actors.map((a) => {
                const c = totals.categories[a]
                return (
                  <button
                    key={a}
                    className={a}
                    onClick={() => open({ actor: a, title: names[a] })}
                  >
                    <strong>
                      <i />
                      {names[a]}
                    </strong>
                    <b>{pct(c.share)}</b>
                    <span>
                      {num(added ? c.added_lines : c.churn_lines)} строк ·{' '}
                      {c.mr_count} MR
                    </span>
                  </button>
                )
              })}
            </div>
            <div className="stack">
              {actors.map((a) => {
                const s = totals.categories[a].share
                return s ? (
                  <button
                    key={a}
                    className={a}
                    style={{ width: s + '%' }}
                    aria-label={names[a] + ' ' + pct(s)}
                    title={names[a] + ' ' + pct(s)}
                    onClick={() => open({ actor: a, title: names[a] })}
                  />
                ) : null
              })}
            </div>
            <aside>
              Все изменения отнесены к автору MR. Смешанное авторство не видно.
              Доля изменённых строк учитывает добавления и удаления, а не весь
              код репозитория.
            </aside>
          </section>
          <section className="panel">
            <div className="heading">
              <h2>Динамика по релизам</h2>
              <span>AI-агенты · изменённые строки · merged</span>
            </div>
            <div className="scroll">
              <div className="trend">
                {report.trend.map((p) => (
                  <button
                    key={p.release_tag}
                    aria-pressed={filter.release === p.release_tag}
                    onClick={() => selectRelease(p.release_tag)}
                  >
                    <b>{pct(p.shares.ai_agent)}</b>
                    <ResponsiveContainer width="100%" height={87}>
                      <BarChart data={[p.shares]} accessibilityLayer={false}>
                        <YAxis hide domain={[0, 100]} />
                        <Bar
                          dataKey="ai_agent"
                          fill="var(--ai)"
                          radius={[2, 2, 0, 0]}
                          maxBarSize={49}
                          isAnimationActive={false}
                        />
                      </BarChart>
                    </ResponsiveContainer>
                    <strong>{releaseName(p.release_tag)}</strong>
                    <span className={(p.ai_delta_pp ?? 0) < 0 ? 'down' : 'up'}>
                      {p.ai_delta_pp === null
                        ? '—'
                        : (p.ai_delta_pp > 0 ? '+' : '') +
                          pct(p.ai_delta_pp).replace(' %', ' п. п.')}
                    </span>
                    <small>
                      {p.mr_count} MR · {num(p.churn_lines)} стр.
                    </small>
                  </button>
                ))}
              </div>
            </div>
          </section>
          <Breakdown data={report.data} filter={filter} open={open} />
          {detail && (
            <Trace
              filter={filter}
              detail={detail}
              close={() => open(undefined)}
            />
          )}
          <footer>
            Метрика {report.meta.metric_version}　·　Контракт{' '}
            {report.meta.contract_version}　·　Данные SHA-256{' '}
            <code>{report.meta.dataset_sha256}</code>
          </footer>
        </>
      )}
    </main>
  )
}
