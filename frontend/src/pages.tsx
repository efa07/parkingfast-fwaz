import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type User } from './api'
import { money, Pager, Shell, useMe } from './layout'
import { formatStamp } from './time'
import { Icon, type IconName } from './icons'
import { AuthShell, ConfirmDialog, DataTable, PageHeader, SaveForm, StatusPill } from './ui'

type Method = { id: number; name: string; driver: string; is_active: boolean; is_default: boolean; locked: boolean; can_rename?: boolean }
type PlanChoice = { id: number; name: string; duration_days: number; price_cents: number }
type Plan = PlanChoice & { is_active: boolean }
type Subscription = { id: number; plate_number: string; plan: string | null; status: string; holder_name: string | null; holder_phone?: string | null; starts_at: string; ends_at: string; price_cents: number; price_formatted?: string | null; issued_by?: string | null }
type Passage = { id: string; name: string; type: string; host: string; auto_open?: boolean; camera_id?: number | null }
type RoleRow = { id: number; name: string; is_system: boolean; users: number; permissions: string[] }
type Module = { key: string; label: string; permissions: { name: string; label: string }[] }

type PageMeta = { page: number; per_page: number; total: number }
type Camera = { id: number; host: string; passage_id: string | null; passage_name: string | null }
type Editor<T> = { item: T | null }

function write(path: string, body?: object, method = 'POST') {
  return api(`/api/admin/${path}`, { method, body: body ? JSON.stringify(body) : undefined })
}

function QueryNotice({ query }: { query: { isPending: boolean; error: unknown; refetch: () => unknown } }) {
  if (query.isPending) return <p className="card muted" role="status">Loading…</p>
  if (!query.error) return null
  return <div className="card workflow-notice" role="alert"><p className="error">{query.error instanceof Error ? query.error.message : 'Could not load this page.'}</p><button type="button" className="btn secondary" onClick={() => void query.refetch()}>Retry</button></div>
}

function PagePager({ data, onPage }: { data: PageMeta; onPage: (page: number) => void }) {
  return <Pager page={data.page} perPage={data.per_page} total={data.total} onPage={onPage} />
}

function SaveDialog({ title, label = 'Save changes', close, save, wide, children }: { title: string; label?: string; close: () => void; save: (form: FormData) => Promise<unknown>; wide?: boolean; children: ReactNode }) {
  return <ConfirmDialog open wide={wide} title={title} confirmLabel={label} onCancel={close} onConfirm={async (form) => { await save(form); close() }}>{children}</ConfirmDialog>
}

function SearchField({ value, onChange, label }: { value: string; onChange: (value: string) => void; label: string }) {
  return <div className="toolbar admin-search"><input type="search" aria-label={label} placeholder={label} value={value} onChange={(event) => onChange(event.target.value)} />{value && <button type="button" className="btn secondary" onClick={() => onChange('')}>Clear</button>}</div>
}

function Metric({ label, value, icon }: { label: string; value: ReactNode; icon: IconName }) {
  return <div className="card metric-card"><div className="metric-top"><h2>{label}</h2><span className="metric-icon mint"><Icon name={icon} size={18} /></span></div><strong>{value}</strong></div>
}

function ToggleLabel({ active }: { active: boolean }) {
  return <StatusPill status={active ? 'active' : 'inactive'} />
}

function displayName(value: string) {
  return value.replaceAll('_', ' ')
}

type Rate = { hourly_rate_cents: number; minimum_cents: number; currency: string }
type RateHistory = { id: number; hourly_rate_cents: number; minimum_cents: number; created_at: string }

export function RatesPage() {
  const queryClient = useQueryClient()
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState(false)
  const query = useQuery({
    queryKey: ['rates', page],
    queryFn: () => api<{ rate: Rate; history: PageMeta & { items: RateHistory[] }; previews: Record<string, number> }>(`/api/admin/rates?page=${page}`),
  })
  const data = query.data
  return (
    <Shell>
      <PageHeader title="Parking rates" description="Manage hourly pricing and the minimum parking fee." actions={data && <button className="btn" type="button" onClick={() => setOpen(true)}>Edit rates</button>} />
      <QueryNotice query={query} />
      {data && <>
        <div className="admin-metrics">
          <Metric label="Hourly rate" icon="clock" value={money(data.rate.hourly_rate_cents, data.rate.currency)} />
          <Metric label="Minimum fee" icon="cash" value={money(data.rate.minimum_cents, data.rate.currency)} />
        </div>
        <div className="admin-split">
          <section className="card admin-preview"><h2>Fee examples</h2><dl>{Object.entries(data.previews).map(([minutes, cents]) => <div key={minutes}><dt>{minutes} minutes</dt><dd>{money(cents, data.rate.currency)}</dd></div>)}</dl></section>
          <section className="admin-section"><h2>Rate history</h2>
            <DataTable empty={!data.history.items.length} emptyMessage="No rate changes recorded." colSpan={3} head={<tr><th>Changed</th><th>Hourly rate</th><th>Minimum</th></tr>} footer={<PagePager data={data.history} onPage={setPage} />}>
              {data.history.items.map((row) => <tr key={row.id}><td>{formatStamp(row.created_at)}</td><td>{money(row.hourly_rate_cents, data.rate.currency)}</td><td>{money(row.minimum_cents, data.rate.currency)}</td></tr>)}
            </DataTable>
          </section>
        </div>
        {open && <SaveDialog title="Edit parking rates" label="Save rates" close={() => setOpen(false)} save={async (form) => {
          await write('rates', { hourly_rate_cents: Math.round(Number(form.get('hourly')) * 100), minimum_cents: Math.round(Number(form.get('minimum')) * 100) })
          setPage(1)
          await queryClient.invalidateQueries({ queryKey: ['rates'] })
        }}>
          <p className="muted workflow-copy">Updated rates apply when unpaid fees refresh. Paid fees retain their recorded amounts.</p>
          <label>Hourly rate ({data.rate.currency})<input name="hourly" type="number" step="0.01" min="0" defaultValue={(data.rate.hourly_rate_cents / 100).toFixed(2)} required /></label>
          <label>Minimum fee ({data.rate.currency})<input name="minimum" type="number" step="0.01" min="0" defaultValue={(data.rate.minimum_cents / 100).toFixed(2)} required /></label>
        </SaveDialog>}
      </>}
    </Shell>
  )
}

