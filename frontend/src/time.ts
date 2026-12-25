export function formatStamp(value: string | null | undefined, timeZone = 'Africa/Addis_Ababa') {
  if (!value) return '—'
  const stamp = /Z$|[+-]\d{2}:\d{2}$/.test(value) ? value : `${value}Z`
  return new Date(stamp).toLocaleString('en-GB', { timeZone, hour12: false })
}
