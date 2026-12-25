import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type ParkingSession } from './api'
import { Icon } from './icons'
import { Pager, Shell, useMe } from './layout'
import { QrCode } from './QrCode'
import { formatStamp } from './time'
import { AppMultiSelect, AppSelect, ConfirmDialog, DataTable, PageHeader, StatusPill } from './ui'

type Gate = { id: string; name: string }
type CashMethod = { id: number; name: string }
type SessionList = {
  items: ParkingSession[]
  total: number
  per_page: number
  statuses: string[]
  entryGates: Gate[]
  defaultEntryPassageId: string | null
  canManualEntry: boolean
  cashMethods: CashMethod[]
}
type SessionDetail = {
  session: ParkingSession
  history: ParkingSession[]
  anpr: { id: number; lane: string; direction: string; captured_at: string; has_snapshot: boolean }[]
  passages: (Gate & { type: 'entry' | 'exit' })[]
  canManage: boolean
  canCollectCash: boolean
  cashMethods: CashMethod[]
}
type ExitDesk = {
  entryGates: Gate[]
  vehicles: ParkingSession[]
  exitGates: Gate[]
  canSwitchGates: boolean
  canPay: boolean
  canCollectCash: boolean
  telebirrAvailable: boolean
  cashAvailable: boolean
  cashMethods: CashMethod[]
}

const sessionPath = '/admin/parking-sessions'
const sessionApi = '/api/admin/parking-sessions'
const refreshKeys = ['sessions', 'session', 'exit-desk', 'kiosk', 'dashboard', 'parked', 'recent']
const tabs = [['inside', 'Inside now'], ['exit', 'At exit'], ['history', 'History'], ['all', 'All visits']] as const

function useRefreshParking() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ predicate: ({ queryKey }) => refreshKeys.some((key) => key === queryKey[0]) })
}

function post(path: string, payload?: object) {
  return api(path, { method: 'POST', body: payload ? JSON.stringify(payload) : undefined })
}

function gateOptions(gates: Gate[]) {
  return gates.map(({ id, name }) => ({ value: id, label: name }))
}

function ActionError({ error }: { error: unknown }) {
  return error ? <p className="error workflow-error" role="alert">{error instanceof Error ? error.message : 'Could not complete the action.'}</p> : null
}

function LoadNotice({ pending, error, retry }: { pending: boolean; error: unknown; retry: () => void }) {
  if (pending) return <div className="card muted" role="status">Loading parking activity…</div>
  if (!error) return null
  return (
    <div className="card workflow-notice">
      <ActionError error={error} />
      <button type="button" className="btn secondary" onClick={retry}>Retry</button>
    </div>
  )
}

function GateSelect({ label, value, onChange, gates }: { label: string; value: string; onChange: (value: string) => void; gates: Gate[] }) {
  return (
    <div className="workflow-field">
      <span>{label}</span>
      <AppSelect value={value} onChange={onChange} options={gateOptions(gates)} placeholder={`Select ${label.toLowerCase()}`} />
    </div>
  )
}

function CashDialog({ session, methods, onClose, notes }: { session: ParkingSession; methods: CashMethod[]; onClose: () => void; notes?: boolean }) {
  const [method, setMethod] = useState(() => String(methods[0]?.id ?? ''))
  const [note, setNote] = useState('')
  const noteId = useId()
  const refresh = useRefreshParking()
  const amount = session.amount_formatted || session.preview_amount_formatted || 'the displayed fee'
  const barrier = session.exit_auto_open === true
    ? 'Automatic opening is enabled for this gate.'
    : session.exit_auto_open === false
      ? 'Staff control the exit barrier for this visit.'
      : 'Automatic opening depends on the exit gate settings.'
  return (
    <ConfirmDialog
      open
      title="Collect cash"
      message={`Record ${amount} in cash for ${session.plate_number}? ${barrier}`}
      confirmLabel="Record cash payment"
      confirmDisabled={!method || !methods.some(({ id }) => String(id) === method)}
      onCancel={onClose}
      onConfirm={async () => {
        await post(`${sessionApi}/${session.id}/collect-cash`, { payment_method_id: Number(method), cash_note: note.trim() || null })
        await refresh()
        onClose()
      }}
    >
      {methods.length > 1 && <AppSelect value={method} onChange={setMethod} options={methods.map(({ id, name }) => ({ value: String(id), label: name }))} placeholder="Select cash method" />}
      {notes && <label htmlFor={noteId}>Cash note (optional)<input id={noteId} value={note} onChange={(event) => setNote(event.target.value)} /></label>}
    </ConfirmDialog>
  )
}

