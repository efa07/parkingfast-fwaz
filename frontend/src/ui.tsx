import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { Icon } from './icons'
import { ThemeToggle } from './theme'

export function StatusPill({ status }: { status: string }) {
  return (
    <span className={`status-pill ${status}`}>
      <i />
      {status.replace(/_/g, ' ')}
    </span>
  )
}

export function PageHeader({ kicker, title, description, actions }: { kicker?: string; title: string; description?: string; actions?: ReactNode }) {
  return (
    <div className="page-header">
      <div>
        {kicker && <p className="page-kicker">{kicker}</p>}
        <h1>{title}</h1>
        {description && <p className="muted">{description}</p>}
      </div>
      {actions}
    </div>
  )
}

export function AuthShell({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <main className="auth">
      <ThemeToggle />
      <div className="auth-wrap">
        <div className="auth-brand">
          <span className="brand-mark"><Icon name="parking" size={22} /></span>
          <span>Meskel Square Parking</span>
        </div>
        <div className="card auth-card">
          <h1>{title}</h1>
          {description && <p className="auth-description muted">{description}</p>}
          {children}
        </div>
      </div>
    </main>
  )
}

export function SaveForm({ children, label, busyLabel = 'Saving…', resetOnSuccess, submit }: {
  children: ReactNode
  label: string
  busyLabel?: string
  resetOnSuccess?: boolean
  submit: (data: FormData) => Promise<string | void>
}) {
  const inFlight = useRef(false)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  return (
    <form className="managed-form" onSubmit={async (event) => {
      event.preventDefault()
      if (inFlight.current) return
      const form = event.currentTarget
      const data = new FormData(form)
      inFlight.current = true
      setPending(true)
      setError('')
      setMessage('')
      try {
        const result = await submit(data)
        if (resetOnSuccess) form.reset()
        setMessage(result ?? '')
      } catch (problem) {
        setError(problem instanceof Error ? problem.message : 'Could not complete the request.')
      } finally {
        inFlight.current = false
        setPending(false)
      }
    }}>
      <fieldset className="grid dialog-fields" disabled={pending}>{children}</fieldset>
      {error && <p className="error" role="alert">{error}</p>}
      {message && <p className="form-success" role="status">{message}</p>}
      <div className="managed-form-actions"><button className="btn" disabled={pending}>{pending ? busyLabel : label}</button></div>
    </form>
  )
}

