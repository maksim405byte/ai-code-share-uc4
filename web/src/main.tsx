import { useState, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import ReportPage from './pages/ReportPage'
import Effectiveness from './pages/Effectiveness'
function App() {
  const [page, set] = useState(location.hash)
  useEffect(() => {
    const change = () => set(location.hash)
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])
  const effectiveness = page === '#effectiveness'
  useEffect(() => {
    document.title =
      (effectiveness ? 'Эффективность' : 'Доля AI-кода') + ' · shop'
  }, [effectiveness])
  return effectiveness ? <Effectiveness /> : <ReportPage />
}
createRoot(document.getElementById('root')!).render(<App />)