function EntryDialog({ gates, initialGate, onClose, onRecorded }: { gates: Gate[]; initialGate: string | null; onClose: () => void; onRecorded?: (session: ParkingSession) => void }) {
  const [plate, setPlate] = useState('')
  const [gate, setGate] = useState(initialGate ?? '')
  const refresh = useRefreshParking()
  const validGate = gates.find(({ id }) => id === gate)?.id ?? gates[0]?.id ?? ''
  return (
    <ConfirmDialog
      open
      title="Manual entry"
      message="Record the vehicle and open the entry barrier. Continue only when the lane is clear."
      confirmLabel="Open entry"
      confirmDisabled={!plate.trim() || !validGate}
      onCancel={onClose}
      onConfirm={async () => {
        const result = await api<{ session: ParkingSession }>('/api/admin/entry', { method: 'POST', body: JSON.stringify({ plate_number: plate.trim(), passage_id: validGate }) })
        await refresh()
        onRecorded?.(result.session)
        onClose()
      }}
    >
      <label>Plate number<input value={plate} onChange={(event) => setPlate(event.target.value)} placeholder="AA-3-12345" maxLength={32} required /></label>
      <GateSelect label="Entry gate" value={validGate} onChange={setGate} gates={gates} />
    </ConfirmDialog>
  )
}

export function SessionsPage() {
  const [search, setSearch] = useState('')
  const [tab, setTab] = useState('inside')
  const [status, setStatus] = useState<string[]>([])
  const [page, setPage] = useState(1)
  const [entryOpen, setEntryOpen] = useState(false)
  const [cashSession, setCashSession] = useState<ParkingSession | null>(null)
  const query = useQuery({
    queryKey: ['sessions', search, tab, status, page],
    queryFn: () => api<SessionList>(`${sessionApi}?${new URLSearchParams({ tab, search, page: String(page), status: status.join(',') })}`),
    placeholderData: keepPreviousData,
  })
  const data = query.data
  const rows = data?.items ?? []
  const statuses = [{ value: 'all', label: 'All statuses' }, ...(data?.statuses ?? []).map((value) => ({ value, label: value.replaceAll('_', ' ') }))]
  return (
    <Shell>
      <PageHeader title="Parking sessions" actions={data?.canManualEntry && <button className="btn" type="button" onClick={() => setEntryOpen(true)}><Icon name="entry" size={17} /> Manual entry</button>} />
      <section className="card workflow-filters" aria-label="Filter parking sessions">
        <div className="tabs" aria-label="Visit state">
          {tabs.map(([value, label]) => <button type="button" key={value} className={`btn tab${tab === value ? ' active' : ''}`} aria-pressed={tab === value} onClick={() => { setTab(value); setStatus([]); setPage(1) }}>{label}</button>)}
        </div>
        <div className="workflow-filter-row">
          <input type="search" aria-label="Search by plate" placeholder="Search by plate" value={search} onChange={(event) => { setSearch(event.target.value); setPage(1) }} />
          <AppMultiSelect options={statuses} value={status} placeholder="All statuses" onChange={(next) => { setStatus(next); setPage(1) }} />
          {(search || status.length > 0) && <button type="button" className="btn secondary" onClick={() => { setSearch(''); setStatus([]); setPage(1) }}>Clear filters</button>}
        </div>
      </section>
      <LoadNotice pending={query.isPending} error={query.error} retry={() => void query.refetch()} />
      {data && (
        <DataTable
          head={<tr><th scope="col">Vehicle</th><th scope="col">Status</th><th scope="col" className="session-aux">Entry</th><th scope="col" className="session-aux">Exit</th><th scope="col" className="session-aux">Amount</th><th scope="col" className="table-actions">Actions</th></tr>}
          empty={!rows.length}
          emptyMessage={search || status.length ? 'No visits match these filters.' : 'No visits in this view.'}
          colSpan={6}
          footer={<Pager page={page} perPage={data.per_page} total={data.total} onPage={setPage} />}
        >
          {rows.map((row) => (
            <tr key={row.id}>
              <td><Link className="plate-text" to={`${sessionPath}/${row.id}`}>{row.plate_number}</Link>{row.is_subscriber && <span className="pass-pill">Pass</span>}<small className="workflow-meta">Visit #{row.id}</small></td>
              <td><StatusPill status={row.status} />{row.amount_formatted && <small className="workflow-meta mobile-session-amount">{row.amount_formatted}</small>}</td>
              <td className="session-aux">{formatStamp(row.entered_at)}{row.entry_passage_name && <small className="workflow-meta">{row.entry_passage_name}</small>}</td>
              <td className="session-aux">{formatStamp(row.exited_at)}{row.exit_passage_name && <small className="workflow-meta">{row.exit_passage_name}</small>}</td>
              <td className="session-aux">{row.amount_formatted || '—'}{(row.payment_method_name || row.payment_method) && <small className="workflow-meta">{row.payment_method_name || row.payment_method}</small>}</td>
              <td className="table-actions">{row.can_collect_cash && data.cashMethods.length > 0 && <button type="button" className="btn secondary" disabled={query.isPlaceholderData} onClick={() => setCashSession(row)}>Collect cash</button>} <Link className="panel-link" to={`${sessionPath}/${row.id}`} aria-label={`View visit for ${row.plate_number}`}>View <Icon name="chevron" size={14} /></Link></td>
            </tr>
          ))}
        </DataTable>
      )}
      {entryOpen && data?.canManualEntry && <EntryDialog gates={data.entryGates} initialGate={data.defaultEntryPassageId} onClose={() => setEntryOpen(false)} />}
      {cashSession && data && <CashDialog session={cashSession} methods={data.cashMethods} onClose={() => setCashSession(null)} />}
    </Shell>
  )
}