export function DataTable({
  head,
  children,
  empty,
  emptyMessage = 'No records found.',
  colSpan = 12,
  footer,
}: {
  head: ReactNode
  children: ReactNode
  empty?: boolean
  emptyMessage?: string
  colSpan?: number
  footer?: ReactNode
}) {
  return (
    <div className="data-table card">
      <div className="table-scroll">
        <table>
          <thead>{head}</thead>
          <tbody>
            {children}
            {empty && (
              <tr>
                <td className="table-empty" colSpan={colSpan}>{emptyMessage}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {footer}
    </div>
  )
}

type SelectOption = { value: string; label: string }

function SearchSelect({
  value,
  onSelect,
  options,
  placeholder,
  name,
  multiple,
}: {
  value: string[]
  onSelect: (value: string) => void
  options: SelectOption[]
  placeholder: string
  name?: string
  multiple?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const id = useId()
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLUListElement>(null)
  const selected = options.filter((option) => value.includes(option.value))
  const label = selected.length > 2 ? `${selected.length} selected` : selected.map((item) => item.label).join(', ')
  const term = query.trim().toLowerCase()
  const filtered = options.filter((option) => option.label.toLowerCase().includes(term) || option.value.toLowerCase().includes(term))

  useEffect(() => {
    if (!open) return
    search.current?.focus()
    function onPointer(event: PointerEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', onPointer)
    return () => document.removeEventListener('pointerdown', onPointer)
  }, [open])

  function closeAndFocus() {
    setOpen(false)
    trigger.current?.focus()
  }

  function toggle() {
    setQuery('')
    setOpen((current) => !current)
  }

  function onKeys(event: KeyboardEvent<HTMLDivElement>) {
    if (open && event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      closeAndFocus()
      return
    }
    if (event.key === 'Enter' && open && event.target === search.current) {
      event.preventDefault()
      list.current?.querySelector('button')?.click()
      return
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    event.preventDefault()
    if (!open) {
      toggle()
      return
    }
    const buttons = Array.from(list.current?.querySelectorAll('button') ?? [])
    const index = buttons.findIndex((button) => button === event.target)
    if (event.key === 'ArrowDown') {
      buttons[Math.min(index + 1, buttons.length - 1)]?.focus()
    } else if (index > 0) {
      buttons[index - 1]?.focus()
    } else if (index === 0) {
      search.current?.focus()
    } else {
      buttons.at(-1)?.focus()
    }
  }

  return (
    <div className="app-select" ref={root} onKeyDown={onKeys} onBlur={(event) => {
      if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false)
    }}>
      {name && <input type="hidden" name={name} value={value[0] ?? ''} />}
      <button type="button" className="app-select-trigger" ref={trigger} aria-expanded={open} aria-controls={id} aria-label={label && label !== placeholder ? `${placeholder}: ${label}` : placeholder} onClick={toggle}>
        <span className={label ? '' : 'muted'}>{label || placeholder}</span>
        <Icon name="down" size={16} />
      </button>
      <div className="app-select-panel" id={id} hidden={!open}>
        <input ref={search} value={query} onChange={(event) => setQuery(event.target.value)} aria-label="Search options" placeholder="Search…" />
        <ul ref={list}>
          {filtered.length === 0 && <li className="select-empty muted">No matches found.</li>}
          {filtered.map((option) => {
            const active = multiple && option.value === 'all' ? value.length === 0 : value.includes(option.value)
            return (
              <li key={option.value}>
                <button type="button" className={active ? 'active' : undefined} aria-pressed={active} onClick={() => {
                  onSelect(option.value)
                  if (!multiple) closeAndFocus()
                }}>
                  {option.label}{active && <Icon name="check" size={15} />}
                </button>
              </li>
            )
          })}
        </ul>
      </div>
    </div>
  )
}

export function AppSelect({
  value,
  onChange,
  options,
  placeholder = 'Select…',
  name,
}: {
  value: string
  onChange: (value: string) => void
  options: SelectOption[]
  placeholder?: string
  name?: string
}) {
  return <SearchSelect value={[value]} onSelect={onChange} options={options} placeholder={placeholder} name={name} />
}

export function AppMultiSelect({
  value,
  onChange,
  options,
  placeholder = 'Select…',
}: {
  value: string[]
  onChange: (value: string[]) => void
  options: SelectOption[]
  placeholder?: string
}) {
  function toggle(next: string) {
    if (next === 'all') {
      onChange([])
      return
    }
    onChange(value.includes(next) ? value.filter((item) => item !== next) : [...value, next])
  }
  return <SearchSelect value={value} onSelect={toggle} options={options} placeholder={placeholder} multiple />
}
export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = 'Confirm',
  confirmDisabled,
  wide,
  danger,
  children,
  onConfirm,
  onCancel,
}: {
  open: boolean
  title: string
  message?: string
  confirmLabel?: string
  confirmDisabled?: boolean
  wide?: boolean
  danger?: boolean
  children?: ReactNode
  onConfirm: (form: FormData) => void | Promise<void>
  onCancel: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const messageId = useId()
  const inFlight = useRef(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    const element = dialog.current
    if (open && !element?.open) element?.showModal()
    if (!open && element?.open) element.close()
  }, [open])

  function cancel() {
    if (inFlight.current) return
    setError('')
    dialog.current?.close()
    onCancel()
  }

  async function confirm(form: FormData) {
    if (inFlight.current || confirmDisabled) return
    inFlight.current = true
    setPending(true)
    setError('')
    try {
      await onConfirm(form)
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'Could not complete the action.')
    } finally {
      inFlight.current = false
      setPending(false)
    }
  }

  return (
    <dialog className={`card confirm-dialog${wide ? ' dialog-wide' : ''}`} ref={dialog} aria-labelledby={titleId} aria-describedby={message ? messageId : undefined} onCancel={(event) => { event.preventDefault(); cancel() }}>
      {open && <form className="grid" onSubmit={(event) => { event.preventDefault(); void confirm(new FormData(event.currentTarget)) }}>
        <h3 id={titleId}>{title}</h3>
        {message && <p className="muted" id={messageId}>{message}</p>}
        {children && <fieldset className="grid dialog-fields" disabled={pending}>{children}</fieldset>}
        {error && <p className="error" role="alert">{error}</p>}
        <div className="row">
          <button type="button" className="btn secondary" onClick={cancel} autoFocus disabled={pending}>Cancel</button>
          <button type="submit" className={danger ? 'btn danger' : 'btn'} disabled={pending || confirmDisabled}>{pending ? 'Working…' : confirmLabel}</button>
        </div>
      </form>}
    </dialog>
  )
}

export function TableIconButton({
  label,
  onClick,
  href,
  danger,
  children,
}: {
  label: string
  onClick?: () => void
  href?: string
  danger?: boolean
  children: ReactNode
}) {
  const className = `icon-btn${danger ? ' danger' : ''}`
  if (href) {
    return <Link className={className} to={href} aria-label={label} title={label}>{children}</Link>
  }
  return (
    <button type="button" className={className} onClick={onClick} aria-label={label} title={label}>
      {children}
    </button>
  )
}

export function IconEye() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  )
}

export function IconCash() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <rect x="3" y="6" width="18" height="12" rx="2" />
      <circle cx="12" cy="12" r="2" />
    </svg>
  )
}