export function PaymentsPage() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['payments'], queryFn: () => api<{ methods: Method[] }>('/api/admin/payments') })
  const [editor, setEditor] = useState<Editor<Method> | null>(null)
  const selected = editor?.item
  const methods = query.data?.methods ?? []
  return (
    <Shell>
      <PageHeader title="Payment methods" description="Choose which methods staff can use to collect payment." actions={query.data && <button className="btn" type="button" onClick={() => setEditor({ item: null })}>Add cash method</button>} />
      <QueryNotice query={query} />
      {query.data && <DataTable empty={!methods.length} emptyMessage="No payment methods configured." colSpan={4} head={<tr><th>Method</th><th>Type</th><th>Status</th><th className="table-actions">Actions</th></tr>}>
        {methods.map((method) => <tr key={method.id}><td><strong>{method.name}</strong>{method.is_default && <small className="workflow-meta">Default method</small>}</td><td className="admin-capitalize">{displayName(method.driver)}</td><td><ToggleLabel active={method.is_active} /></td><td className="table-actions">{method.locked ? <span className="muted">System managed</span> : <button className="btn secondary" type="button" onClick={() => setEditor({ item: method })}>Edit method</button>}</td></tr>)}
      </DataTable>}
      {editor && <SaveDialog title={selected ? 'Edit payment method' : 'Add cash method'} label={selected ? 'Save method' : 'Add method'} close={() => setEditor(null)} save={async (form) => {
        const makeDefault = form.has('make_default')
        await write(selected ? `payments/${selected.id}` : 'payments', { name: selected?.can_rename === false ? selected.name : String(form.get('name')).trim(), ...(selected && { is_active: makeDefault || form.has('is_active'), is_default: makeDefault }) })
        await queryClient.invalidateQueries({ queryKey: ['payments'] })
      }}>
        {selected?.can_rename === false ? <p className="workflow-copy">{selected.name}</p> : <label>Method name<input name="name" defaultValue={selected?.name} required /></label>}
        {selected && <>
          <label className="row"><input type="checkbox" name="is_active" defaultChecked={selected.is_active} /> Available at checkout</label>
          {!selected.is_default && <label className="row"><input type="checkbox" name="make_default" /> Enable and make this the default</label>}
          {selected.is_default && <p className="muted workflow-copy">This is the current default method.</p>}
        </>}
      </SaveDialog>}
    </Shell>
  )
}

const parkingDate = new Intl.DateTimeFormat('en-GB', { timeZone: 'Africa/Addis_Ababa', dateStyle: 'medium' })

function dateLabel(value: string) {
  return parkingDate.format(new Date(value.length === 10 ? `${value}T12:00:00Z` : value))
}

function todayInput() {
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Africa/Addis_Ababa', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date())
  const part = (type: string) => parts.find((item) => item.type === type)?.value
  return `${part('year')}-${part('month')}-${part('day')}`
}

function addDays(value: string, days: number) {
  const date = new Date(`${value}T00:00:00Z`)
  date.setUTCDate(date.getUTCDate() + days)
  return date.toISOString().slice(0, 10)
}

function IssuePass({ plans, close, onIssued }: { plans: PlanChoice[]; close: () => void; onIssued: () => Promise<unknown> }) {
  const [planId, setPlanId] = useState(plans[0]?.id)
  const [start, setStart] = useState(todayInput)
  const [endOverride, setEndOverride] = useState<string | null>(null)
  const plan = plans.find((item) => item.id === planId)
  const end = endOverride ?? (start && plan ? addDays(start, plan.duration_days) : '')
  return <SaveDialog title="Issue parking pass" label="Issue pass" wide close={close} save={async (form) => {
    await write('subscriptions', { plate_number: String(form.get('plate')).trim(), subscription_plan_id: planId, holder_name: form.get('holder') || null, holder_phone: form.get('phone') || null, starts_at: start, ends_at: end })
    await onIssued()
  }}>
    <div className="admin-form-columns">
      <label>Plate number<input name="plate" required /></label>
      <label>Plan<select name="plan" required value={planId} onChange={(event) => { setPlanId(Number(event.target.value)); setEndOverride(null) }}>{plans.map((item) => <option key={item.id} value={item.id}>{item.name} · {money(item.price_cents)}</option>)}</select></label>
      <label>Starts on<input type="date" required value={start} onChange={(event) => { setStart(event.target.value); setEndOverride(null) }} /></label>
      <label>Ends on<input type="date" required min={start} value={end} onChange={(event) => setEndOverride(event.target.value)} /></label>
      <label>Holder name (optional)<input name="holder" /></label>
      <label>Holder phone (optional)<input name="phone" type="tel" /></label>
    </div>
  </SaveDialog>
}

export function SubscriptionsPage() {
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [issue, setIssue] = useState(false)
  const [action, setAction] = useState<{ item: Subscription; type: 'renew' | 'cancel' } | null>(null)
  const query = useQuery({ queryKey: ['subscriptions', search, page], queryFn: () => api<PageMeta & { subscriptions: Subscription[]; plans: PlanChoice[]; canManage: boolean }>(`/api/admin/subscriptions?${new URLSearchParams({ search, page: String(page) })}`) })
  const data = query.data
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['subscriptions'] })
  return (
    <Shell>
      <PageHeader title="Subscriptions" description="Issue and manage parking passes by plate number." actions={data?.canManage && <div className="row"><Link className="btn secondary" to="/admin/subscription-plans">Manage plans</Link><button className="btn" type="button" disabled={!data.plans.length} onClick={() => setIssue(true)}>Issue pass</button></div>} />
      {data?.canManage && !data.plans.length && <p className="card muted" role="status">Enable a subscription plan to issue a pass.</p>}
      <SearchField label="Search by plate" value={search} onChange={(value) => { setSearch(value); setPage(1) }} />
      <QueryNotice query={query} />
      {data && <DataTable empty={!data.subscriptions.length} emptyMessage={search ? 'No passes match that plate.' : 'No parking passes issued.'} colSpan={5}
        head={<tr><th>Pass</th><th>Holder</th><th>Valid dates</th><th>Status</th><th className="table-actions">Actions</th></tr>}
        footer={<PagePager data={data} onPage={setPage} />}>
        {data.subscriptions.map((item) => <tr key={item.id}>
          <td><strong className="plate-text">{item.plate_number}</strong><small className="workflow-meta">{item.plan || 'Parking pass'} · {item.price_formatted || money(item.price_cents)}</small></td>
          <td>{item.holder_name || '—'}{item.holder_phone && <small className="workflow-meta">{item.holder_phone}</small>}</td>
          <td><strong>{dateLabel(item.ends_at)}</strong><small className="workflow-meta">From {dateLabel(item.starts_at)}{item.issued_by && ` · Issued by ${item.issued_by}`}</small></td>
          <td><StatusPill status={item.status} /></td>
          <td className="table-actions">{data.canManage && item.status !== 'cancelled' && <div className="admin-row-actions"><button type="button" className="btn secondary" onClick={() => setAction({ item, type: 'renew' })}>Renew</button><button type="button" className="btn danger" onClick={() => setAction({ item, type: 'cancel' })}>Cancel pass</button></div>}</td>
        </tr>)}
      </DataTable>}
      {issue && data?.canManage && <IssuePass plans={data.plans} close={() => setIssue(false)} onIssued={async () => { setSearch(''); setPage(1); await refresh() }} />}
      {action && <ConfirmDialog open title={action.type === 'renew' ? 'Renew pass' : 'Cancel pass'} message={`${action.type === 'renew' ? 'Renew' : 'Cancel'} the pass for ${action.item.plate_number}?`} confirmLabel={action.type === 'renew' ? 'Renew pass' : 'Cancel pass'} danger={action.type === 'cancel'} onCancel={() => setAction(null)} onConfirm={async () => { await write(`subscriptions/${action.item.id}/${action.type}`); await refresh(); setAction(null) }} />}
    </Shell>
  )
}