function Disclosure({ title, meta, children }: { title: string; meta?: string | number; children: ReactNode }) {
  return (
    <details className="card workflow-disclosure">
      <summary><span>{title}</span>{meta !== undefined && <span className="muted">{meta}</span>}<Icon name="down" size={16} /></summary>
      <div className="workflow-disclosure-body">{children}</div>
    </details>
  )
}

function Facts({ items }: { items: [string, ReactNode][] }) {
  return <dl className="workflow-facts">{items.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || '—'}</dd></div>)}</dl>
}

function gateActivity(at?: string | null, actor?: string | null, source?: string | null) {
  return [at && formatStamp(at), actor, source && ({ manual: 'Manual', anpr: 'ANPR', telebirr: 'Payment', cash: 'Cash', subscription: 'Subscription', retry: 'Retry' }[source] || source)].filter(Boolean).join(' · ')
}

function GateCorrection({ session, entries, exits }: { session: ParkingSession; entries: Gate[]; exits: Gate[] }) {
  const [entryDraft, setEntry] = useState<string | null>(null)
  const [exitDraft, setExit] = useState<string | null>(null)
  const entry = entryDraft ?? entries.find(({ name }) => name === session.entry_passage_name)?.id ?? ''
  const exit = exitDraft ?? session.exit_passage_id ?? exits.find(({ name }) => name === session.exit_passage_name)?.id ?? ''
  const refresh = useRefreshParking()
  const save = useMutation({
    mutationFn: () => api(`${sessionApi}/${session.id}/gates`, { method: 'PUT', body: JSON.stringify({ entry_passage_id: entry || null, exit_passage_id: exit || null }) }),
    onSuccess: async () => {
      await refresh()
      setEntry(null)
      setExit(null)
    },
  })
  return (
    <form className="grid" onSubmit={(event) => { event.preventDefault(); if (!save.isPending) save.mutate() }}>
      <p className="muted workflow-copy">Update the recorded gates for this visit. The barriers stay in their current position.</p>
      <fieldset className="workflow-filter-row workflow-fieldset" disabled={save.isPending}>
        <GateSelect label="Recorded entry gate" value={entry} onChange={(next) => { setEntry(next); save.reset() }} gates={[{ id: '', name: 'Unassigned' }, ...entries]} />
        <GateSelect label="Recorded exit gate" value={exit} onChange={(next) => { setExit(next); save.reset() }} gates={[{ id: '', name: 'Unassigned' }, ...exits]} />
        <button className="btn secondary" disabled={save.isPending}>Save gates</button>
      </fieldset>
      <ActionError error={save.error} />
      {save.isSuccess && <p className="muted workflow-copy" role="status">Recorded gates updated.</p>}
    </form>
  )
}

