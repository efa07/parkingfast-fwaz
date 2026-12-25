import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api, type ParkingSession } from './api'
import { Icon, type IconName } from './icons'
import { money, Shell, useMe } from './layout'
import { formatStamp } from './time'
import { PageHeader, StatusPill } from './ui'

type DashboardStats = {
  parked?: number
  pending_payment?: number
  entries_today?: number
  revenue_today_cents?: number
  subscribers_inside?: number
  gate_failed_today?: number
  cash_today_cents?: number
  telebirr_today_cents?: number
  currency?: string
}

type DashboardData = {
  greeting: { name: string; today: string }
  stats: DashboardStats
  parkedQueue: ParkingSession[]
  exitQueue: ParkingSession[]
  recentEntries: ParkingSession[]
  kioskGate: string | null
}

const number = new Intl.NumberFormat('en-ET')

function MetricCard({ label, value, detail, icon, tone }: { label: string; value: string; detail: string; icon: IconName; tone: string }) {
  return (
    <article className="card metric-card">
      <div className="metric-top">
        <h2>{label}</h2>
        <span className={`metric-icon ${tone}`}><Icon name={icon} size={19} /></span>
      </div>
      <strong>{value}</strong>
      <p>{detail}</p>
    </article>
  )
}

function QueueCard({ title, description, href, rows, empty, icon, kind }: {
  title: string
  description: string
  href: string
  rows: ParkingSession[]
  empty: string
  icon: IconName
  kind?: 'exit'
}) {
  return (
    <section className="queue-card card">
      <header>
        <div><h2>{title}</h2><p className="muted">{description}</p></div>
        <Link className="panel-link" to={href} aria-label={`View ${title.toLowerCase()}`}>View all <Icon name="arrow" size={15} /></Link>
      </header>
      {rows.length ? (
        <ul className="queue-list">
          {rows.map((session) => {
            const detail = kind === 'exit'
              ? [session.detected_exit_gate_name || session.exit_passage_name, session.amount_formatted]
              : [session.entered_at && formatStamp(session.entered_at), session.entry_passage_name]
            return (
              <li key={session.id ?? session.plate_number}>
                <span className="queue-item-icon"><Icon name="car" size={17} /></span>
                <div className="queue-item-detail">
                  {session.id
                    ? <Link className="plate-text" to={`/admin/parking-sessions/${session.id}`}>{session.plate_number}</Link>
                    : <strong className="plate-text">{session.plate_number}</strong>}
                  {detail.some(Boolean) && <p className="muted">{detail.filter(Boolean).join(' · ')}</p>}
                </div>
                <StatusPill status={session.status} />
              </li>
            )
          })}
        </ul>
      ) : (
        <div className="queue-empty">
          <span className="empty-icon"><Icon name={icon} size={22} /></span>
          <strong>{empty}</strong>
        </div>
      )}
    </section>
  )
}

