const API = ''

function csrfToken(): string {
  const match = document.cookie.match(/(?:^|; )parking_csrf=([^;]+)/)
  return match ? decodeURIComponent(match[1]) : ''
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (!(options.body instanceof FormData) && !headers.has('Content-Type') && options.body) {
    headers.set('Content-Type', 'application/json')
  }
  const method = (options.method || 'GET').toUpperCase()
  if (!['GET', 'HEAD'].includes(method)) {
    headers.set('X-CSRF-Token', csrfToken())
  }
  const response = await fetch(`${API}${path}`, {
    ...options,
    headers,
    credentials: 'include',
  })
  const text = await response.text()
  const data = text ? JSON.parse(text) : {}
  if (!response.ok) {
    throw new Error(data.message || 'Request failed')
  }
  return data as T
}

export type User = {
  id: number
  name: string
  email: string
  must_change_password: boolean
  is_active?: boolean
  roles: string[]
  primary_role?: string | null
  can: Record<string, boolean>
  passages: string[]
}

export type ParkingSession = {
  id: number | null
  public_token: string | null
  plate_number: string
  status: string
  match_status?: string
  amount_cents: number | null
  amount_formatted: string | null
  entered_at: string | null
  exited_at: string | null
  duration_minutes: number | null
  duration_label?: string | null
  pay_url: string | null
  receive_code: string | null
  exit_passage_id: string | null
  exit_passage_name: string | null
  entry_passage_name: string | null
  payment_method?: string | null
  payment_method_name?: string | null
  cash_note?: string | null
  merchant_reference?: string | null
  prepay_id?: string | null
  paid_at?: string | null
  currency?: string
  is_subscriber?: boolean
  preview_amount_formatted?: string | null
  can_start_exit?: boolean
  can_collect_cash?: boolean
  can_pay?: boolean
  suggested_exit_passage_id?: string | null
  default_exit_passage_id?: string | null
  group_passage_id?: string | null
  detected_exit_gate_name?: string | null
  exit_auto_open?: boolean
  has_snapshot?: boolean
  snapshot_event_id?: number | null
  captured_at?: string | null
  key?: string
  collected_by_name?: string | null
  entry_open_label?: string | null
  exit_open_label?: string | null
  entry_open_actor?: string | null
  exit_open_actor?: string | null
  entry_open_source?: string | null
  exit_open_source?: string | null
  entry_gate_opened_at?: string | null
  gate_opened_at?: string | null
  subscription_plan?: string | null
  subscription_holder?: string | null
  subscription_starts_at?: string | null
  subscription_ends_at?: string | null
}