export function PlansPage() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['plans'], queryFn: () => api<{ plans: Plan[] }>('/api/admin/subscription-plans') })
  const [editor, setEditor] = useState<Editor<Plan> | null>(null)
  const selected = editor?.item
  return (
    <Shell>
      <Link className="panel-link workflow-back" to="/admin/subscriptions">‹ All subscriptions</Link>
      <PageHeader title="Subscription plans" description="Set the price and duration of parking passes." actions={query.data && <button className="btn" type="button" onClick={() => setEditor({ item: null })}>Add plan</button>} />
      <QueryNotice query={query} />
      {query.data && <DataTable empty={!query.data.plans.length} emptyMessage="No subscription plans." colSpan={5} head={<tr><th>Plan</th><th>Duration</th><th>Price</th><th>Status</th><th className="table-actions">Actions</th></tr>}>
        {query.data.plans.map((plan) => <tr key={plan.id}><td><strong>{plan.name}</strong></td><td>{plan.duration_days} days</td><td>{money(plan.price_cents)}</td><td><ToggleLabel active={plan.is_active} /></td><td className="table-actions"><button type="button" className="btn secondary" onClick={() => setEditor({ item: plan })}>Edit plan</button></td></tr>)}
      </DataTable>}
      {editor && <SaveDialog title={selected ? 'Edit subscription plan' : 'Add subscription plan'} label={selected ? 'Save plan' : 'Add plan'} close={() => setEditor(null)} save={async (form) => {
        await write(selected ? `subscription-plans/${selected.id}` : 'subscription-plans', { name: String(form.get('name')).trim(), duration_days: Number(form.get('duration')), price_cents: Math.round(Number(form.get('price')) * 100), is_active: form.has('is_active') })
        await Promise.all([queryClient.invalidateQueries({ queryKey: ['plans'] }), queryClient.invalidateQueries({ queryKey: ['subscriptions'] })])
      }}>
        <label>Plan name<input name="name" defaultValue={selected?.name} required /></label>
        <div className="admin-form-columns"><label>Duration (days)<input type="number" name="duration" min="1" defaultValue={selected?.duration_days} required /></label><label>Price (ETB)<input type="number" name="price" min="0" step="0.01" defaultValue={selected ? (selected.price_cents / 100).toFixed(2) : undefined} required /></label></div>
        <label className="row"><input name="is_active" type="checkbox" defaultChecked={selected?.is_active ?? true} /> Available when issuing passes</label>
      </SaveDialog>}
    </Shell>
  )
}

type Capture = { id: number; plate_number: string; lane: string | null; direction: string; captured_at: string; has_snapshot: boolean }
type Preview = { title: string; url: string; description?: string }

function ImagePreview({ preview, close }: { preview: Preview; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const heading = useId()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
  }, [])
  function dismiss() {
    dialog.current?.close()
    close()
  }
  return (
    <dialog className="card confirm-dialog dialog-wide operation-preview" ref={dialog} aria-labelledby={heading} onCancel={(event) => { event.preventDefault(); dismiss() }}>
      <div className="grid">
        <header className="admin-section-head"><h2 id={heading}>{preview.title}</h2><button type="button" className="btn secondary" onClick={dismiss}>Close preview</button></header>
        {preview.description && <p className="muted workflow-copy">{preview.description}</p>}
        {failed ? <p className="error" role="alert">This image could not be loaded.</p> : <img src={preview.url} alt={preview.title} onError={() => setFailed(true)} />}
        <a className="panel-link" href={preview.url} target="_blank" rel="noreferrer">Open image in a new tab <Icon name="arrow" size={15} /></a>
      </div>
    </dialog>
  )
}

