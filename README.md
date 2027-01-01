# Corridor

Corridor is an AI dispatcher for logistics: a simulated fleet, a tool-using agent whose write actions are proposals that a human approves, and evals that measure it. Built in public as a learning and portfolio project.

Docs: [`docs/`](docs/) — the design decisions in [`docs/decisions/`](docs/decisions/), what broke and how it was fixed in [`docs/journal.md`](docs/journal.md), and the definition of done in [`docs/milestones/M1.md`](docs/milestones/M1.md).

## Run it locally
Needs Docker, [uv](https://docs.astral.sh/uv/) and Node 22. PowerShell:

```powershell
cp .env.example .env
docker compose up -d --wait db

cd backend
uv run alembic upgrade head
uv run python -m app.world scenarios/us_east.yaml   # builds the world; run again to restart it
uv run uvicorn app.main:app --timeout-graceful-shutdown 1

# in a second terminal
cd frontend
npm install
npm run dev                                         # http://localhost:5173
```

The login page has two demo buttons (`DEMO_LOGIN=true` in `.env`). For a real account: `uv run python -m app.users NAME --role manager`. To let the agent answer, set `LLM_MODEL` and `LLM_API_KEY`.

`--timeout-graceful-shutdown 1` matters: an open map tab keeps a live stream open, and without it Ctrl+C waits for that tab forever.
