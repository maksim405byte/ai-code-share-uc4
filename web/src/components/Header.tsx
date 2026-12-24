import { useState, type ReactNode } from 'react'
export function Header({
  children,
  active,
}: {
  children: ReactNode
  active: 'share' | 'effectiveness'
}) {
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

  return (
    <header>
      <nav className="sections" aria-label="Разделы">
        <b className="mark">/</b>
        <a href="#share" aria-current={active === 'share' ? 'page' : undefined}>
          Доля AI-кода
        </a>
        <a
          href="#effectiveness"
          aria-current={active === 'effectiveness' ? 'page' : undefined}
        >
          Эффективность
        </a>
      </nav>
      <div className="actions">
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
        {children}
      </div>
    </header>
  )
}
