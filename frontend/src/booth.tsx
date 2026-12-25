import { useRef, useState, type ReactNode } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api, type ParkingSession } from './api'
import { am } from './am'
import { QrCode } from './QrCode'
import { Icon } from './icons'
import { useMe } from './layout'
import { ThemeToggle } from './theme'

const themeLabels = { light: 'ወደ ብርሃን ገጽታ ቀይር', dark: 'ወደ ጨለማ ገጽታ ቀይር' }

type KioskSession = ParkingSession & {
  match_status?: string
  duration_label?: string | null
  currency?: string
  is_subscriber?: boolean
}

type KioskData = {
  current: KioskSession | null
  unpaidQueue: KioskSession[]
  telebirrAvailable: boolean
  cashAvailable: boolean
  exitGates: { id: string; name: string }[]
  selectedGate: string | null
  selectedGateName: string | null
}

function KioskPayment({ session, telebirr, cash }: { session: KioskSession; telebirr: boolean; cash: boolean }) {
  const [selected, setSelected] = useState<'telebirr' | 'cash' | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [failedCode, setFailedCode] = useState<string | null>(null)
  const method = selected === 'cash' && cash ? 'cash' : telebirr ? 'telebirr' : cash ? 'cash' : null
  const code = session.receive_code || session.pay_url
  return (
    <div className="kiosk-payment">
      {telebirr && cash && <div className="row kiosk-methods" aria-label={am.paymentMethod}>
        <button type="button" className={method === 'telebirr' ? 'btn' : 'btn secondary'} aria-pressed={method === 'telebirr'} onClick={() => setSelected('telebirr')}>{am.telebirr}</button>
        <button type="button" className={method === 'cash' ? 'btn' : 'btn secondary'} aria-pressed={method === 'cash'} onClick={() => setSelected('cash')}>{am.cash}</button>
      </div>}
      {method === 'cash' && <div className="kiosk-instruction" role="status">
        <p>{confirmed ? am.cashConfirmedBooth : am.payCashBooth}</p>
        {!confirmed && <button type="button" className="btn" onClick={() => setConfirmed(true)}>{am.confirmCash}</button>}
      </div>}
      {method === 'telebirr' && <div className="kiosk-instruction">
        {code && failedCode !== code ? <><p>{session.receive_code ? am.scanInTelebirr : am.scanToPay}</p><QrCode value={code} size={280} alt={am.scanToPay} onError={() => setFailedCode(code)} /></> : (
          <><p role="status">{failedCode === code && code ? am.seeBoothStaff : am.preparingQr}</p>{failedCode === code && code && <button type="button" className="btn secondary" onClick={() => setFailedCode(null)}>{am.retry}</button>}</>
        )}
        {session.public_token && <Link className="panel-link" to={`/pay/${session.public_token}`}>{am.openPayHere}</Link>}
      </div>}
      {!method && <p className="kiosk-instruction">{am.seeBoothStaff}</p>}
    </div>
  )
}

const dismissalKey = 'kiosk:dismissed-paid-token'

function readDismissal() {
  try { return sessionStorage.getItem(dismissalKey) } catch { return null }
}

