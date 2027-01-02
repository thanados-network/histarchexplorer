# Histarchexplorer (tng) – Agent Guidelines

## Source of Truth
- Use `README.md` for the stack, dependency setup, database initialization,
  and full development commands. Avoid duplicating those details here.
- Tests reset and recreate `DATABASE_NAME`. Configure
  `instance/testing.py` to use a dedicated database whose simple name ends in
  `_test`; never point tests at a development or production database.

## Change Boundaries
- Every schema or data change requires a migration in `install/upgrade/`.
  The upgrade runner wraps each migration in a transaction.
- Keep inline template scripts limited to view initialization or config
  bootstrapping. Put behavior in `histarchexplorer/static/js/` and pass
  template data through HTML attributes or JSON script elements.
- For new code, keep responsibilities directional: views orchestrate,
  services handle workflows, database modules own SQL access, and API modules
  isolate OpenAtlas calls. Do not add upward or cross-layer dependencies.
  Existing exceptions to avoid expanding: `database/admin.py` imports
  `services.config_cache`; `utils/view_util.py` imports `api.*`; and
  `views/admin/data.py` performs direct database access.
- Tests block non-loopback sockets and mock `requests.get` in
  `tests/conftest.py`; explicitly mock any other external API calls.
- Treat these existing hotspots as high-context areas and keep changes
  focused: `histarchexplorer/models/search.py` (`SearchService.execute_search`),
  `histarchexplorer/views/entities.py` (`_compute_browse_list_entities`),
  `histarchexplorer/services/statistics.py` (`get_landing_statistics`), and
  inline scripts under `histarchexplorer/templates/tabs/browse_js/`.

## Verification
Before finishing, run the applicable checks:
- `uv run ruff check .`
- `uv run ruff format --check .`
- `uv run mypy histarchexplorer install/upgrade.py scripts tests`
- `npm --prefix histarchexplorer/static run lint` when changing JavaScript
- `uv run python scripts/check_guardrails.py`
- Relevant pytest tests for behavior changes; see `README.md` for database
  requirements and full-suite commands.

## Git
- Never commit or push unless explicitly requested. Do not add Co-Authorship.
