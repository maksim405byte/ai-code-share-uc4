import { useEffect, useState } from 'react'
import { load, type Report } from '../api/client'
export default function ReportPage() {
  const [report, setReport] = useState<Report>()
  useEffect(() => {
    const c = new AbortController()
    load(
      { release: 'all', measure: 'churn', coverage: 'merged' },
      c.signal,
    ).then(setReport)
    return () => c.abort()
  }, [])
  return (
    <main>
      <h1>Доля AI-кода</h1>
      {report ? report.data.totals.mr_count + ' MR' : 'Загрузка…'}
    </main>
  )
}
