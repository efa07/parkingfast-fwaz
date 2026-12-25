# Site workers

Run these on the parking LAN PC. Load values from `../.env`.

```powershell
python workers/gate_agent.py
python workers/anpr_listen.py
python workers/anpr_listen.py --forward $env:ANPR_FORWARD_URL
python workers/site_check.py
```

`anpr_listen.py` attaches to each saved Dahua camera with digest auth, posts plates to `/api/anpr/events`, and uploads snapshots. Do not expose `gateControl` on the public internet.