function StartExit({ session, gates, preferred, onStarted }: { session: ParkingSession; gates: Gate[]; preferred?: string | null; onStarted?: (gate: string) => void }) {
  const [choice, setChoice] = useState(preferred ?? '')
  const [open, setOpen] = useState(false)
  const refresh = useRefreshParking()
  const validGate = gates.find(({ id }) => id === choice) ?? gates[0]
  if (!validGate) return null
  return (
    <>
      <div className="workflow-filter-row">
        <GateSelect label="Exit gate" value={validGate.id} onChange={setChoice} gates={gates} />
        <button type="button" className="btn" onClick={() => setOpen(true)}>Start exit</button>
      </div>
      {open && <ConfirmDialog open title="Start exit" message={`Move ${session.plate_number} to ${validGate.name}? A valid parking pass may trigger the barrier. Check that the lane is clear.`} confirmLabel="Start exit" onCancel={() => setOpen(false)} onConfirm={async () => {
        await post(`${sessionApi}/${session.id}/start-exit`, { passage_id: validGate.id })
        await refresh()
        onStarted?.(validGate.id)
        setOpen(false)
      }} />}
    </>
  )
}

function VisitDetail({ data }: { data: SessionDetail }) {
  const [dialog, setDialog] = useState<'cash' | 'void' | 'retry' | null>(null)
  const user = useMe().data?.user
  const refresh = useRefreshParking()
  const { session, passages, history, anpr } = data
  const validExits = passages.filter((gate) => gate.type === 'exit' && (user?.can['gate.control_all'] || user?.passages.includes(gate.id)))
  const canStart = session.status === 'parked' && user?.can['payments.collect'] && validExits.length > 0
  const canCash = session.status === 'pending_payment' && data.canCollectCash
  const canRetry = data.canManage && (session.status === 'paid' || session.status === 'gate_failed')
  const canVoid = data.canManage && session.status === 'pending_payment'

  return (
    <>
      <Link className="panel-link workflow-back" to={sessionPath}>‹ All parking sessions</Link>
      <PageHeader title={session.plate_number} description={`Visit #${session.id}`} actions={<div className="row"><StatusPill status={session.status} />{session.is_subscriber && <span className="pass-pill">Pass</span>}</div>} />
      <section className="card visit-overview" aria-label="Visit overview">
        <div className="visit-amount"><span className="muted">Parking fee</span><strong>{session.amount_formatted || '—'}</strong></div>
        <Facts items={[[ 'Entered', formatStamp(session.entered_at)], ['Duration', session.duration_label], ['Exit gate', session.exit_passage_name]]} />
        {(canStart || canCash || canRetry) && (
          <div className="visit-primary">
            {canStart && <StartExit session={session} gates={validExits} preferred={session.exit_passage_id} />}
            {canCash && <button type="button" className="btn" onClick={() => setDialog('cash')}>Collect cash</button>}
            {canRetry && <button type="button" className="btn" onClick={() => setDialog('retry')}>Retry barrier</button>}
          </div>
        )}
      </section>
      <div className="visit-facts">
        <section className="card workflow-section"><h2>Trip</h2><Facts items={[
          ['Entry gate', session.entry_passage_name], ['Exited', formatStamp(session.exited_at)],
          ['Parking type', session.is_subscriber ? (session.subscription_plan || 'Parking pass') : 'Hourly'],
          ...(session.is_subscriber ? [['Pass holder', session.subscription_holder], ['Pass starts', formatStamp(session.subscription_starts_at)], ['Pass expires', formatStamp(session.subscription_ends_at)]] as [string, ReactNode][] : []),
        ]} /></section>
        {(session.status !== 'parked' || session.payment_method || session.paid_at) && <section className="card workflow-section"><h2>Payment</h2><Facts items={[
          ['Payment method', session.payment_method_name || session.payment_method], ['Paid at', formatStamp(session.paid_at)],
          ['Collected by', session.collected_by_name], ...(session.cash_note ? [['Cash note', session.cash_note]] as [string, ReactNode][] : []),
        ]} /></section>}
      </div>
      <div className="workflow-disclosures">
        <Disclosure title="Gate activity and payment references">
          <Facts items={[
            ['Entry barrier', gateActivity(session.entry_gate_opened_at, session.entry_open_actor, session.entry_open_source)],
            ['Exit barrier', gateActivity(session.gate_opened_at, session.exit_open_actor, session.exit_open_source)],
            ['Telebirr merchant reference', session.merchant_reference], ['Telebirr prepay ID', session.prepay_id],
          ]} />
        </Disclosure>
        <Disclosure title="Plate history" meta={history.length}>
          {history.length ? <div className="table-scroll"><table><thead><tr><th>Visit</th><th>Entered</th><th>Status</th><th>Amount</th></tr></thead><tbody>{history.map((row) => (
            <tr key={row.id}><td><Link className="panel-link" to={`${sessionPath}/${row.id}`}>#{row.id}</Link></td><td>{formatStamp(row.entered_at)}</td><td><StatusPill status={row.status} /></td><td>{row.amount_formatted || '—'}</td></tr>
          ))}</tbody></table></div> : <p className="muted workflow-copy">No earlier visits found.</p>}
        </Disclosure>
        <Disclosure title="ANPR captures" meta={anpr.length}>
          {anpr.length ? <div className="table-scroll"><table><thead><tr><th>Lane</th><th>Direction</th><th>Captured</th><th>Image</th></tr></thead><tbody>{anpr.map((item) => (
            <tr key={item.id}><td>{item.lane}</td><td>{item.direction}</td><td>{formatStamp(item.captured_at)}</td><td>{item.has_snapshot && <a className="panel-link" href={`/api/admin/anpr-captures/${item.id}/snapshot`} target="_blank" rel="noreferrer">Snapshot</a>}</td></tr>
          ))}</tbody></table></div> : <p className="muted workflow-copy">No captures for this visit.</p>}
        </Disclosure>
        {data.canManage && <Disclosure title="Manage visit">
          <GateCorrection session={session} entries={passages.filter((gate) => gate.type === 'entry')} exits={passages.filter((gate) => gate.type === 'exit')} />
          {canVoid && <button type="button" className="btn danger workflow-void" onClick={() => setDialog('void')}>Void visit</button>}
        </Disclosure>}
      </div>
      {dialog === 'cash' && canCash && <CashDialog session={session} methods={data.cashMethods} onClose={() => setDialog(null)} notes />}
      {(dialog === 'void' || dialog === 'retry') && <ConfirmDialog open title={dialog === 'void' ? 'Void visit' : 'Retry barrier'} message={dialog === 'void' ? `Void the visit for ${session.plate_number} and cancel its pending payment?` : `Send another barrier command for ${session.plate_number}? Continue only when the lane is clear.`} confirmLabel={dialog === 'void' ? 'Void visit' : 'Retry barrier'} danger={dialog === 'void'} onCancel={() => setDialog(null)} onConfirm={async () => {
        await post(`${sessionApi}/${session.id}/${dialog === 'void' ? 'void' : 'retry-gate'}`)
        await refresh()
        setDialog(null)
      }} />}
    </>
  )
}