function PaymentBreakdown({ stats }: { stats: DashboardStats }) {
  const total = stats.revenue_today_cents ?? 0
  const cash = stats.cash_today_cents ?? 0
  const telebirr = stats.telebirr_today_cents ?? 0
  const other = Math.max(0, total - cash - telebirr)
  const methods = [
    { label: 'Cash', amount: cash, tone: 'cash' },
    { label: 'Telebirr', amount: telebirr, tone: 'telebirr' },
    ...(other > 0 ? [{ label: 'Other', amount: other, tone: 'other' }] : []),
  ]
  return (
    <section className="card queue-card payment-card">
      <header>
        <div><h2>Payment breakdown</h2><p className="muted">Today’s revenue by payment method</p></div>
        <Link className="panel-link" to="/admin/reports">Reports <Icon name="arrow" size={15} /></Link>
      </header>
      <div className="payment-body">
        <div className="payment-track" aria-hidden="true">
          {total > 0 && methods.map(({ label, amount, tone }) => (
            <span key={label} className={`payment-color ${tone}`} style={{ width: `${amount / total * 100}%` }} />
          ))}
        </div>
        <dl className="payment-methods">
          {methods.map(({ label, amount, tone }) => (
            <div key={label}>
              <dt><span className={`payment-color ${tone}`} />{label}</dt>
              <dd>{money(amount, stats.currency)}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  )
}

export function DashboardPage() {
  const me = useMe()
  const query = useQuery({
    queryKey: ['dashboard'],
    queryFn: () => api<DashboardData>('/api/admin/dashboard'),
    refetchInterval: 4000,
  })
  const data = query.data
  const stats = data?.stats ?? {}
  const canSeeSessions = me.data?.user?.can['sessions.view']
  const name = (data?.greeting.name ?? me.data?.user?.name)?.trim().split(/\s+/)[0]
  const kioskHref = data?.kioskGate ? `/?gate=${encodeURIComponent(data.kioskGate)}` : '/'
  const metrics = [
    { label: 'Parked now', value: stats.parked, detail: stats.subscribers_inside === undefined ? 'Vehicles on site' : `${number.format(stats.subscribers_inside)} with a parking pass`, icon: 'car', tone: 'mint' },
    { label: 'Pending payment', value: stats.pending_payment, detail: 'Waiting to pay at exit', icon: 'clock', tone: 'amber' },
    { label: 'Entries today', value: stats.entries_today, detail: 'Vehicles admitted today', icon: 'entry', tone: 'blue' },
    { label: 'Revenue today', value: stats.revenue_today_cents === undefined ? undefined : money(stats.revenue_today_cents, stats.currency), detail: 'From paid parking sessions', icon: 'cash', tone: 'violet' },
  ] as const

  return (
    <Shell>
      <div className="dashboard">
        <PageHeader title="Operations dashboard" description="Monitor parking activity, exit queues, and payments." actions={
          data && <span className="date-chip"><Icon name="calendar" size={17} />{data.greeting.today}</span>
        } />
        <section className="dashboard-hero">
          <div className="hero-content">
            <h2>{name ? `Welcome, ${name}` : 'Welcome'}</h2>
            {canSeeSessions && (
              <div className="row hero-actions">
                <Link className="btn hero-primary" to="/admin/parking-desk">Open parking desk <Icon name="arrow" size={16} /></Link>
                <Link className="btn hero-secondary" to={kioskHref}><Icon name="monitor" size={16} /> Payment display</Link>
              </div>
            )}
          </div>
        </section>
        {query.isPending && <p className="card muted dashboard-message" role="status">Loading parking activity…</p>}
        {query.isError && (
          <div className="card dashboard-message" role="status">
            <span>{data ? 'Could not refresh parking activity. Showing the last loaded values.' : 'Parking activity could not be loaded.'}</span>
            <button type="button" className="btn secondary" onClick={() => void query.refetch()}><Icon name="refresh" size={16} /> Retry</button>
          </div>
        )}
        {data && (
          <>
            {metrics.some(({ value }) => value !== undefined) && (
              <section className="dashboard-metrics" aria-label="Parking metrics">
                {metrics.map(({ value, ...metric }) => value !== undefined && <MetricCard key={metric.label} {...metric} value={typeof value === 'number' ? number.format(value) : value} />)}
              </section>
            )}
            <div className="dashboard-panels">
              {canSeeSessions && <QueueCard title="Exit queue" description="Latest vehicles matched at an exit" href="/admin/parking-desk" rows={data.exitQueue} empty="No exit matches" icon="scan" kind="exit" />}
              {stats.revenue_today_cents !== undefined && <PaymentBreakdown stats={stats} />}
              {canSeeSessions && <QueueCard title="Parked vehicles" description="Most recent vehicles still on site" href="/admin/parking-desk?view=parked" rows={data.parkedQueue} empty="No vehicles parked" icon="car" />}
              {canSeeSessions && <QueueCard title="Recent entries" description="Latest arrivals recorded today" href="/admin/recent-entries" rows={data.recentEntries} empty="No entries today" icon="entry" />}
            </div>
            {stats.gate_failed_today !== undefined && (
              <div className="card gate-summary">
                <span className={`metric-icon ${stats.gate_failed_today ? 'amber' : 'mint'}`}><Icon name={stats.gate_failed_today ? 'warning' : 'door'} size={18} /></span>
                <p><strong>Gate failures today</strong><span>{number.format(stats.gate_failed_today)}</span></p>
                <Link className="panel-link" to="/admin/barrier-control">Barrier control <Icon name="arrow" size={15} /></Link>
              </div>
            )}
          </>
        )}
      </div>
    </Shell>
  )
}