export function KioskPage() {
  const me = useMe()
  const [params, setParams] = useSearchParams()
  const gate = params.get('gate') ?? ''
  const query = useQuery({
    queryKey: ['kiosk', gate],
    queryFn: () => api<KioskData>(`/api/kiosk${gate ? `?gate=${encodeURIComponent(gate)}` : ''}`),
    placeholderData: (previous) => previous,
    refetchInterval: 2500,
  })
  const [past, setPast] = useState<{ gate: string | null; token: string } | null>(null)
  const [dismissed, setDismissed] = useState(readDismissal)
  const operator = useRef<HTMLDetailsElement>(null)
  const operatorToggle = useRef<HTMLElement>(null)
  const data = query.isPlaceholderData ? undefined : query.data
  const exitGates = query.data?.exitGates ?? []
  const selectedGate = query.isPlaceholderData ? gate : data?.selectedGate
  const queued = past && data?.selectedGate === past.gate ? data.unpaidQueue.find(({ public_token }) => public_token === past.token) : undefined
  if (past && data && !queued) setPast(null)
  const current = data?.current
  const session = queued ?? (current?.status === 'paid' && current.public_token && current.public_token === dismissed ? null : current)
  const unmatched = session?.match_status === 'unmatched' || session?.status === 'unmatched'
  const opened = session?.status === 'gate_opened' || Boolean(session?.gate_opened_at)
  const payable = session?.status === 'pending_payment' && !unmatched
  const settled = !unmatched && (session?.status === 'paid' || session?.status === 'gate_opened' || session?.status === 'gate_failed')
  const canDismiss = session?.status === 'paid' && Boolean(session.public_token)
  const changeGate = (next: string) => {
    setPast(null)
    setParams({ gate: next })
  }

  function dismissPaid() {
    if (!session?.public_token) return
    setDismissed(session.public_token)
    try { sessionStorage.setItem(dismissalKey, session.public_token) } catch { /* Keep the current dismissal in memory. */ }
  }

  return (
    <div className="kiosk" lang="am">
      <header className="kiosk-header">
        <div className="kiosk-brand"><span className="brand-mark"><Icon name="parking" size={23} /></span><div><h1>{am.kioskTitle}</h1><p>{am.brand}</p></div></div>
        <div className="row kiosk-header-actions">
          {data?.selectedGateName && <span className="kiosk-gate"><Icon name="door" size={18} /><span lang="en">{data.selectedGateName}</span></span>}
          <details className="kiosk-operator" ref={operator}>
            <summary className="btn secondary" ref={operatorToggle}><Icon name="settings" size={17} /><span>{am.operatorControls}</span></summary>
            <div className="card kiosk-operator-panel">
              {exitGates.length > 0 && <fieldset className="kiosk-gate-picker">
                <legend>{am.gateMode}</legend>
                <div className="kiosk-gate-options">
                  {exitGates.map(({ id, name }) => (
                    <label key={id}>
                      <input type="radio" name="kiosk-exit-gate" value={id} checked={selectedGate === id} onChange={() => changeGate(id)} />
                      <span lang="en">{name}</span>
                    </label>
                  ))}
                </div>
              </fieldset>}
              <div>
                <h2>{am.unpaidQueue}</h2>
                {data?.unpaidQueue.length ? <ul className="kiosk-queue">{data.unpaidQueue.map((item) => item.public_token && (
                  <li key={item.public_token}><button type="button" className="queue-item" aria-pressed={queued?.public_token === item.public_token} onClick={() => {
                    if (!item.public_token) return
                    setPast({ gate: data.selectedGate, token: item.public_token })
                    if (operator.current) operator.current.open = false
                    operatorToggle.current?.focus()
                  }}><strong>{item.plate_number}</strong><span>{item.amount_formatted}</span></button></li>
                ))}</ul> : <p className="muted workflow-copy">{am.waitingForPayment}</p>}
              </div>
              <div className="kiosk-staff-links">
                {me.data?.user?.can['sessions.view'] && <Link to="/admin/parking-desk" className="panel-link">{am.parkingDesk} <Icon name="arrow" size={15} /></Link>}
                {me.data?.user?.can['dashboard.view'] && <Link to="/admin" className="panel-link">{am.dashboard} <Icon name="arrow" size={15} /></Link>}
              </div>
            </div>
          </details>
          <ThemeToggle labels={themeLabels} />
        </div>
      </header>
      <main className="kiosk-main">
        {queued && <div className="kiosk-review"><span>{am.showingPastUnpaid}</span><button type="button" className="btn secondary" onClick={() => setPast(null)}>{am.showLatest}</button></div>}
        {query.isError && <section className="card kiosk-notice kiosk-warning" role="status"><p><Icon name="warning" size={22} />{am.displayUnavailable}</p><button type="button" className="btn secondary" onClick={() => void query.refetch()}>{am.retry}</button></section>}
        {!query.isError && !session && (
          <section className="kiosk-waiting" aria-live="polite">
            <div className="kiosk-waiting-copy">
              <h2>{data ? am.waitingForPayment : am.loading}</h2>
              {data && <p>{am.waitingHint}</p>}
            </div>
            <div className="kiosk-scan-art" aria-hidden="true"><span><Icon name="scan" size={74} /></span></div>
          </section>
        )}
        {!query.isError && session && (
          <section className={`card kiosk-visit${payable ? ' awaiting-payment' : ''}`}>
            <div className="kiosk-identity">
              <span>{am.plate}</span>
              <h2 className="plate" dir="ltr">{session.plate_number}</h2>
              {(payable || settled) && session.amount_formatted && <div className="kiosk-amount"><span>{settled ? am.paid : am.amountDue}</span><strong>{session.amount_formatted}</strong></div>}
            </div>
            {unmatched && <div className="kiosk-state kiosk-warning" role="status"><Icon name="warning" size={26} /><h3>{am.noEntryRecorded}</h3><p>{am.seeBoothStaff}</p></div>}
            {payable && <KioskPayment key={`${session.public_token ?? session.plate_number}-${data?.selectedGate}`} session={session} telebirr={!!data?.telebirrAvailable} cash={!!data?.cashAvailable} />}
            {settled && <div className={`kiosk-state ${session.status === 'gate_failed' ? 'kiosk-warning' : 'kiosk-success'}`} role="status"><Icon name={session.status === 'gate_failed' ? 'warning' : 'check'} size={26} /><h3>{opened ? am.barrierOpen : am.paymentConfirmed}</h3>{!opened && <p>{session.status === 'gate_failed' ? am.seeBoothStaff : am.waitForBarrier}</p>}{canDismiss && <button type="button" className="btn secondary" onClick={dismissPaid}>{am.closePaymentSuccess}</button>}</div>}
            {!unmatched && !settled && !payable && <div className="kiosk-state" role="status"><p>{am.seeBoothStaff}</p></div>}
          </section>
        )}
      </main>
    </div>
  )
}
function DriverFrame({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="driver-page" lang="am">
      <header className="driver-header">
        <div className="kiosk-brand"><span className="brand-mark"><Icon name="parking" size={22} /></span><span>{am.brand}</span></div>
        <ThemeToggle labels={themeLabels} />
      </header>
      <section className="card driver-card">
        <h1>{title}</h1>
        {children}
      </section>
    </main>
  )
}