export function SessionShowPage() {
  const { id } = useParams()
  const query = useQuery({ queryKey: ['session', id], queryFn: () => api<SessionDetail>(`${sessionApi}/${id}`) })
  return <Shell>
    {query.data && <VisitDetail key={id} data={query.data} />}
    {(!query.data || query.error) && <LoadNotice pending={query.isPending} error={query.error} retry={() => void query.refetch()} />}
  </Shell>
}

function ExitPayment({ vehicle, data }: { vehicle: ParkingSession; data: ExitDesk }) {
  const allowTelebirr = data.telebirrAvailable
  const allowCash = data.cashAvailable && data.canCollectCash && vehicle.can_collect_cash
  const [choice, setChoice] = useState<'telebirr' | 'cash' | null>(null)
  const [cashOpen, setCashOpen] = useState(false)
  const [failedCode, setFailedCode] = useState<string | null>(null)
  const refresh = useRefreshParking()
  const code = vehicle.receive_code || vehicle.pay_url
  const prepare = useMutation({
    mutationFn: () => post(`${sessionApi}/${vehicle.id}/prepare-telebirr`),
    onSuccess: refresh,
  })
  function openTelebirr() {
    setChoice('telebirr')
    setFailedCode(null)
    if (!code && !prepare.isPending) prepare.mutate()
  }
  if (!allowTelebirr && !allowCash) return <p className="muted workflow-copy">No payment method is available for this visit.</p>

  return (
    <section className="exit-payment grid" aria-label="Payment">
      <div className="row">
        {allowTelebirr && <button type="button" className={choice === 'telebirr' ? 'btn' : 'btn secondary'} aria-pressed={choice === 'telebirr'} onClick={openTelebirr} disabled={prepare.isPending}>Telebirr</button>}
        {allowCash && <button type="button" className={choice === 'cash' ? 'btn' : 'btn secondary'} aria-pressed={choice === 'cash'} onClick={() => setChoice('cash')}>Cash</button>}
      </div>
      {choice === 'telebirr' && allowTelebirr && (
        <div className="exit-qr">
          {code && code !== failedCode ? <><QrCode value={code} size={220} onError={() => setFailedCode(code)} /><p className="workflow-copy">{vehicle.receive_code ? 'Ask the driver to scan in Telebirr.' : 'Ask the driver to scan to open the payment page.'}</p></> : prepare.isPending ? <p className="muted workflow-copy" role="status">Preparing Telebirr QR…</p> : (
            <><ActionError error={prepare.error} />{!prepare.error && <p className="muted workflow-copy">The QR code is unavailable.</p>}<button type="button" className="btn secondary" onClick={openTelebirr}>Retry QR</button></>
          )}
        </div>
      )}
      {choice === 'cash' && allowCash && <div className="row"><button type="button" className="btn" onClick={() => setCashOpen(true)}>Collect cash</button></div>}
      {cashOpen && allowCash && <CashDialog session={vehicle} methods={data.cashMethods} onClose={() => setCashOpen(false)} />}
    </section>
  )
}

