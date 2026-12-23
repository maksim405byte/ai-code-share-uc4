export const num = (v: number) =>
  v.toLocaleString('ru-RU', { useGrouping: 'always' })
export const pct = (v: number | null) =>
  v === null
    ? 'н/д'
    : v.toLocaleString('ru-RU', {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
      }) + ' %'