export function AnprPage() {
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [lane, setLane] = useState('')
  const [page, setPage] = useState(1)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [remove, setRemove] = useState<Capture | null>(null)
  const query = useQuery({
    queryKey: ['anpr', search, lane, page],
    queryFn: () => api<PageMeta & { items: Capture[]; lanes: string[]; canManage: boolean }>(`/api/admin/anpr-captures?${new URLSearchParams({ search, lane, page: String(page) })}`),
    placeholderData: keepPreviousData,
  })
  const data = query.data

  return (
    <Shell>
      <PageHeader title="ANPR captures" description="Review licence plate reads from entry and exit cameras." />
      <div className="card workflow-filter-row operation-filters" aria-label="Filter plate captures">
        <label className="operation-search">Plate number<input type="search" placeholder="Search by plate" value={search} onChange={(event) => { setSearch(event.target.value); setPage(1) }} /></label>
        <label>Camera lane<select value={lane} onChange={(event) => { setLane(event.target.value); setPage(1) }}><option value="">All lanes</option>{data?.lanes.map((name) => <option value={name} key={name}>{name}</option>)}</select></label>
        {(search || lane) && <button type="button" className="btn secondary" onClick={() => { setSearch(''); setLane(''); setPage(1) }}>Clear filters</button>}
      </div>
      <QueryNotice query={query} />
      {data && <div className="operation-results" aria-busy={query.isFetching}><DataTable empty={!data.items.length} emptyMessage={search || lane ? 'No captures match these filters.' : 'No plate captures recorded.'}
        colSpan={3} head={<tr><th>Plate and time</th><th>Lane</th><th className="table-actions">Actions</th></tr>}
        footer={<PagePager data={data} onPage={setPage} />}>
        {data.items.map((item) => <tr key={item.id}>
          <td><strong className="plate-text">{item.plate_number}</strong><time className="workflow-meta" dateTime={item.captured_at}>{formatStamp(item.captured_at)}</time></td>
          <td><strong>{item.lane || 'Unknown lane'}</strong><span className="workflow-meta admin-capitalize">{displayName(item.direction || 'unknown direction')}</span></td>
          <td className="table-actions">
            <div className="admin-row-actions">
              {item.has_snapshot
                ? <button type="button" className="btn secondary" aria-label={`View capture for ${item.plate_number}`} onClick={() => setPreview({ title: `Capture for ${item.plate_number}`, description: [item.lane, formatStamp(item.captured_at)].filter(Boolean).join(' · '), url: `/api/admin/anpr-captures/${item.id}/snapshot` })}><Icon name="camera" size={15} /> View image</button>
                : <span className="muted">No image</span>}
              {data.canManage && <button type="button" className="btn danger" aria-label={`Delete capture for ${item.plate_number}`} disabled={query.isPlaceholderData} onClick={() => setRemove(item)}>Delete</button>}
            </div>
          </td>
        </tr>)}
      </DataTable></div>}
      {preview && <ImagePreview preview={preview} close={() => setPreview(null)} />}
      {remove && <ConfirmDialog open title="Delete capture" message={`Delete the plate read for ${remove.plate_number} captured at ${formatStamp(remove.captured_at)}?`} danger confirmLabel="Delete capture" onCancel={() => setRemove(null)} onConfirm={async () => {
        await write(`anpr-captures/${remove.id}`, undefined, 'DELETE')
        if (data?.items.length === 1 && page > 1) setPage(page - 1)
        await queryClient.invalidateQueries({ queryKey: ['anpr'] })
        setRemove(null)
      }} />}
    </Shell>
  )
}

type GateCommand = { id: number; passage_id: string | null; passage_name: string | null; status: string; lane: string | null; remarks: string | null }
type BarrierData = { passages: Passage[]; commands: GateCommand[]; canManage: boolean }
type BarrierResult = { ok: boolean; mode: string; queued?: boolean; error?: string | null }

export function BarrierPage() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['barrier'], queryFn: () => api<BarrierData>('/api/admin/barrier-control'), refetchInterval: 4000 })
  const [preview, setPreview] = useState<Preview | null>(null)
  const [opening, setOpening] = useState<Passage | null>(null)
  const [requeue, setRequeue] = useState<GateCommand | null>(null)
  const [notice, setNotice] = useState('')
  const data = query.data
  const sync = () => queryClient.invalidateQueries({ queryKey: ['barrier'] })

  return (
    <Shell>
      <PageHeader title="Barrier control" description="Open an assigned barrier or review recent command results." />
      <QueryNotice query={query} />
      {notice && <p className="card operation-notice" role="status"><Icon name="check" size={18} />{notice}</p>}
      {data && <>
        {data.passages.length === 0 && <p className="card muted">No barriers are assigned to this account.</p>}
        <div className="admin-side-by-side">
          {(['entry', 'exit'] as const).map((type) => {
            const lanes = data.passages.filter((passage) => passage.type === type)
            if (!lanes.length) return null
            return <section key={type} className="card admin-gates barrier-lanes"><h3>{type === 'entry' ? 'Entry barriers' : 'Exit barriers'}</h3>
              {lanes.map((passage) => <div key={passage.id} className="barrier-lane">
                <div><strong>{passage.name}</strong><span className="workflow-meta">{passage.auto_open ? 'Auto-open enabled' : 'Auto-open disabled'}</span></div>
                <div className="admin-row-actions">
                  {passage.camera_id != null && <button type="button" className="btn secondary" aria-label={`View camera for ${passage.name}`} onClick={() => setPreview({ title: `Camera still · ${passage.name}`, url: `/api/admin/barrier-control/cameras/${passage.id}/snapshot` })}><Icon name="camera" size={15} /> Camera</button>}
                  <button type="button" className="btn" aria-label={`Open ${passage.name}`} onClick={() => { setNotice(''); setOpening(passage) }}>Open barrier</button>
                </div>
              </div>)}
            </section>
          })}
        </div>
        <section className="admin-section">
          <h2>Recent commands</h2>
          <DataTable empty={!data.commands.length} emptyMessage="No barrier commands recorded." colSpan={data.canManage ? 3 : 2} head={<tr><th>Command</th><th>Status</th>{data.canManage && <th className="table-actions">Actions</th>}</tr>}>
            {data.commands.map((command) => <tr key={command.id}>
              <td><strong>{command.passage_name || command.lane || 'Unknown barrier'}</strong><span className="workflow-meta">#{command.id}{command.remarks ? ` · ${command.remarks}` : ''}</span></td>
              <td><StatusPill status={command.status} /></td>
              {data.canManage && <td className="table-actions">{(command.status === 'done' || command.status === 'failed') && <button type="button" className="btn secondary" aria-label={`Requeue command ${command.id}`} onClick={() => { setNotice(''); setRequeue(command) }}>Requeue</button>}</td>}
            </tr>)}
          </DataTable>
        </section>
      </>}
      {preview && <ImagePreview preview={preview} close={() => setPreview(null)} />}
      {opening && <ConfirmDialog open title="Open barrier" message={`Send an open command to ${opening.name}? Check that the lane is clear before continuing.`} confirmLabel="Open barrier" onCancel={() => setOpening(null)} onConfirm={async () => {
        const result = await api<BarrierResult>('/api/admin/barrier-control/passage', { method: 'POST', body: JSON.stringify({ passage_id: opening.id, action: 'open' }) })
        await sync()
        if (!result.ok) throw new Error(result.error || 'The barrier controller rejected the command.')
        setNotice(result.queued ? `Open command queued for ${opening.name}.` : result.mode === 'mock' ? `Simulated open command recorded for ${opening.name}.` : `Open command accepted by ${opening.name}.`)
        setOpening(null)
      }} />}
      {requeue && <ConfirmDialog open title="Requeue command" message={`Queue another open command for ${requeue.passage_name || requeue.lane || `command #${requeue.id}`}? Check that the lane is clear before continuing.`} confirmLabel="Requeue command" onCancel={() => setRequeue(null)} onConfirm={async () => {
        await write(`barrier-control/${requeue.id}/requeue`)
        await sync()
        setNotice(`Command #${requeue.id} requeued.`)
        setRequeue(null)
      }} />}
    </Shell>
  )
}