function vehicleKey(vehicle: ParkingSession) {
  return vehicle.key ?? (vehicle.id ? `session-${vehicle.id}` : `plate-${vehicle.plate_number}`)
}

function BarrierOutcome({ vehicle, canRetry }: { vehicle: ParkingSession; canRetry: boolean }) {
  const [open, setOpen] = useState(false)
  const refresh = useRefreshParking()
  if (!['paid', 'gate_failed', 'gate_opened'].includes(vehicle.status)) return null

  const barrier = vehicle.status === 'gate_failed' ? 'Opening failed' : vehicle.gate_opened_at || vehicle.status === 'gate_opened' ? 'Opened' : 'Awaiting opening'
  const payment = vehicle.payment_method_name ? `Paid · ${vehicle.payment_method_name}` : vehicle.is_subscriber ? 'Parking pass' : 'Paid'
  return <div className="desk-outcome">
    <div role="status"><Facts items={[[ 'Payment', payment ], [ 'Barrier', barrier ]]} /></div>
    {canRetry && <button type="button" className="btn secondary" onClick={() => setOpen(true)}>Retry barrier</button>}
    {canRetry && open && <ConfirmDialog open title="Retry barrier" message={`Send another open command for ${vehicle.plate_number}? Check that the lane is clear.`} confirmLabel="Retry barrier" onCancel={() => setOpen(false)} onConfirm={async () => {
      await post(`${sessionApi}/${vehicle.id}/retry-gate`)
      setOpen(false)
      await refresh()
    }} />}
  </div>
}

