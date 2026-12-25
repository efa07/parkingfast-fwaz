import { useEffect, useState, type ReactNode } from 'react'
import { Link, Navigate, Route, Routes, useNavigate } from 'react-router-dom'
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type ParkingSession, type User } from './api'
import { Guard, Pager, Shell, useMe } from './layout'
import { KioskPage, PayPage, SuccessPage } from './booth'
import { DashboardPage } from './dashboard'
import { ParkingDeskPage, SessionsPage, SessionShowPage } from './parking'
import { formatStamp } from './time'
import { Icon } from './icons'
import {
  AuthShell,
  DataTable,
  PageHeader,
  SaveForm,
  StatusPill,
} from './ui'
import {
  AccessPage,
  AnprPage,
  AuditPage,
  BarrierPage,
  ForgotPasswordPage,
  OperatorsPage,
  PaymentsPage,
  PlansPage,
  RatesPage,
  ReportsPage,
  ResetPasswordPage,
  RolesPage,
  SettingsPage,
  SubscriptionsPage,
  UsersPage,
} from './pages'

function staffHome(user: User) {
  if (user.can['sessions.view'] && (user.primary_role === 'operator' || !user.can['dashboard.view'])) return '/admin/parking-desk'
  return '/admin'
}

function LoginPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  return (
    <AuthShell title="Staff sign in" description="Sign in to manage Meskel Square parking.">
      <SaveForm label="Sign in" busyLabel="Signing in…" submit={async (form) => {
        const result = await api<{ user: User }>('/api/auth/login', {
          method: 'POST',
          body: JSON.stringify({ email: form.get('email'), password: form.get('password'), remember: form.has('remember') }),
        })
        queryClient.setQueryData(['me'], result)
        navigate(result.user.must_change_password ? '/password/change' : staffHome(result.user))
      }}>
        <label>Email address<input name="email" type="email" autoComplete="username" placeholder="name@example.com" required autoFocus /></label>
        <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
        <div className="auth-form-options">
          <label className="row"><input name="remember" type="checkbox" /> Remember me</label>
          <Link className="panel-link" to="/forgot-password">Forgot password?</Link>
        </div>
      </SaveForm>
    </AuthShell>
  )
}

function PasswordFields() {
  return <>
    <label>Current password<input name="current_password" type="password" autoComplete="current-password" required /></label>
    <label>New password<input name="password" type="password" autoComplete="new-password" minLength={8} required /></label>
    <label>Confirm new password<input name="password_confirmation" type="password" autoComplete="new-password" minLength={8} required /></label>
  </>
}

function passwordPayload(form: FormData) {
  if (form.get('password') !== form.get('password_confirmation')) throw new Error('The new passwords do not match.')
  return JSON.stringify({
    current_password: form.get('current_password'),
    password: form.get('password'),
    password_confirmation: form.get('password_confirmation'),
  })
}

function ChangePasswordPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  return (
    <AuthShell title="Change password" description="Choose a new password with at least eight characters.">
      <SaveForm label="Update password" submit={async (form) => {
        await api('/api/auth/password/change', { method: 'POST', body: passwordPayload(form) })
        const me = await api<{ user: User }>('/api/auth/me')
        queryClient.setQueryData(['me'], me)
        navigate(staffHome(me.user))
      }}><PasswordFields /></SaveForm>
    </AuthShell>
  )
}

type VehicleList = {
  items: ParkingSession[]
  page: number
  per_page: number
  total: number
  filters?: { date: string; today: string }
}

