# Repository Guidelines

## Project Structure

Meskel Square Parking is a FastAPI and React rewrite of the Laravel kiosk and staff admin. Keep FastAPI routes in `backend/app/api/`, parking and payment logic in `backend/app/`, Alembic revisions in `backend/alembic/versions/`, and pytest tests in `backend/tests/`. The React and TypeScript UI lives in `frontend/src/`, with assets in `frontend/src/assets/` and `frontend/public/`. Gate and automatic number plate recognition (ANPR) processes live in `workers/`.

Consult `docs/MIGRATION_PLAN.md` for Laravel behavior parity and `docs/CUTOVER.md` for site rollout details.

## Local Development

- From the root, copy `.env.example` to `.env` if needed. Use `GATE_MODE=mock` and `TELEBIRR_MOCK=true` for local development. Keep credentials in the ignored `.env` file.
- In `backend/`, create a virtual environment with `python -m venv .venv`, activate it, and run `python -m pip install -r requirements.txt`. Run `python -m app.seed` to initialize the database and seed local staff.
- From `backend/`, run `uvicorn app.main:app --reload --port 8001` to start the API. Include an Alembic revision with schema changes.
- From `frontend/`, run `npm ci` to install locked dependencies and `npm run dev` to serve the UI on port 5173. Run `npm run lint` for Oxlint and `npm run build` to type-check and bundle the frontend.

## Coding Style

Use four spaces and `snake_case` for Python functions and modules. Use `PascalCase` for Python classes and React components. Match the existing two-space indentation, single quotes, and semicolon-free style in TypeScript. Keep monetary values in integer cents and store timestamps in UTC.

## Testing

From `backend/`, run `python -m pytest -q` or target a module such as `python -m pytest tests/test_domain.py`. Use `test_*.py` files and descriptive `test_*` functions. Reuse the `db` and `client` fixtures for in-memory SQLite and FastAPI request tests. For UI changes, run lint and build, then exercise the affected workflow locally.

## Commits and Pull Requests

Use short, imperative commit subjects. In pull requests, describe the behavior change and checks run, link any related issue, and attach screenshots for visible UI changes. Call out any migration, configuration, or site-worker steps reviewers need to reproduce the change.
