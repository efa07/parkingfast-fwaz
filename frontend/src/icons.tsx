const paths = {
  grid: 'M4 4h7v7H4V4Zm9 0h7v7h-7V4ZM4 13h7v7H4v-7Zm9 0h7v7h-7v-7Z',
  car: 'M5 16v2m14-2v2M4 16h16l-1.2-6.2A2 2 0 0 0 16.8 8H7.2a2 2 0 0 0-2 1.8L4 16Zm3.5-2.5h.01m9 0h.01',
  scan: 'M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M8 12h8',
  entry: 'M15 3h4a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1h-4M10 17l5-5-5-5M15 12H3',
  list: 'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01',
  ticket: 'M3 9a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v1a2 2 0 0 0 0 4v1a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-1a2 2 0 0 0 0-4V9Z',
  card: 'M3 7h18v10H3V7Zm0 3h18',
  camera: 'M4 8h3l2-2h6l2 2h3v11H4V8Zm8 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z',
  cash: 'M3 6h18v12H3zM12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6ZM6 12h.01M18 12h.01',
  door: 'M6 3h9v18H6V3Zm9 9h4M13 12h.01',
  settings: 'M4 7h16M4 12h16M4 17h16M8 5v4m8 1v4m-7 1v4',
  operator: 'M15 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM4 20a6 6 0 0 1 10.5-4M19 16v4M17 18h4',
  users: 'M16 21v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2M9.5 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75',
  shield: 'M12 3 5 6v6c0 5 3.5 7.5 7 9 3.5-1.5 7-4 7-9V6l-7-3Z',
  chart: 'M4 19V5M4 19h16M8 16v-5M12 16V8M16 16v-8',
  key: 'M15 7a4 4 0 1 1-3.5 6H8v3H5v-3H3v-2h8.5A4 4 0 0 1 15 7Z',
  parking: 'M5 4h14a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Zm5 13V8h3a2.5 2.5 0 0 1 0 5h-3',
  monitor: 'M3 5h18v12H3zM8 21h8m-4-4v4',
  calendar: 'M4 6h16v14H4zM8 3v6m8-6v6M4 11h16',
  clock: 'M12 7v5l3 2m6-2a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z',
  arrow: 'M5 12h14m-6-6 6 6-6 6',
  chevron: 'm9 18 6-6-6-6',
  down: 'm6 9 6 6 6-6',
  menu: 'M4 6h16M4 12h16M4 18h16',
  moon: 'M20.9 13.3A9 9 0 0 1 10.7 3.1 9 9 0 1 0 20.9 13.3Z',
  sun: 'M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19m12-7a5 5 0 1 1-10 0 5 5 0 0 1 10 0Z',
  check: 'm5 12 4 4L19 6',
  refresh: 'M20 7v5h-5m4.2-4.5a8 8 0 1 0 .1 8',
  warning: 'M12 9v4m0 3h.01M10.4 4.9 3.1 18a1 1 0 0 0 .9 1.5h16a1 1 0 0 0 .9-1.5L13.6 4.9a1.8 1.8 0 0 0-3.2 0Z',
} as const

export type IconName = keyof typeof paths

export function Icon({ name, size = 20 }: { name: IconName; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={paths[name]} />
    </svg>
  )
}
