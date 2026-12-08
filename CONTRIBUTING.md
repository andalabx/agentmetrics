# Contributing to AgentMetrics

Thanks for your interest. Here's the short version of everything you need.

---

## Project layout

```
agentmetrics/
├── api/            FastAPI backend (Python)
├── dashboard/      Vite + React frontend
├── packages/
│   ├── python/     Python SDK (pip install agentmetrics)
│   ├── js/         JS/TS SDK (npm install agentmetrics)
│   └── integrations/  Per-framework wrappers (LangChain, CrewAI, …)
└── docker-compose.yml
```

---

## Run locally

**API**

```bash
cd api
pip install -e ".[postgres]"
uvicorn app.main:app --reload --port 8099
```

The server creates a SQLite database at `./agentmetrics.db` on first run and prints an SDK key to stdout.

**Dashboard**

```bash
pnpm install        # installs all workspace packages; regenerates pnpm-lock.yaml
cd dashboard
pnpm dev
```

Opens at `http://localhost:3099`. Vite proxies `/v1/` to the API automatically.

> **Note:** Always commit `pnpm-lock.yaml` after adding or upgrading dependencies.
> Run `pnpm install` from the repo root (not inside a package subdirectory) to keep
> the workspace lockfile in sync.

---

## Tests

```bash
cd api
pytest tests/ -v
```

Both SDKs report through OpenTelemetry by default, and keep their older built-in sender for when it is switched off (`AGENTMETRICS_OTEL=0`). Tests of the built-in sender set that variable, and the OpenTelemetry tests live in `tests/test_otel.py` (Python) and `src/otel.test.ts` (JavaScript). Run the SDK tests with `pytest` in `packages/python` and `pnpm exec vitest run` in `packages/js`.

CI audits the JavaScript SDK's runtime dependencies from `packages/js/package-lock.json`. After changing them, regenerate it: copy `package.json` without `devDependencies` into an empty folder and run `npm install --package-lock-only` there.

Every test carries one of three markers, added for you from what the test uses: `unit` (no database, server or network), `integration` (the database through the test client, or a migration) and `e2e` (needs a running server, with `AGENTMETRICS_TEST_URL` and `AGENTMETRICS_TEST_ADMIN_KEY` set). While you work, run just the fast ones:

```bash
pytest -m unit                      # seconds
pytest -m "not e2e"                 # what a pull request runs in CI
coverage run -m pytest && coverage report   # branch coverage (pip install coverage)
```

Type-check the tests with the annotation rules relaxed, because test parameters are pytest fixtures (CI runs the same line): `mypy --allow-untyped-defs --allow-incomplete-defs --allow-untyped-calls --allow-untyped-decorators --check-untyped-defs tests`.

The SDK (`packages/python`) and the shared package (`packages/shared/python`) support Python 3.9 and newer, so write `Optional[X]` or add `from __future__ import annotations` rather than a runtime `X | Y`; CI runs their tests on 3.9 and 3.12.

The same markers work in `packages/python`, `packages/shared/python` and `packages/integrations/hermes`, and CI runs those suites too.

Tests use SQLite by default - no database setup needed. Set `ENVIRONMENT=development` in `api/.env.local` if you want the interactive API docs at `/docs` while developing.

To run the suite against PostgreSQL, as CI's PostgreSQL job does, point `DATABASE_URL` at a **disposable** database and confirm the reset. The tests drop the `public` schema and rebuild it from the Alembic migrations, which also runs the migration tests:

```bash
AGENTMETRICS_TEST_DB_RESET=1 DATABASE_URL=postgresql://user:pass@localhost:5432/amtest pytest tests/
```

The setup wizard has its own tests, which need no real install: they run it against a pretend machine (`packages/python/tests/fake_system.py`). Run `pytest tests/test_setup_wizard.py` in `packages/python`, and `npm test` in `packages/js` for the `npx` launcher. When you change what setup does, add a scenario to the fake and update [docs/setup.md](docs/setup.md).

After changing any page in `docs/`, run `python api/scripts/sync_mcp_docs.py`; a test fails when the copies inside the server drift.

---

## Releases

Package publishing is switched off. The publish workflow only runs its publish jobs when the repository variable `ALLOW_PUBLISH` is set to `true`, so creating a release or dispatching the workflow publishes nothing until a maintainer sets it.

---

## Making changes

1. Fork the repo and create a branch off `main`.
2. Keep changes focused - one thing per PR.
3. If you add a backend endpoint, add a test for it.
4. If you add a dashboard feature, make sure `npm run build` passes.
5. For JavaScript and TypeScript, run `pnpm format` before you commit (CI runs `pnpm format:check`). Your editor can do it on save with the Prettier extension; the settings are in `.prettierrc.json`.
6. Open a PR - CI runs automatically.

---

## What to work on

Check the [issues](../../issues) tab. Good first issues are labelled `good first issue`.

High-value areas:
- New SDK integrations (`packages/integrations/`)
- Dashboard improvements (Vite + React + Tailwind)
- API performance or new endpoints
- Documentation and examples

---

## Code style

- **Python**: Ruff for linting and formatting (`uv run ruff check --fix && uv run ruff format`). mypy for type checking.
- **TypeScript**: ESLint + Prettier (`pnpm lint`). `strict: true` in tsconfig.
- **Commits**: Conventional Commits format (`feat(scope): description`).
- **Comments**: explain why, not what. No decorative separators.

Full standards: [`.internal/CODE.md`](.internal/CODE.md)

---

## Questions

Open an issue or start a discussion. Response time is best on GitHub.