function RecentPage() {
  const [search, setSearch] = useState('')
  const [date, setDate] = useState('')
  const [page, setPage] = useState(1)
  const params = new URLSearchParams({ search, page: String(page) })
  if (date) params.set('date', date)
  const query = useQuery({
    queryKey: ['recent', search, date, page],
    queryFn: () => api<VehicleList>(`/api/admin/recent-entries?${params}`),
    placeholderData: keepPreviousData,
    refetchInterval: 4000,
  })
  const data = query.data
  const filters = search.trim() || date

  return (
    <Shell>
      <PageHeader title="Recent entries" description="Find arrivals by plate number or entry date." />
      <div className="card workflow-filter-row operation-filters" aria-label="Filter arrivals">
        <label className="operation-search">Plate number<input type="search" placeholder="Search by plate" value={search} onChange={(event) => { setSearch(event.target.value); setPage(1) }} /></label>
        <label>Entry date<input type="date" value={date || data?.filters?.today || ''} onChange={(event) => { setDate(event.target.value); setPage(1) }} /></label>
        {filters && <button type="button" className="btn secondary" onClick={() => { setSearch(''); setDate(''); setPage(1) }}>Clear filters</button>}
      </div>
      {query.isPending && <p className="card muted" role="status">Loading entries…</p>}
      {query.isError && <div className="card workflow-notice" role="alert"><p className="error">{query.error.message}</p><button type="button" className="btn secondary" onClick={() => void query.refetch()}>Retry</button></div>}
      {data && <div className="operation-results" aria-busy={query.isFetching}>
        <DataTable empty={!data.items.length} emptyMessage={search ? 'No vehicles match that plate.' : 'No entries for this date.'}
          colSpan={4} head={<tr><th>Vehicle</th><th>Entry</th><th>Status</th><th className="table-actions vehicle-visit-link">Visit</th></tr>}
          footer={<Pager page={data.page} perPage={data.per_page} total={data.total} onPage={setPage} />}>
          {data.items.map((row) => {
            const href = row.id ? `/admin/parking-sessions/${row.id}` : null
            return <tr key={row.id ?? row.plate_number}>
              <td>{href ? <Link className="plate-text" to={href}>{row.plate_number}</Link> : <strong className="plate-text">{row.plate_number}</strong>}{row.is_subscriber && <span className="pass-pill">Pass</span>}{row.id && <small className="workflow-meta">Visit #{row.id}</small>}</td>
              <td><time dateTime={row.entered_at ?? undefined}>{formatStamp(row.entered_at)}</time>{row.entry_passage_name && <small className="workflow-meta">{row.entry_passage_name}</small>}</td>
              <td><StatusPill status={row.status} /></td>
              <td className="table-actions vehicle-visit-link">{href && <Link className="panel-link" to={href} aria-label={`View visit for ${row.plate_number}`}>View <Icon name="chevron" size={14} /></Link>}</td>
            </tr>
          })}
        </DataTable>
      </div>}
    </Shell>
  )
}

function AccountSettings({ security = false, children }: { security?: boolean; children: ReactNode }) {
  return (
    <Shell>
      <PageHeader title="Account settings" />
      <nav className="tabs account-tabs" aria-label="Account settings">
        <Link to="/settings/profile" className={`btn tab${security ? '' : ' active'}`} aria-current={security ? undefined : 'page'}>Profile</Link>
        <Link to="/settings/security" className={`btn tab${security ? ' active' : ''}`} aria-current={security ? 'page' : undefined}>Security</Link>
      </nav>
      <section className="card account-panel">{children}</section>
    </Shell>
  )
}

function ProfilePage() {
  const me = useMe()
  const queryClient = useQueryClient()
  const user = me.data?.user
  return (
    <AccountSettings>
      <h2>Profile details</h2>
      {user && <SaveForm key={user.id} label="Save profile" submit={async (form) => {
        const result = await api<{ user: User }>('/api/auth/profile', { method: 'PATCH', body: JSON.stringify({ name: String(form.get('name')).trim(), email: String(form.get('email')).trim() }) })
        queryClient.setQueryData(['me'], result)
        return 'Profile saved.'
      }}>
        <label>Full name<input name="name" autoComplete="name" defaultValue={user.name} required /></label>
        <label>Email address<input name="email" type="email" autoComplete="email" defaultValue={user.email} required /></label>
      </SaveForm>}
    </AccountSettings>
  )
}

function SecurityPage() {
  return (
    <AccountSettings security>
      <h2>Change password</h2>
      <p className="muted workflow-copy">Use at least eight characters for your new password.</p>
      <SaveForm resetOnSuccess label="Update password" submit={async (form) => {
        await api('/api/auth/password', { method: 'PUT', body: passwordPayload(form) })
        return 'Password updated.'
      }}><PasswordFields /></SaveForm>
    </AccountSettings>
  )
}

export default function App() {
  useEffect(() => { document.title = 'Meskel Square Parking' }, [])
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route path="/reset-password/:token" element={<ResetPasswordPage />} />
      <Route path="/password/change" element={<Guard><ChangePasswordPage /></Guard>} />
      <Route path="/pay/:token" element={<PayPage />} />
      <Route path="/pay/:token/success" element={<SuccessPage />} />
      <Route path="/" element={<Guard permission="sessions.view"><KioskPage /></Guard>} />
      <Route path="/settings/profile" element={<Guard><ProfilePage /></Guard>} />
      <Route path="/settings/security" element={<Guard><SecurityPage /></Guard>} />
      <Route path="/admin" element={<Guard permission="dashboard.view"><DashboardPage /></Guard>} />
      <Route path="/admin/parked-vehicles" element={<Navigate replace to="/admin/parking-desk?view=parked" />} />
      <Route path="/admin/recent-entries" element={<Guard permission="sessions.view"><RecentPage /></Guard>} />
      <Route path="/admin/parking-sessions" element={<Guard permission="sessions.view"><SessionsPage /></Guard>} />
      <Route path="/admin/parking-sessions/:id" element={<Guard permission="sessions.view"><SessionShowPage /></Guard>} />
      <Route path="/admin/exit-desk" element={<Navigate replace to="/admin/parking-desk" />} />
      <Route path="/admin/parking-desk" element={<Guard permission="sessions.view"><ParkingDeskPage /></Guard>} />
      <Route path="/admin/subscriptions" element={<Guard permission="subscriptions.view"><SubscriptionsPage /></Guard>} />
      <Route path="/admin/subscription-plans" element={<Guard permission="subscriptions.manage"><PlansPage /></Guard>} />
      <Route path="/admin/payments" element={<Guard permission="payments.manage"><PaymentsPage /></Guard>} />
      <Route path="/admin/anpr-captures" element={<Guard permission="anpr.view"><AnprPage /></Guard>} />
      <Route path="/admin/rates" element={<Guard permission="rates.manage"><RatesPage /></Guard>} />
      <Route path="/admin/barrier-control" element={<Guard permission="gate.view"><BarrierPage /></Guard>} />
      <Route path="/admin/settings" element={<Guard permission="settings.manage"><SettingsPage /></Guard>} />
      <Route path="/admin/operators" element={<Guard permission="users.manage"><OperatorsPage /></Guard>} />
      <Route path="/admin/users" element={<Guard permission="users.manage"><UsersPage /></Guard>} />
      <Route path="/admin/users/:id/access" element={<Guard permission="users.manage"><AccessPage /></Guard>} />
      <Route path="/admin/roles" element={<Guard permission="roles.manage"><RolesPage /></Guard>} />
      <Route path="/admin/reports" element={<Guard permission="reports.view"><ReportsPage /></Guard>} />
      <Route path="/admin/audit" element={<Guard permission="audit.view"><AuditPage /></Guard>} />
    </Routes>
  )
}
