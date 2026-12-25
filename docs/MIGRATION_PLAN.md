# Meskel Square Parking — FastAPI + React migration plan

Laravel source of truth (read only): `C:\Users\user\Herd\parking-demo`

Behavioral source of truth, in this order:

1. Pest tests in `parking-demo/tests`
2. Laravel services, controllers, models, routes, form requests
3. Vue pages in `resources/js/pages`
4. `config/parking.php`, `config/permission_catalog.php`, `.env.example`
5. `HOW_IT_WORKS.md` last — it is stale on kiosk auth, fee locking, and whether payment auto-opens the barrier

## A. Architecture

```
parking-fastapi/
  backend/     FastAPI + SQLAlchemy 2 + Alembic
  frontend/    React + Vite + TypeScript
  workers/     Python site processes
  docs/
```

- Staff auth: HttpOnly cookie session + CSRF
- Public driver pay: `public_token`
- Device APIs: Bearer `ANPR_INGEST_TOKEN` / `GATE_AGENT_TOKEN`
- Money: integer cents, currency ETB
- Store UTC, display `Africa/Addis_Ababa`
- ANPR JPEGs on local disk in development
- Polling only, no websockets
- Gate modes: `mock` | `live` | `agent`
- Cloud never talks to the barrier LAN

### Env mapping

Keep Laravel names where they still apply:

- `APP_NAME`, `PUBLIC_APP_URL` (replaces `APP_URL` for pay QR links)
- `DATABASE_URL`
- `SECRET_KEY`
- `TELEBIRR_*`
- `GATE_MODE`, `GATE_BASE_URL`, `GATE_*`, `GATE_AGENT_TOKEN`, `GATE_AGENT_CLOUD_URL`, `GATE_AGENT_POLL_SECONDS`
- `ANPR_ENABLED`, `ANPR_CAMERA_*`, `ANPR_INGEST_TOKEN`, `ANPR_FORWARD_URL`, `ANPR_DEDUPE_SECONDS`
- `PARKING_HOURLY_RATE_CENTS`, `PARKING_MINIMUM_CENTS`, `PARKING_CURRENCY`, `PARKING_TIMEZONE`
- `ADMIN_NAME`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `STAFF_SEED_PASSWORD`
- `TELEBIRR_MOCK=true` for local/dev/tests

Dropped: `CHAPA_*`

## B. Domain model

Recreate:

- `users` — name, email, password, is_active, must_change_password, primary_role_id
- `roles` — name, is_system
- `permissions` — catalog names only
- `role_permissions`, `user_roles`, `user_permissions`
- `permission_denials`
- `gate_passage_user`
- `parking_sessions` with visit/payment/gate actor columns
- `parking_rates`, `parking_rate_histories`
- `payment_methods`
- `subscription_plans`, `vehicle_subscriptions`
- `anpr_events`, `anpr_cameras`
- `gate_open_commands` (nullable session, action, passage)
- `activity_logs` (+ ip_address)
- `passage_auto_open` — DB flags per passage, default off
- `auth_sessions`, `password_reset_tokens`

Skip Laravel `jobs`, `cache`, `sessions`, 2FA columns.

Partial unique index: one `parked` session per plate.

## C. Session state machine

`parked` → `pending_payment` → `paid` → `gate_opened` | `gate_failed`

- Void only from `pending_payment`
- `expired` may appear on old demo rows; no expiry job
- Entry is free
- Duplicate parked plate is rejected
- Fee = `max(minimum, ceil(max(1, minutes) / 60) * hourly)`
- Pending fee refreshes on kiosk/pay/poll/checkout from frozen times and current rate
- Paid amount stays locked
- Payment does not always open the exit barrier

## D. API inventory

### Public driver

- `GET /pay/{token}` JSON for the React pay page
- `POST /pay/{token}/checkout`
- `GET /pay/{token}/return`
- `GET /pay/{token}/success`
- `GET /pay/{token}/poll`
- `POST /pay/{token}/retry-gate`
- `POST /telebirr/notify`

### Staff

- Auth: login, logout, forgot/reset, forced password change, profile, security
- `GET /api/me`
- Admin JSON equivalents of current Inertia props/actions under `/api/admin/...`
- Kiosk: `GET /api/kiosk?gate=`

### Device

- `POST /api/anpr/events`
- `POST /api/anpr/events/{id}/snapshot`
- `GET /api/gate-agent/next`
- `POST /api/gate-agent/commands/{id}/ack`

SPA routes stay aligned with current staff/driver paths.

## E. Page inventory

Booth: `/`, `/pay/{token}`, `/pay/{token}/success` — Amharic  
Auth: `/login`, `/forgot-password`, `/reset-password/{token}`, `/password/change` — English  
Settings: `/settings/profile`, `/settings/security`  
Admin: dashboard, parked vehicles, exit desk, recent entries, parking sessions list/show, subscriptions, plans, payments, ANPR captures, rates, barrier control, settings, operators, users, access, roles, reports, audit

## F. Execution order

0. This plan
1. Scaffold + domain core
2. Auth, RBAC, users, roles, operators
3. Entry, sessions, parked, recent, dashboard
4. Exit desk and start exit
5. Payments
6. Kiosk
7. Gates and agent API
8. ANPR and settings
9. Subscriptions, rates, reports, audit
10. Python workers
11. Parity

## G. Risks

- Telebirr RSA sign/verify and amount/currency/reference checks
- Idempotent fulfillment under notify/return/poll retries
- Operator booth scoping
- Pending fee refresh vs paid lock
- Agent ack before `gate_opened`
- Authenticated snapshots
- LAN vs cloud worker split

## H. Drop list

Chapa, 2FA/passkeys, Inertia/Wayfinder/SSR, public registration, demo simulate helper, 42-visit demo seeder, old URL aliases, qrserver images, new product features.

## Stale doc warnings

- Kiosk `/` requires staff `sessions.view`
- Auto-open is per passage and defaults off
- Pending fees can change when rates change and kiosk/pay refreshes
