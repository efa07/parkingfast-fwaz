# Meskel Square Parking

FastAPI + React rewrite of the Laravel parking kiosk and staff admin.

Laravel source of truth remains in `C:\Users\user\Herd\parking-demo`.

## Local setup

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy ..\.env.example ..\.env
python -m app.seed
uvicorn app.main:app --reload --port 8001
```

```powershell
cd frontend
npm install
npm run dev
```

- API: http://localhost:8001
- UI: http://localhost:5173
- Local login: `admin@parking.com` / `password`

See `docs/CUTOVER.md` for remaining cutover notes. Keep `GATE_MODE=mock` until the site LAN is ready.

See `docs/MIGRATION_PLAN.md` for the rewrite rules.
# parkingfast-fwaz
# parkingfast-fwaz
