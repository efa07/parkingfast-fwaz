# Cutover notes

## Current status

FastAPI + React rewrite of Meskel Square Parking. Laravel in `parking-demo` remains the production spec until the site is switched over.

Implemented for local use:

- Staff cookie session + CSRF, forgot/reset password, forced password change
- Booth kiosk with local QR, Telebirr/cash toggle, unpaid queue, unmatched plate, paid dismiss
- Pay cash-at-booth confirm and success retry on gate failure
- Admin dashboard greeting, exit queue, cash/Telebirr split
- Sessions search/tabs, recent date filter, session history and captures
- Exit desk Telebirr QR, unmatched plates, snapshots, gate tabs, Pay panel, exit-gate select, cash confirm
- Kiosk defaults to the latest exit payment gate and keeps unassigned pending cars on the fallback gate
- Payments rename, plan edit, reports by method and pass revenue, ANPR lane filter, audit subject/summary
- Camera stills on settings and barrier control
- Session dossier fields, sessions status filter and open labels, subscriptions extra columns, list pagination
- Profile and security settings copy
- Dahua digest listener in `workers/anpr_listen.py`
- Alembic as the schema source; existing SQLite files are stamped to head on startup

## Run locally

- API: `http://localhost:8001`
- UI: `http://localhost:5173`
- Login: `admin@parking.com` / `password`
- ANPR listener: `python workers/anpr_listen.py`

## Dropped on purpose

- Chapa
- 2FA / passkeys
- Inertia / Wayfinder
- Demo simulate helper and 42-visit demo seeder

## Env

Set a unique `SECRET_KEY` of at least 32 bytes for `APP_ENV=production`. Set `FRONTEND_ORIGIN` to the browser's deployed origin. The loopback development origins are enabled for local, development, and test environments.

Password reset delivery uses SMTP over TLS. Configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, and credentials if the relay requires them. Use `SMTP_TLS_MODE=implicit` for implicit TLS or `starttls` to upgrade the SMTP connection. Reset links use `PUBLIC_APP_URL` and expire after `PASSWORD_RESET_MINUTES`. The token stays in the browser URL fragment until the form sends it to the API. An empty `SMTP_HOST` disables delivery.

Run `python -m alembic upgrade head` from `backend/` before starting multiple API workers on an existing deployment. For a legacy database without Alembic history, initialize it once through the app's existing startup or seed command so it can stamp the original schema before applying newer revisions. Login and reset rate limits are per worker. Use a shared limit at the reverse proxy for multi-worker deployments.

Live Telebirr uses system DNS and HTTPX certificate verification. If your deployment requires a private CA, configure `SSL_CERT_FILE` with the trusted CA bundle before enabling live payment traffic.

See `.env.example`. Keep `GATE_MODE=mock` until the site PC and LAN are ready. Point `ANPR_FORWARD_URL` and `GATE_AGENT_CLOUD_URL` at this rewrite only after cutover; they currently match the Laravel cloud values copied from the old app.