function DriverVisit({ session, amountLabel }: { session: KioskSession; amountLabel?: string }) {
  return (
    <div className="kiosk-identity driver-visit">
      <div><span>{am.plate}</span><h2 className="plate" dir="ltr">{session.plate_number}</h2></div>
      {amountLabel && session.amount_formatted && <div className="kiosk-amount"><span>{amountLabel}</span><strong>{session.amount_formatted}</strong></div>}
    </div>
  )
}

function DriverUnavailable({ retry }: { retry: () => void }) {
  return <div className="kiosk-state kiosk-warning" role="alert"><Icon name="warning" size={24} /><p>{am.displayUnavailable}</p><button type="button" className="btn secondary" onClick={retry}>{am.retry}</button></div>
}

type PaymentInfo = { session: KioskSession; telebirrAvailable: boolean; cashAvailable: boolean }

function DriverCheckout({ token, data }: { token: string; data: PaymentInfo }) {
  const [selected, setSelected] = useState<'cash' | 'telebirr' | null>(null)
  const [cashConfirmed, setCashConfirmed] = useState(false)
  const { session, telebirrAvailable: telebirr, cashAvailable: cash } = data
  const method = selected === 'cash' && cash ? 'cash' : telebirr ? 'telebirr' : cash ? 'cash' : null
  const checkout = useMutation({
    mutationFn: async () => {
      const result = await api<{ checkout_url: string | null }>(`/api/pay/${token}/checkout`, { method: 'POST' })
      if (!result.checkout_url) throw new Error('Checkout link unavailable.')
      window.location.assign(result.checkout_url)
    },
  })
  const pending = session.status === 'pending_payment'
  const settled = ['paid', 'gate_opened', 'gate_failed'].includes(session.status)
  return (
    <>
      <DriverVisit session={session} amountLabel={pending ? am.amountDue : settled ? am.paid : undefined} />
      {(session.exit_passage_name || session.duration_label) && <p className="muted workflow-copy">{[session.exit_passage_name, session.duration_label && `${am.duration} ${session.duration_label}`].filter(Boolean).join(' · ')}</p>}
      {pending && !session.is_subscriber && (
        <div className="driver-payment">
          {telebirr && cash && <div className="row" aria-label={am.paymentMethod}>
            <button type="button" className={method === 'telebirr' ? 'btn' : 'btn secondary'} aria-pressed={method === 'telebirr'} disabled={checkout.isPending} onClick={() => setSelected('telebirr')}>{am.telebirr}</button>
            <button type="button" className={method === 'cash' ? 'btn' : 'btn secondary'} aria-pressed={method === 'cash'} disabled={checkout.isPending} onClick={() => { checkout.reset(); setSelected('cash') }}>{am.cash}</button>
          </div>}
          {method === 'telebirr' && <button type="button" className="btn" disabled={checkout.isPending} onClick={() => checkout.mutate()}>{checkout.isPending ? am.redirectingTelebirr : am.payWithTelebirr} <Icon name="arrow" size={17} /></button>}
          {checkout.isError && <p className="error workflow-copy" role="alert">{am.displayUnavailable}</p>}
          {method === 'cash' && (
            <div className="driver-note" role="status"><p>{cashConfirmed ? am.cashConfirmedBooth : am.payCashBooth}</p>{!cashConfirmed && <button type="button" className="btn" onClick={() => setCashConfirmed(true)}>{am.confirmCash}</button>}</div>
          )}
          {!method && <p className="driver-note">{am.seeBoothStaff}</p>}
        </div>
      )}
      {pending && session.is_subscriber && <p className="driver-note">{am.waitForBarrier}</p>}
      {settled && <div><Link className="btn" to={`/pay/${token}/success`}>{am.viewExitStatus} <Icon name="arrow" size={17} /></Link></div>}
      {!pending && !settled && <p className="driver-note">{am.seeBoothStaff}</p>}
    </>
  )
}

