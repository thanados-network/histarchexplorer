# Histarchexplorer (tng) – Agent Guidelines

## Stack & Commands
- **Backend**: Flask (Python 3.13+), PostgreSQL 17+ (PostGIS), Redis, libsass
- **Frontend**: Vanilla JS (ES6+), Bootstrap 5, Leaflet/MapLibre
- **Deps**: `uv sync --group dev` (Python), `npm --prefix histarchexplorer/static install` (assets/ESLint)
- **DB Init**: `install/reset.sql`
- **Translations**: `./histarchexplorer/translate.sh`
- **Tests**: `uv run pytest` (coverage: `uv run pytest --cov`, HTML: `./tests/run_tests.sh cov`, full: `uv run pytest -m ""`)
- **Python Checks**: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy histarchexplorer install/upgrade.py scripts tests`
- **JS Lint**: `npm --prefix histarchexplorer/static run lint`
- **Guardrails**: `uv run python scripts/check_guardrails.py` (add `--strict-scripts` to fail on legacy inline `<script>` warnings)

## Architecture Notes
- **DB Upgrades**: Every schema/data change requires a migration script in `install/upgrade/` (e.g., `0.5.0.sql`). The upgrade runner wraps each file in a transaction automatically.
- **Jinja2 vs. JS Boundary**: Keep inline `<script>` tags in Jinja2 templates strictly for view initialization or config bootstrapping (prefer HTML5 `data-*` attributes or `<script type="application/json">`). Put behavior and logic in external `.js` files under `histarchexplorer/static/js/`.
- **External Network in Tests**: `tests/conftest.py` mocks `requests.get` and blocks non-loopback sockets by default; mock any other external API calls explicitly.

## Tooling & Enforcement
- `pyproject.toml`: Centralized Ruff (79-char line length, Python 3.13+), mypy, pytest 9 (`[tool.pytest]`), and coverage (`[tool.coverage.*]`) configuration, plus `dev` dependency group.
- `eslint.config.mjs`: ESLint v9 flat config for external ES6+ browser scripts in `histarchexplorer/static/js/` (120-char line length, vendor globals excluded from `no-undef`).
- `scripts/check_guardrails.py`: Rejects top-level SQL transaction keywords in `install/upgrade/*.sql` and flags non-bootstrap inline `<script>` logic in templates. Wired into `.github/hooks/pre-commit` via `.github/hooks/setup-hooks.sh`, which sets repo-local `core.hooksPath` to `.github/hooks` and chains any global `core.hooksPath` hooks.
- **Agent verification**: Before finishing a task, AI agents MUST run Ruff (`uv run ruff check` and `uv run ruff format --check`), `mypy`, ESLint (when modifying JS files), and `uv run python scripts/check_guardrails.py` on all files they touched.
- **Git**: Agents should NEVER do a git commit or git push on their own. Also, no Co-Authorship is allowed.