type Settings = { gateMode: string; anprEnabled: boolean; passages: Passage[]; cameras: Camera[] }

export function SettingsPage() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['settings'], queryFn: () => api<Settings>('/api/admin/settings') })
  const [editor, setEditor] = useState<Editor<Camera> | null>(null)
  const [remove, setRemove] = useState<Camera | null>(null)
  const [gate, setGate] = useState<Passage | null>(null)
  const data = query.data
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['settings'] })

  return (
    <Shell>
      <PageHeader title="Operations settings" description="Manage lane cameras and automatic barrier opening." />
      <QueryNotice query={query} />
      {data && <>
        <div className="admin-metrics">
          <Metric label="Gate mode" icon="door" value={<span className="admin-capitalize">{data.gateMode}</span>} />
          <Metric label="ANPR listener" icon="scan" value={data.anprEnabled ? 'Enabled' : 'Disabled'} />
          <Metric label="Configured cameras" icon="camera" value={data.cameras.length} />
        </div>
        <section className="admin-section">
          <div className="admin-section-head"><h2>Lane cameras</h2><button type="button" className="btn" onClick={() => setEditor({ item: null })}>Add camera</button></div>
          <DataTable empty={!data.cameras.length} emptyMessage="No lane cameras configured." colSpan={3} head={<tr><th>Camera</th><th>Assigned gate</th><th className="table-actions">Actions</th></tr>}>
            {data.cameras.map((camera) => <tr key={camera.id}>
              <td><strong>{camera.host}</strong><a className="panel-link admin-preview-link" href={`/api/admin/settings/cameras/${camera.id}/snapshot`} target="_blank" rel="noreferrer"><Icon name="camera" size={14} /> View camera still</a></td>
              <td>{camera.passage_name || data.passages.find((item) => item.id === camera.passage_id)?.name || 'Unassigned'}</td>
              <td className="table-actions"><div className="admin-row-actions"><button type="button" className="btn secondary" onClick={() => setEditor({ item: camera })}>Edit camera</button><button type="button" className="btn danger" onClick={() => setRemove(camera)}>Remove</button></div></td>
            </tr>)}
          </DataTable>
        </section>
        <section className="admin-section">
          <h2>Automatic barrier opening</h2>
          <div className="admin-side-by-side">
            {(['entry', 'exit'] as const).map((type) => <section className="card admin-gates" key={type}><h3>{type === 'entry' ? 'Entry lanes' : 'Exit lanes'}</h3>
              {data.passages.filter((passage) => passage.type === type).map((passage) => <div className="admin-gate-row" key={passage.id}><strong>{passage.name}</strong><ToggleLabel active={!!passage.auto_open} /><button type="button" className="btn secondary" aria-label={`${passage.auto_open ? 'Disable' : 'Enable'} auto-open for ${passage.name}`} onClick={() => setGate(passage)}>{passage.auto_open ? 'Disable' : 'Enable'}</button></div>)}
            </section>)}
          </div>
        </section>
        {editor && <SaveDialog title={editor.item ? 'Edit camera' : 'Add camera'} label={editor.item ? 'Save camera' : 'Add camera'} close={() => setEditor(null)} save={async (form) => {
          const camera = editor.item
          await write(camera ? `settings/cameras/${camera.id}` : 'settings/cameras', { host: String(form.get('host')).trim(), passage_id: form.get('passage') || null }, camera ? 'PUT' : 'POST')
          await refresh()
        }}>
          <label>Camera IPv4 address<input name="host" defaultValue={editor.item?.host} placeholder="192.168.1.20" required /></label>
          <label>Assigned gate<select name="passage" defaultValue={editor.item?.passage_id ?? ''}><option value="">Unassigned</option>{data.passages.map((passage) => <option value={passage.id} key={passage.id}>{passage.name}</option>)}</select></label>
        </SaveDialog>}
      </>}
      {gate && <ConfirmDialog open title={gate.auto_open ? 'Disable auto-open' : 'Enable auto-open'} message={`${gate.auto_open ? 'Disable' : 'Enable'} automatic barrier opening at ${gate.name}?`} confirmLabel={gate.auto_open ? 'Disable' : 'Enable'} onCancel={() => setGate(null)} onConfirm={async () => { await write('settings/anpr-auto-entry', { passage_id: gate.id, enabled: !gate.auto_open }); await refresh(); setGate(null) }} />}
      {remove && <ConfirmDialog open title="Remove camera" message={`Remove the camera at ${remove.host} from Operations settings?`} confirmLabel="Remove camera" danger onCancel={() => setRemove(null)} onConfirm={async () => { await write(`settings/cameras/${remove.id}`, undefined, 'DELETE'); await refresh(); setRemove(null) }} />}
    </Shell>
  )
}

function AccountFields({ account }: { account: User | null }) {
  return <>
    <div className="admin-form-columns">
      <label>Full name<input name="name" defaultValue={account?.name} autoComplete="name" required /></label>
      <label>Email<input name="email" type="email" autoComplete="email" defaultValue={account?.email} required /></label>
    </div>
    <label>{account ? 'New password (optional)' : 'Temporary password'}<input name="password" type="password" autoComplete="new-password" minLength={8} required={!account} /></label>
    <label className="row"><input type="checkbox" name="is_active" defaultChecked={account?.is_active !== false} /> Active account</label>
  </>
}

function accountFields(form: FormData) {
  return { name: String(form.get('name')).trim(), email: String(form.get('email')).trim(), password: form.get('password') || null, is_active: form.has('is_active') }
}

function matchAccount(account: User, search: string) {
  return `${account.name} ${account.email}`.toLowerCase().includes(search.trim().toLowerCase())
}

function GateAssignments({ passages, selected }: { passages: Passage[]; selected?: string[] }) {
  return <div className="admin-side-by-side">
    {(['entry', 'exit'] as const).map((type) => <fieldset className="admin-choice-group" key={type}><legend>{type === 'entry' ? 'Entry gates' : 'Exit gates'}</legend>
      <div className="admin-checklist">{passages.filter((item) => item.type === type).map((item) => <label key={item.id}><input type="checkbox" name="passages" value={item.id} defaultChecked={selected?.includes(item.id)} /> {item.name}</label>)}</div>
    </fieldset>)}
  </div>
}