export function PayPage() {
  const { token = '' } = useParams()
  const me = useMe()
  const query = useQuery({ queryKey: ['pay', token], queryFn: () => api<PaymentInfo>(`/api/pay/${token}`), refetchInterval: 2500 })
  return (
    <DriverFrame title={am.payTitle}>
      {query.isPending && <p className="muted workflow-copy" role="status">{am.loading}</p>}
      {query.isError && <DriverUnavailable retry={() => void query.refetch()} />}
      {!query.isError && query.data?.session && <DriverCheckout key={token} token={token} data={query.data} />}
      {me.data?.user && <Link className="panel-link driver-back" to="/">{am.backToKiosk}</Link>}
    </DriverFrame>
  )
}

export function SuccessPage() {
  const { token = '' } = useParams()
  const query = useQuery({ queryKey: ['success', token], queryFn: () => api<{ session: KioskSession }>(`/api/pay/${token}/success`), refetchInterval: 2000 })
  const retry = useMutation({ mutationFn: () => api(`/api/pay/${token}/retry-gate`, { method: 'POST' }), onSuccess: () => query.refetch() })
  const session = query.data?.session
  const opened = session?.status === 'gate_opened'
  const failed = session?.status === 'gate_failed'
  const paid = session?.status === 'paid'
  const waiting = session?.status === 'pending_payment'
  const title = opened ? am.successClear : paid || failed ? am.paymentConfirmed : waiting ? am.successConfirming : am.viewExitStatus

  return (
    <DriverFrame title={title}>
      {query.isPending && <p className="muted workflow-copy" role="status">{am.loading}</p>}
      {query.isError && <DriverUnavailable retry={() => void query.refetch()} />}
      {!query.isError && session && (
        <>
          <DriverVisit session={session} amountLabel={paid || opened || failed ? am.paid : waiting ? am.amountDue : undefined} />
          <div className={`kiosk-state ${opened ? 'kiosk-success' : failed ? 'kiosk-warning' : 'driver-note'}`} role="status">
            <Icon name={opened ? 'check' : failed ? 'warning' : 'clock'} size={23} />
            <p>{opened ? am.barrierOpen : paid ? am.waitForBarrier : waiting ? am.successConfirming : am.seeBoothStaff}</p>
          </div>
          {failed && <button type="button" className="btn" disabled={retry.isPending} onClick={() => retry.mutate()}>{retry.isPending ? am.retrying : am.retryBarrier}</button>}
          {retry.isError && failed && <p className="error workflow-copy" role="alert">{am.displayUnavailable}</p>}
          {waiting && <Link className="btn secondary" to={`/pay/${token}`}>{am.payTitle}</Link>}
        </>
      )}
      <Link className="panel-link driver-back" to="/">{am.backToKiosk}</Link>
    </DriverFrame>
  )
}