export function ParkingDeskPage() {
  const [params, setParams] = useSearchParams()
  const parked = params.get('view') === 'parked'
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [entryOpen, setEntryOpen] = useState(false)
  const user = useMe().data?.user
  const parkedQuery = useQuery({
    queryKey: ['parked', 'desk', search, page],
    queryFn: () => api<{ items: ParkingSession[]; total: number; per_page: number }>(`/api/admin/parked-vehicles?${new URLSearchParams({ search, page: String(page) })}`),
    enabled: parked,
    refetchInterval: 4000,
  })
  const query = useQuery({ queryKey: ['exit-desk'], queryFn: () => api<ExitDesk>('/api/admin/exit-desk'), refetchInterval: 4000 })
  const [gate, setGate] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const listHeading = useRef<HTMLHeadingElement>(null)
  const vehicleHeading = useRef<HTMLHeadingElement>(null)
  const previousKey = useRef<string | null>(null)
  const parkedData = parkedQuery.data
  if (parked && parkedData && page > 1 && !parkedData.items.length) {
    const lastPage = Math.max(1, Math.ceil(parkedData.total / parkedData.per_page))
    if (page > lastPage) setPage(lastPage)
  }
  const data = query.data
  const gates = data?.exitGates ?? []
  const gateChoices = data?.canSwitchGates ? [{ id: 'all', name: 'All gates' }, ...gates] : gates
  const activeGate = gateChoices.find(({ id }) => id === gate)?.id ?? gateChoices[0]?.id
  const exitVehicles = (data?.vehicles ?? []).filter((item) => activeGate === 'all' || item.group_passage_id == null || item.group_passage_id === activeGate)
  const vehicles = parked ? parkedQuery.data?.items ?? [] : exitVehicles.filter((item) => item.plate_number.toLowerCase().includes(search.replace(/\s+/g, '').toLowerCase()))
  const listed = vehicles.find((item) => vehicleKey(item) === selected)
  const current = data?.vehicles.find((item) => vehicleKey(item) === selected && item.status !== 'parked') ?? listed
  const selectedId = selected?.startsWith('session-') ? selected.slice(8) : null
  // Keep a completed visit visible when it leaves the live queue.
  const detail = useQuery({
    queryKey: ['session', selectedId],
    queryFn: () => api<SessionDetail>(`${sessionApi}/${selectedId}`),
    enabled: !!selectedId && !current,
    refetchInterval: selectedId && !current ? 4000 : false,
  })
  const vehicle = current ?? (selectedId ? detail.data?.session : undefined)
  const activeKey = vehicle ? vehicleKey(vehicle) : null
  const canStart = vehicle?.status === 'parked' && gates.length > 0 && (parked ? user?.can['payments.collect'] : vehicle.can_start_exit)
  const canRetry = vehicle && ['paid', 'gate_failed'].includes(vehicle.status) && user?.can['sessions.manage'] && gates.some((item) => item.id === vehicle.exit_passage_id)
  const listQuery = parked ? parkedQuery : query

  function switchView(toParked: boolean) {
    setParams(toParked ? { view: 'parked' } : {})
    setSelected(null)
    setPage(1)
  }

  useEffect(() => {
    if (activeKey) vehicleHeading.current?.focus()
    if (!activeKey && previousKey.current) listHeading.current?.focus()
    previousKey.current = activeKey
  }, [activeKey])
  return (
    <Shell>
      <PageHeader title="Parking desk" description="Manage arrivals and checkouts by plate and lane." actions={<div className="row">
        {activeGate && <Link className="btn secondary" to={activeGate === 'all' ? '/' : `/?gate=${encodeURIComponent(activeGate)}`}><Icon name="monitor" size={16} /> Payment display</Link>}
        {!!data?.entryGates.length && <button type="button" className="btn" onClick={() => setEntryOpen(true)}><Icon name="entry" size={17} /> Manual entry</button>}
      </div>} />
      <div className="card desk-toolbar">
        <div className="tabs" aria-label="Vehicle list">
          <button type="button" className={`btn tab${parked ? '' : ' active'}`} aria-pressed={!parked} onClick={() => switchView(false)}><Icon name="scan" size={16} /> Exit queue</button>
          <button type="button" className={`btn tab${parked ? ' active' : ''}`} aria-pressed={parked} onClick={() => switchView(true)}><Icon name="car" size={16} /> Parked</button>
        </div>
        <input type="search" aria-label="Search by plate" placeholder="Search by plate" value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); setSelected(null) }} />
      </div>
      {entryOpen && data && <EntryDialog gates={data.entryGates} initialGate={data.entryGates[0]?.id} onClose={() => setEntryOpen(false)} onRecorded={(item) => {
        switchView(true)
        setSearch(item.plate_number)
        setSelected(vehicleKey(item))
      }} />}
      <LoadNotice pending={listQuery.isPending} error={listQuery.error} retry={() => void listQuery.refetch()} />
      {parked && query.isError && <LoadNotice pending={false} error={query.error} retry={() => void query.refetch()} />}
      {!parked && data && !activeGate && <div className="card queue-empty">No exit gates are available for this account.</div>}
      {((parked && parkedQuery.data) || (!parked && data && activeGate)) && (
        <div className={`exit-workspace${vehicle ? ' has-vehicle' : ''}`}>
          <section className="card exit-queue" aria-label={parked ? 'Parked vehicles' : 'Exit queue'}>
            <div className="exit-queue-head">
              <h2 ref={listHeading} tabIndex={-1}>{parked ? 'Parked vehicles' : 'Exit queue'} <span className="muted">{parked ? parkedQuery.data?.total : vehicles.length}</span></h2>
              {!parked && (gateChoices.length > 1 ? <GateSelect label="Filter by gate" value={activeGate} onChange={(next) => { setGate(next); setSelected(null) }} gates={gateChoices} /> : <span className="muted">{gateChoices[0]?.name}</span>)}
            </div>
            {vehicles.length ? <ul className="exit-queue-list">{vehicles.map((item) => {
              const key = vehicleKey(item)
              return <li key={key}><button type="button" aria-pressed={selected === key} onClick={() => setSelected(key)}><span><strong className="plate-text">{item.plate_number}</strong><small className="workflow-meta">{parked ? item.entry_passage_name : item.detected_exit_gate_name || item.exit_passage_name || 'Gate unassigned'}</small></span><StatusPill status={item.status} /><Icon name="chevron" size={14} /></button></li>
            })}</ul> : <p className="queue-empty muted">{search ? 'No plates match your search.' : parked ? 'No vehicles currently parked.' : 'No vehicles waiting at exit.'}</p>}
            {parked && parkedQuery.data && parkedQuery.data.total > parkedQuery.data.per_page && <Pager page={page} total={parkedQuery.data.total} perPage={parkedQuery.data.per_page} onPage={(next) => { setPage(next); setSelected(null) }} />}
          </section>
          {vehicle ? (
            <section className="card exit-vehicle" key={activeKey} aria-labelledby="exit-vehicle-title">
              <button type="button" className="btn secondary exit-back" onClick={() => setSelected(null)}>‹ Back to list</button>
              <header className="exit-vehicle-head"><div><h2 id="exit-vehicle-title" ref={vehicleHeading} tabIndex={-1}>{vehicle.plate_number}</h2><span className="muted">{vehicle.detected_exit_gate_name || vehicle.exit_passage_name || vehicle.entry_passage_name}</span></div><StatusPill status={vehicle.status} /></header>
              {vehicle.status === 'unmatched' ? <p className="workflow-warning">No active visit was found for this plate. Verify the plate before requesting payment.</p> : (
                <Facts items={[[vehicle.status === 'parked' && parked ? 'Entered' : 'Amount', vehicle.status === 'parked' && parked ? formatStamp(vehicle.entered_at) : vehicle.preview_amount_formatted || vehicle.amount_formatted], ['Duration', vehicle.duration_label], ['Entry gate', vehicle.entry_passage_name]]} />
              )}
              {canStart && <StartExit session={vehicle} gates={gates} preferred={vehicle.default_exit_passage_id || vehicle.suggested_exit_passage_id || activeGate} onStarted={(nextGate) => {
                setGate(nextGate)
                setParams({})
                setSearch('')
              }} />}
              {data?.canPay && vehicle.can_pay && <ExitPayment vehicle={vehicle} data={data} />}
              {vehicle.status === 'unmatched' && <button type="button" className="btn secondary" onClick={() => { switchView(true); setSearch(vehicle.plate_number) }}>Find parked vehicle</button>}
              <BarrierOutcome vehicle={vehicle} canRetry={!!canRetry} />
              <div className="exit-records">
                {vehicle.id && <Link className="panel-link" to={`${sessionPath}/${vehicle.id}`}>View visit <Icon name="arrow" size={15} /></Link>}
                {vehicle.has_snapshot && vehicle.snapshot_event_id && <details className="exit-snapshot"><summary>Camera snapshot</summary><img loading="lazy" alt={`Camera capture for ${vehicle.plate_number}`} src={`/api/admin/anpr-captures/${vehicle.snapshot_event_id}/snapshot`} /></details>}
              </div>
            </section>
          ) : selectedId && !current ? <LoadNotice pending={detail.isPending} error={detail.error} retry={() => void detail.refetch()} /> : <div className="card exit-blank queue-empty"><span className="desk-empty-icon"><Icon name={parked ? 'car' : 'scan'} size={25} /></span><p>{parked ? 'Select a parked vehicle to review its visit.' : vehicles.length ? 'Select a vehicle to review its exit.' : 'Exit camera reads will appear here.'}</p></div>}
        </div>
      )}
    </Shell>
  )
}