export function OperatorsPage() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['operators'], queryFn: () => api<{ operators: User[]; passages: Passage[] }>('/api/admin/operators') })
  const [editor, setEditor] = useState<Editor<User> | null>(null)
  const [search, setSearch] = useState('')
  const data = query.data
  const rows = data?.operators.filter((account) => matchAccount(account, search)) ?? []
  const selected = editor?.item
  return (
    <Shell>
      <PageHeader title="Operators" description="Manage booth staff and their assigned gates." actions={data && <button className="btn" type="button" onClick={() => setEditor({ item: null })}>Add operator</button>} />
      <SearchField value={search} onChange={setSearch} label="Search operators by name or email" />
      <QueryNotice query={query} />
      {data && <DataTable empty={!rows.length} emptyMessage={search ? 'No operators match your search.' : 'No operator accounts.'} colSpan={4} head={<tr><th>Operator</th><th>Assigned gates</th><th>Status</th><th className="table-actions">Actions</th></tr>}>
        {rows.map((operator) => <tr key={operator.id}>
          <td><strong>{operator.name}</strong><small className="workflow-meta">{operator.email}</small></td>
          <td>{operator.passages.length ? <div className="admin-tags">{operator.passages.map((id) => <span className="admin-tag" key={id}>{data.passages.find((item) => item.id === id)?.name ?? id}</span>)}</div> : <span className="muted">Unassigned</span>}</td>
          <td><ToggleLabel active={operator.is_active !== false} /></td><td className="table-actions"><button className="btn secondary" type="button" onClick={() => setEditor({ item: operator })}>Edit operator</button></td>
        </tr>)}
      </DataTable>}
      {editor && data && <SaveDialog title={selected ? `Edit ${selected.name}` : 'Add operator'} label={selected ? 'Save operator' : 'Add operator'} wide close={() => setEditor(null)} save={async (form) => {
        await write(selected ? `operators/${selected.id}` : 'operators', { ...accountFields(form), passages: form.getAll('passages').map(String) }, selected ? 'PUT' : 'POST')
        await Promise.all([queryClient.invalidateQueries({ queryKey: ['operators'] }), queryClient.invalidateQueries({ queryKey: ['users'] })])
      }}>
        <AccountFields account={selected ?? null} /><GateAssignments passages={data.passages} selected={selected?.passages} />
      </SaveDialog>}
    </Shell>
  )
}

export function UsersPage() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['users'], queryFn: () => api<{ users: User[]; roles: string[] }>('/api/admin/users') })
  const actor = useMe().data?.user
  const [search, setSearch] = useState('')
  const [editor, setEditor] = useState<Editor<User> | null>(null)
  const data = query.data
  const roles = data?.roles.filter((role) => role !== 'super_admin' || actor?.roles.includes('super_admin')) ?? []
  const rows = data?.users.filter((account) => matchAccount(account, search)) ?? []
  const selected = editor?.item
  return (
    <Shell>
      <PageHeader title="Users" description="Manage staff accounts, roles, and individual access." actions={data && <button className="btn" type="button" disabled={!roles.length} onClick={() => setEditor({ item: null })}>Add user</button>} />
      <SearchField value={search} onChange={setSearch} label="Search users by name or email" />
      <QueryNotice query={query} />
      {data && <DataTable empty={!rows.length} emptyMessage={search ? 'No users match your search.' : 'No staff accounts.'} colSpan={4} head={<tr><th>User</th><th>Roles</th><th>Status</th><th className="table-actions">Actions</th></tr>}>
        {rows.map((user) => <tr key={user.id}>
          <td><strong>{user.name}</strong><small className="workflow-meta">{user.email}</small></td>
          <td><div className="admin-tags">{user.roles.map((role) => <span className="admin-tag admin-capitalize" key={role}>{displayName(role)}</span>)}</div></td>
          <td><ToggleLabel active={user.is_active !== false} /></td>
          <td className="table-actions"><div className="admin-row-actions"><button className="btn secondary" type="button" onClick={() => setEditor({ item: user })}>Edit user</button><Link className="panel-link" to={`/admin/users/${user.id}/access`}>Manage access <Icon name="chevron" size={14} /></Link></div></td>
        </tr>)}
      </DataTable>}
      {editor && <SaveDialog title={selected ? `Edit ${selected.name}` : 'Add user'} label={selected ? 'Save user' : 'Add user'} wide close={() => setEditor(null)} save={async (form) => {
        const role = selected ? selected.primary_role || selected.roles[0] || roles[0] || 'manager' : form.get('role')
        await write(selected ? `users/${selected.id}` : 'users', { ...accountFields(form), role }, selected ? 'PUT' : 'POST')
        await Promise.all([queryClient.invalidateQueries({ queryKey: ['users'] }), queryClient.invalidateQueries({ queryKey: ['operators'] })])
      }}>
        <AccountFields account={selected ?? null} />
        {!selected && <label>Role<select name="role" required defaultValue=""><option value="" disabled>Select role</option>{roles.map((role) => <option key={role} value={role}>{displayName(role)}</option>)}</select></label>}
      </SaveDialog>}
    </Shell>
  )
}

function PermissionGroups({ modules, selected, change, locked }: { modules: Module[]; selected: string[]; change: (name: string, checked: boolean) => void; locked?: boolean }) {
  return <div className="admin-permissions">
    {modules.map((module) => <details key={module.key} className="admin-permission-group">
      <summary><strong>{module.label}</strong><span className="muted">{module.permissions.filter(({ name }) => selected.includes(name)).length} / {module.permissions.length}</span><Icon name="down" size={16} /></summary>
      <div className="admin-checklist">{module.permissions.map((permission) => <label key={permission.name}><input type="checkbox" checked={selected.includes(permission.name)} onChange={(event) => change(permission.name, event.target.checked)} disabled={locked} /> {permission.label}</label>)}</div>
    </details>)}
  </div>
}

function toggleOption(list: string[], name: string, checked: boolean) {
  return checked ? [...list, name] : list.filter((item) => item !== name)
}

type Access = { user: User; roles: { id: number; name: string }[]; modules: Module[]; role_permissions: string[]; direct: string[]; denied: string[] }

function AccessEditor({ data }: { data: Access }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [review, setReview] = useState(false)
  const [roles, setRoles] = useState(data.user.roles)
  const [primary, setPrimary] = useState(data.user.primary_role)
  const [permissions, setPermissions] = useState(() => [...new Set([...data.role_permissions, ...data.direct])].filter((name) => !data.denied.includes(name)))
  const visibleRoles = data.roles.map(({ name }) => name)
  const canEdit = !roles.some((role) => !visibleRoles.includes(role))
  const activeRole = primary && roles.includes(primary) ? primary : roles[0]
  const fullAccess = roles.includes('super_admin')
  const effectivePermissions = fullAccess ? data.modules.flatMap(({ permissions: items }) => items.map(({ name }) => name)) : permissions
  return <>
    <Link className="panel-link workflow-back" to="/admin/users">‹ All users</Link>
    <PageHeader title={`Access for ${data.user.name}`} description={data.user.email} actions={canEdit && <button className="btn" type="button" disabled={!activeRole} onClick={() => setReview(true)}>Save access</button>} />
    {!canEdit && <p className="card muted workflow-copy">Only a super admin can change this account’s access.</p>}
    <div className="admin-split admin-access">
      <section className="card admin-preview"><h2>Assigned roles</h2>
        <div className="admin-checklist">{data.roles.map(({ name }) => <label key={name}><input type="checkbox" checked={roles.includes(name)} disabled={!canEdit} onChange={(event) => setRoles((items) => toggleOption(items, name, event.target.checked))} /> <span className="admin-capitalize">{displayName(name)}</span></label>)}</div>
        {activeRole && <label>Primary role<select value={activeRole} disabled={!canEdit} onChange={(event) => setPrimary(event.target.value)}>{roles.map((name) => <option key={name} value={name}>{displayName(name)}</option>)}</select></label>}
      </section>
      <section className="admin-section">
        <h2>Effective permissions</h2>
        <p className="muted workflow-copy">{fullAccess ? 'The super admin role grants every permission.' : 'Select what this account can do. Unchecked permissions stay unavailable, including permissions normally granted by its roles.'}</p>
        <PermissionGroups modules={data.modules} selected={effectivePermissions} locked={!canEdit || fullAccess} change={(name, checked) => setPermissions((items) => toggleOption(items, name, checked))} />
      </section>
    </div>
    {review && activeRole && <ConfirmDialog open title="Save account access" message={`Save the selected roles and permissions for ${data.user.name}?`} confirmLabel="Save access" onCancel={() => setReview(false)} onConfirm={async () => {
      await write(`users/${data.user.id}/access`, { roles, primary_role: activeRole, permissions: effectivePermissions }, 'PUT')
      await Promise.all([queryClient.invalidateQueries({ queryKey: ['users'] }), queryClient.invalidateQueries({ queryKey: ['access', String(data.user.id)] }), queryClient.invalidateQueries({ queryKey: ['roles'] })])
      navigate('/admin/users')
    }} />}
  </>
}

export function AccessPage() {
  const { id } = useParams()
  const query = useQuery({ queryKey: ['access', id], queryFn: () => api<Access>(`/api/admin/users/${id}/access`) })
  return <Shell><QueryNotice query={query} />{query.data && <AccessEditor key={id} data={query.data} />}</Shell>
}

function RoleEditor({ role, modules, close, refresh }: { role: RoleRow | null; modules: Module[]; close: () => void; refresh: () => Promise<unknown> }) {
  const [permissions, setPermissions] = useState(role?.permissions ?? [])
  return <SaveDialog title={role ? `Edit ${displayName(role.name)}` : 'Add role'} label={role ? 'Save role' : 'Add role'} wide close={close} save={async (form) => {
    await write(role ? `roles/${role.id}` : 'roles', { name: role?.is_system ? role.name : String(form.get('name')).trim(), permissions }, role ? 'PUT' : 'POST')
    await refresh()
  }}>
    {role?.is_system ? <p className="muted workflow-copy">{role.name === 'super_admin' ? 'The super admin role includes every permission.' : 'System role names are fixed.'}</p> : <label>Role name<input name="name" defaultValue={role?.name} required /></label>}
    <PermissionGroups modules={modules} selected={permissions} locked={role?.name === 'super_admin'} change={(name, checked) => setPermissions((items) => toggleOption(items, name, checked))} />
  </SaveDialog>
}

export function RolesPage() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['roles'], queryFn: () => api<{ roles: RoleRow[]; modules: Module[] }>('/api/admin/roles') })
  const [editor, setEditor] = useState<Editor<RoleRow> | null>(null)
  const [remove, setRemove] = useState<RoleRow | null>(null)
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['roles'] })
  return (
    <Shell>
      <PageHeader title="Roles" description="Manage the permission sets available to staff accounts." actions={query.data && <button className="btn" type="button" onClick={() => setEditor({ item: null })}>Add role</button>} />
      <QueryNotice query={query} />
      {query.data && <DataTable empty={!query.data.roles.length} emptyMessage="No roles defined." colSpan={4} head={<tr><th>Role</th><th>Accounts</th><th>Permissions</th><th className="table-actions">Actions</th></tr>}>
        {query.data.roles.map((role) => <tr key={role.id}>
          <td><strong className="admin-capitalize">{displayName(role.name)}</strong>{role.is_system && <small className="workflow-meta">System role</small>}</td>
          <td>{role.users}</td><td>{role.name === 'super_admin' ? 'All' : role.permissions.length}</td>
          <td className="table-actions"><div className="admin-row-actions">
            {role.name !== 'super_admin' && <button className="btn secondary" type="button" onClick={() => setEditor({ item: role })}>Edit role</button>}
            {!role.is_system && role.users === 0 && <button className="btn danger" type="button" onClick={() => setRemove(role)}>Delete</button>}
          </div></td>
        </tr>)}
      </DataTable>}
      {editor && query.data && <RoleEditor role={editor.item} modules={query.data.modules} refresh={refresh} close={() => setEditor(null)} />}
      {remove && <ConfirmDialog open title="Delete role" message={`Delete the ${displayName(remove.name)} role?`} confirmLabel="Delete role" danger onCancel={() => setRemove(null)} onConfirm={async () => { await write(`roles/${remove.id}`, undefined, 'DELETE'); await refresh(); setRemove(null) }} />}
    </Shell>
  )
}

type RevenueRow = { count: number; revenue_cents: number }
type Report = {
  from: string; to: string; total: number; currency: string; revenue_cents: number
  subscription_revenue_cents: number; subscription_issues: number
  by_status_rows: ({ status: string } & RevenueRow)[]
  by_status: Record<string, number>
  by_method: ({ code: string; name: string } & RevenueRow)[]
  canExport: boolean
}

export function ReportsPage() {
  const [params, setParams] = useSearchParams()
  const start = params.get('start') ?? ''
  const end = params.get('end') ?? ''
  const [rangeError, setRangeError] = useState('')
  const query = useQuery({ queryKey: ['reports', start, end], queryFn: () => api<Report>(`/api/admin/reports?${new URLSearchParams({ start, end })}`) })
  const data = query.data
  const csv = data?.canExport ? `/api/admin/reports/export?${new URLSearchParams({ start: start || data.from, end: end || data.to })}` : null
  const statuses = data?.by_status_rows ?? Object.entries(data?.by_status ?? {}).map(([status, count]) => ({ status, count, revenue_cents: 0 }))
  return (
    <Shell>
      <PageHeader title="Reports" description="Review parking revenue and pass activity for a date range." actions={csv && <a className="btn secondary" href={csv}>Export sessions CSV</a>} />
      <form key={`${start || data?.from}-${end || data?.to}`} className="card workflow-filters" onSubmit={(event) => {
        event.preventDefault()
        const form = new FormData(event.currentTarget)
        const from = String(form.get('start') ?? '')
        const to = String(form.get('end') ?? '')
        if (from && to && from > to) { setRangeError('Choose an end date on or after the start date.'); return }
        setRangeError('')
        setParams({ start: from, end: to })
      }}>
        <div className="workflow-filter-row"><label>From<input name="start" type="date" defaultValue={start || data?.from} /></label><label>Through<input name="end" type="date" defaultValue={end || data?.to} /></label><button className="btn">Apply dates</button></div>
        {rangeError && <p className="error" role="alert">{rangeError}</p>}
      </form>
      <QueryNotice query={query} />
      {data && <>
        <div className="admin-metrics"><Metric label="Parking sessions" value={data.total} icon="car" /><Metric label="Parking revenue" value={money(data.revenue_cents, data.currency)} icon="cash" /><Metric label="Pass revenue" value={money(data.subscription_revenue_cents, data.currency)} icon="card" /><Metric label="Pass issues and renewals" value={data.subscription_issues} icon="ticket" /></div>
        <div className="admin-side-by-side">
          <section className="admin-section"><h2>By session status</h2>
            <DataTable empty={!statuses.length} emptyMessage="No sessions for this date range." colSpan={3} head={<tr><th>Status</th><th>Sessions</th><th>Revenue</th></tr>}>{statuses.map((row) => <tr key={row.status}><td><StatusPill status={row.status} /></td><td>{row.count}</td><td>{money(row.revenue_cents, data.currency)}</td></tr>)}</DataTable>
          </section>
          <section className="admin-section"><h2>By payment method</h2>
            <DataTable empty={!data.by_method.length} emptyMessage="No recorded payments in this date range." colSpan={3} head={<tr><th>Method</th><th>Payments</th><th>Revenue</th></tr>}>{data.by_method.map((row) => <tr key={row.code}><td>{row.name}</td><td>{row.count}</td><td>{money(row.revenue_cents, data.currency)}</td></tr>)}</DataTable>
          </section>
        </div>
      </>}
    </Shell>
  )
}

type AuditEvent = { id: number; action: string; action_label: string; user: string; subject: string; summary: string | null; ip_address: string | null; created_at: string }

export function AuditPage() {
  const [page, setPage] = useState(1)
  const query = useQuery({ queryKey: ['audit', page], queryFn: () => api<PageMeta & { items: AuditEvent[] }>(`/api/admin/audit?page=${page}`) })
  const data = query.data
  return (
    <Shell>
      <PageHeader title="Audit log" description="Review staff and system activity in the parking system." />
      <QueryNotice query={query} />
      {data && <DataTable empty={!data.items.length} emptyMessage="No audit events recorded." colSpan={3}
        footer={<PagePager data={data} onPage={setPage} />}
        head={<tr><th>Activity</th><th>Performed by</th><th>Time</th></tr>}>
        {data.items.map((item) => <tr key={item.id}>
          <td className="admin-audit-event"><strong>{item.action_label || item.action}</strong>{item.subject && <small className="workflow-meta">{item.subject}</small>}{(item.summary || item.ip_address) && (
            <details className="admin-audit-detail"><summary>Event details</summary>{item.summary && <p>{item.summary}</p>}{item.ip_address && <p>IP address <strong>{item.ip_address}</strong></p>}</details>
          )}</td>
          <td>{item.user}</td><td><time dateTime={item.created_at}>{formatStamp(item.created_at)}</time></td>
        </tr>)}
      </DataTable>}
    </Shell>
  )
}

export function ForgotPasswordPage() {
  return (
    <AuthShell title="Reset your password" description="Enter the email address associated with your staff account.">
      <SaveForm label="Request reset" busyLabel="Requesting…" submit={async (form) => {
        const result = await api<{ status: string }>('/api/auth/forgot-password', { method: 'POST', body: JSON.stringify({ email: form.get('email') }) })
        return result.status
      }}>
        <label>Email address<input name="email" type="email" autoComplete="username" required /></label>
      </SaveForm>
      <Link className="panel-link auth-back" to="/login">‹ Back to sign in</Link>
    </AuthShell>
  )
}

export function ResetPasswordPage() {
  const { token: legacyToken } = useParams()
  const { hash } = useLocation()
  const token = new URLSearchParams(hash.slice(1)).get('token') ?? legacyToken
  const [params] = useSearchParams()
  const navigate = useNavigate()
  return (
    <AuthShell title="Choose a new password" description="Use at least eight characters.">
      <SaveForm label="Reset password" submit={async (form) => {
        if (!token) throw new Error('This reset link is incomplete. Request a new password reset.')
        if (form.get('password') !== form.get('password_confirmation')) throw new Error('The new passwords do not match.')
        await api('/api/auth/reset-password', {
          method: 'POST',
          body: JSON.stringify({
            token,
            email: form.get('email'),
            password: form.get('password'),
            password_confirmation: form.get('password_confirmation'),
          }),
        })
        navigate('/login')
      }}>
        <label>Email address<input name="email" type="email" autoComplete="username" defaultValue={params.get('email') || ''} required /></label>
        <label>New password<input name="password" type="password" autoComplete="new-password" minLength={8} required /></label>
        <label>Confirm new password<input name="password_confirmation" type="password" autoComplete="new-password" minLength={8} required /></label>
      </SaveForm>
      <Link className="panel-link auth-back" to="/login">‹ Back to sign in</Link>
    </AuthShell>
  )
}
