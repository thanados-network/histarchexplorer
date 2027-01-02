# Histarchexplorer

[![Python](https://img.shields.io/badge/Python-3.13+-blue.svg)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.1+-green.svg)](https://flask.palletsprojects.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Histarchexplorer (The Next Generation frontend for OpenAtlas) is a modern presentation web application built for
[OpenAtlas](https://openatlas.eu) and the [THANADOS](https://thanados.net) project. It transforms structured historical,
archaeological, spatial, and cultural heritage data into rich, interactive visualizations.

- 🗺️ **Interactive Map Layers** – spatial visualization of archaeological sites, findspots, and custom GIS layers using MapLibre GL and Leaflet.
- ⏳ **Event Timelines & Dynamics** – explore historical developments, periods, and temporal spans.
- 👥 **Actor & Network Exploration** – analyze connections between historical actors, persons, and institutions.
- 🏺 **Archaeological Catalogues & Subunits** – browse stratified finds, stratigraphic units, graves, and excavation structures.
- 🏛️ **3D Model & IIIF Viewers** – integrated 3D artifact rendering (`@google/model-viewer`) and IIIF image viewing (`Mirador`).
- 📚 **OpenAtlas Vocabulary Viewer** – embedded tree and hierarchical viewer for controlled vocabularies and taxonomies.

---

## ⚙️ Requirements & Stack

Histarchexplorer is developed and tested for **Debian 13 (Trixie)** / Linux environments.

### Technology Stack
- **Backend**: Python 3.13+, Flask 3.1+, Flask-Login, Flask-Babel, Flask-WTF, Flask-Caching, psycopg2, Pydantic, libsass
- **Database**: PostgreSQL 17+ with PostGIS extension
- **Caching**: Redis 7+ (with automatic fallback to `FileSystemCache` in development)
- **Frontend**: Vanilla JavaScript (ES6+), Bootstrap 5, Bootstrap Icons, MapLibre GL, OpenAtlas Vocabulary Viewer, SCSS / Dart Sass
- **Package Managers**:
  - Python: **`uv`** (exclusively supported for dependency management and virtual environments)
  - Frontend: **`npm`** (asset management, compilation, and ESLint)
- **Deployment**: Apache2 with `libapache2-mod-wsgi-py3` or WSGI server (e.g. Gunicorn/uWSGI)

---

## 🔧 Installation & Setup

### 1. System Dependencies

On Debian/Ubuntu-based systems:

```bash
sudo apt update && sudo apt install -y \
    apache2 libapache2-mod-wsgi-py3 \
    postgresql postgresql-contrib postgis \
    redis-server libpq-dev \
    gettext npm curl git
```

### 2. Install `uv` & Project Dependencies

```bash
# Install uv (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Clone repository
git clone https://github.com/thanados-network/histarchexplorer.git
cd histarchexplorer

# Install Python dependencies (including development tools)
uv sync --group dev
```

### 3. Frontend Assets & Git Hooks

```bash
# Install npm packages and build CSS assets from SCSS
npm --prefix histarchexplorer/static install
npm --prefix histarchexplorer/static run build

# Configure repository pre-commit hooks (runs check_guardrails.py)
bash .github/hooks/setup-hooks.sh
```

### 4. Database Setup

```bash
# Ensure the PostgreSQL user 'openatlas' exists
sudo -u postgres createuser -s openatlas

# Create the application database
sudo -u postgres createdb -O openatlas tng

# Initialize schema and base configuration in the existing database
sudo -u postgres psql -d tng -f install/reset.sql
```

### 5. Database Upgrades (Migrations)

Incremental schema and data updates are managed through SQL migration scripts in `install/upgrade/` (e.g., `install/upgrade/0.4.0.sql`, `install/upgrade/0.6.0.sql`).

Apply all pending database migrations:
```bash
uv run python install/upgrade.py
```

The upgrade runner automatically:
1. Ensures the `tng.schema_migrations` tracking table exists.
2. Identifies unapplied SQL scripts in `install/upgrade/` matching semantic version patterns (`X.Y.Z.sql`).
3. Executes pending migrations in version order inside isolated transaction blocks.
4. Refreshes system caches upon completion.

> **Note**: When writing new upgrades under `install/upgrade/`, do not include transaction control statements (`BEGIN`, `COMMIT`, `ROLLBACK`) since the upgrade runner wraps each migration in a transaction automatically.

### 6. Configuration

Create your instance configuration by copying the production example:

```bash
cp instance/example_production.py instance/production.py
```

Edit `instance/production.py` with your database credentials, API keys, and settings:

```python
DATABASE_NAME = "tng"
DATABASE_USER = "openatlas"
DATABASE_PASS = "YOUR_SECURE_PASSWORD"
DATABASE_HOST = "localhost"
DATABASE_PORT = 5432

# MapTiler API Key (https://cloud.maptiler.com/account/keys/)
MAPTILER_API_KEY = "YOUR_MAPTILER_API_KEY"

# OpenAtlas API Configuration
API_URL = "https://thanados.openatlas.eu/api/"
API_TOKEN = ""  # Optional bearer token for restricted endpoints
```

### 7. Compile Translations

Compile message catalogs for multi-language support (de, en, hu, cs, sl, sr):

```bash
uv run ./histarchexplorer/translate.sh
```

---

## 🚀 Running the Application

### Development Server

To launch the local Flask development server:

```bash
uv run python runserver.py
```
The application will be accessible at `http://127.0.0.1:5001`.

During frontend development, run the SCSS watcher in a separate terminal:
```bash
npm --prefix histarchexplorer/static run dev
```

### Production Deployment (Apache2 + `mod_wsgi`)

1. Copy the provided Apache configuration template:
   ```bash
   sudo cp install/example_apache_uv.conf /etc/apache2/sites-available/histarchexplorer.conf
   ```
2. Adjust paths, `ServerName`, and permissions in `/etc/apache2/sites-available/histarchexplorer.conf`.
3. Enable site and restart Apache:
   ```bash
   sudo a2ensite histarchexplorer
   sudo systemctl reload apache2
   ```

The WSGI entry point is located at `histarchexplorer.wsgi`.

---

## 📜 Entry Points & Scripts

| Script / Entry Point | Description | Usage |
| :--- | :--- | :--- |
| `runserver.py` | Local development server entry point (port `5001`, debug mode). | `uv run python runserver.py` |
| `histarchexplorer.wsgi` | WSGI application entry point for Apache `mod_wsgi` / Gunicorn / uWSGI. | Referenced in web server configuration |
| `install/upgrade.py` | Database migration runner for incremental SQL upgrades in `install/upgrade/`. | `uv run python install/upgrade.py` |
| `install/reset.sql` | SQL script to recreate the `tng` schema and baseline data in an existing database. | `sudo -u postgres psql -d tng -f install/reset.sql` |
| `histarchexplorer/translate.sh` | Extracts, updates, and compiles Gettext translations (`.po` / `.mo`). | `uv run ./histarchexplorer/translate.sh` |
| `warm_entity_cache.py` | CLI & background worker for prefetching and warming entity cache from OpenAtlas API. | `uv run python warm_entity_cache.py [--mode warm\|stale\|refresh]` |
| `warm_vocabulary_cache.py` | CLI & background worker for preloading OpenAtlas vocabulary tree and type details. | `uv run python warm_vocabulary_cache.py` |
| `scripts/check_guardrails.py` | Repository linter preventing SQL transaction keywords in upgrades and inline script logic. | `uv run python scripts/check_guardrails.py [--strict-scripts]` |
| `tests/run_tests.sh` | Test runner wrapper supporting quick, parallel, full, cov, and batch modes. | `./tests/run_tests.sh [quick\|parallel\|full\|cov\|batch]` |
| `npm run dev` *(static)* | Watches SCSS files and recompiles CSS on changes. | `npm --prefix histarchexplorer/static run dev` |
| `npm run build` *(static)* | Compiles and compresses SCSS into production CSS. | `npm --prefix histarchexplorer/static run build` |
| `npm run lint` *(static)* | Runs ESLint v9 checks across JavaScript files in `static/js/`. | `npm --prefix histarchexplorer/static run lint` |

---

## 🔐 Environment Variables & Configuration

Configuration is loaded sequentially:
1. `config/default.py` (Default values and application constants)
2. `config/admin_fields.py` (Admin panel field schemas)
3. `instance/production.py` (Local overrides; gitignored)

### Key Variables & Settings

| Variable / Setting | Source | Default | Description |
| :--- | :--- | :--- | :--- |
| `SECRET_KEY` | Env var / `instance/production.py` | Auto-generated in `instance/.secret_key` | Secret key for session signing and CSRF tokens. |
| `MAPTILER_API_KEY` | Env var `MAPTILER_API_KEY` / config | `''` | API key for MapTiler base maps. Map views will fail with 403 if omitted. |
| `DATABASE_NAME` | Config | `'tng'` | PostgreSQL database name. |
| `DATABASE_USER` | Config | `'openatlas'` | PostgreSQL username. |
| `DATABASE_PASS` | Config | `'CHANGE ME'` | PostgreSQL password. |
| `DATABASE_HOST` | Config | `'localhost'` | PostgreSQL host. |
| `DATABASE_PORT` | Config | `5432` | PostgreSQL port. |
| `OPENATLAS_DATABASE_NAME` | Config | `'openatlas_thanados'` | Optional direct OpenAtlas database reference. |
| `API_URL` | Config | `'https://thanados.openatlas.eu/api/'` | Upstream OpenAtlas REST API endpoint. |
| `API_TOKEN` | Config | `''` | Bearer token for authenticated OpenAtlas API requests. |
| `API_PROXY` | Config | `''` | Optional HTTP/HTTPS proxy for outgoing API requests. |
| `PUBLIC_BASE_URL` | Config | `''` | Public site URL (e.g. `http://127.0.0.1:5000`), used when caching models with absolute links. |
| `CACHE_TYPE` | Config | Auto (`RedisCache` / `FileSystemCache`) | Cache backend; defaults to Redis if reachable on `127.0.0.1:6379`, else filesystem fallback. |
| `CACHE_REDIS_URL` | Config | `'redis://127.0.0.1:6379/0'` | Redis connection URL for application cache. |
| `CACHE_DEFAULT_TIMEOUT` | Config | `1209600` (14 days) | Default cache time-to-live in seconds. |
| `ENTITY_CACHE_MAX_AGE_DAYS`| Config | `7` | Maximum age in days before an entity is considered stale and refetched. |
| `VOCABULARY_REFRESH_DIR` | Config | `'instance/vocabulary-refresh'` | Directory for vocabulary refresh coordination locks. |
| `VOCABULARY_REFRESH_REDIS_DB`| Config | Cache Redis DB + 1 | Dedicated Redis database index for vocabulary preload coordination. |
| `SESSION_COOKIE_SECURE` | Config | `True` (unless DEBUG/TESTING) | Enforce HTTPS-only session cookies. |
| `MAX_CONTENT_LENGTH` | Config | `52428800` (50 MB) | Maximum permitted request payload size for uploads. |

---

## 🧪 Development, Testing & Code Quality

### Running Tests

Tests drop and recreate the database configured by `DATABASE_NAME`. Point
`instance/testing.py` to a dedicated database name ending in `_test`; test setup
refuses other names and stops if a SQL script fails.

Schema tests compare fresh installation with reset and migration paths. They
require PostgreSQL client tools; `pg_dump` must be the same major version as or
newer than the PostgreSQL server.

Run the test suite using `pytest` via `uv` (slow tests are skipped by default):
```bash
uv run pytest
```

Run all tests including slow integration tests:
```bash
uv run pytest -m ""
```

Run tests with test coverage reporting (configuration lives in `pyproject.toml`):
```bash
uv run pytest --cov
uv run pytest -m "" --cov --cov-report=term --cov-report=html
```

Use the test runner helper script:
```bash
./tests/run_tests.sh quick      # Run quick tests excluding slow (default)
./tests/run_tests.sh parallel   # Run quick tests in parallel across CPU cores
./tests/run_tests.sh full       # Run all tests including slow
./tests/run_tests.sh cov        # Run all tests with coverage and HTML report (htmlcov/)
./tests/run_tests.sh batch      # Run test files sequentially in batches
```

### Code Formatting & Linting

Run the checks relevant to changed files: Python checks for Python changes,
ESLint for JavaScript changes, and guardrails for repository changes.

```bash
# Python linting and formatting (Ruff)
uv run ruff check .
uv run ruff format --check .

# Auto-format Python code
uv run ruff format .

# Python static type checking (mypy)
uv run mypy histarchexplorer install/upgrade.py scripts tests

# JavaScript linting (ESLint v9)
npm --prefix histarchexplorer/static run lint

# Repository guardrail checks
uv run python scripts/check_guardrails.py
```

The standard check reports legacy inline-script findings as warnings.
`--strict-scripts` turns those findings into errors and is an optional
ratchet for work that removes the remaining legacy scripts.

---

## 📂 Project Structure

```
histarchexplorer/
├── config/                     # Application configuration defaults and schemas
│   ├── admin_fields.py         # Admin panel field definitions
│   └── default.py              # Base configuration settings
├── histarchexplorer/           # Core Flask application package
│   ├── api/                    # OpenAtlas API client, proxy, and data transformers
│   ├── database/               # Database access functions, models, and query builders
│   ├── forms/                  # WTForms form classes (login, admin, filters)
│   ├── models/                 # Domain logic, entity structures, search models
│   ├── services/               # Caching, background workers, file sync, admin helpers
│   ├── static/                 # Frontend assets, vendor packages, JS/SCSS
│   │   ├── css/                # Compiled stylesheet output
│   │   ├── js/                 # ES6+ JavaScript modules (map, viewers, tables)
│   │   ├── package.json        # Frontend dependencies and npm scripts
│   │   └── scss/               # SCSS source stylesheets
│   ├── templates/              # Jinja2 templates (views, tabs, admin, viewers)
│   ├── translations/           # Localization message catalogs (PO/MO files)
│   ├── utils/                  # Helper utilities, sanitization, decorators
│   ├── views/                  # Flask view blueprints (public, entity, search, admin)
│   └── translate.sh            # Translation extraction and compilation script
├── install/                    # Installation scripts, schema SQL, migrations, Apache config
│   ├── 1_structure.sql         # Base database schema definition
│   ├── 2_data_model.sql        # Initial data model and seeds
│   ├── example_apache_uv.conf  # Example Apache2 VirtualHost configuration
│   ├── reset.sql               # Database reset and reinitialization script
│   ├── upgrade/                # Versioned migration SQL files (X.Y.Z.sql)
│   └── upgrade.py              # Database migration runner script
├── instance/                   # Local instance data (production.py, .secret_key, cache)
├── scripts/                    # Maintenance and CI check scripts
│   └── check_guardrails.py     # Linter for SQL migrations and Jinja2 script boundaries
├── tests/                      # Pytest test suite and test fixtures
├── uploads/                    # User uploaded assets, images, and custom templates
├── histarchexplorer.wsgi       # WSGI entry point for production deployment
├── pyproject.toml              # Python project metadata, dependencies, and tool settings
├── runserver.py                # Development server launcher
├── warm_entity_cache.py        # Background worker for entity cache warming
└── warm_vocabulary_cache.py    # Background worker for vocabulary cache warming
```

---

## 🏛️ Architecture & System Features

### Vocabulary Viewer

The default `/vocabulary` page embeds the `openatlas-vocabulary-viewer` npm component. The menu-management switch controls its navbar visibility, not access to the page or API. Administrators and managers configure viewer-only include/exclude type IDs under **Content → Vocabulary**. Content menu management offers Default and Individual page types, just like other content pages.

The Viewer title field sets the widget header through its documented `header-title` attribute, independently of the navbar label and page heading. An empty title uses the widget's localized default. The title is plain text, shared across languages; individual templates may use `settings.vocabulary_title`.

The component is installed directly from GitHub (`github:thanados-network/vocabulary-viewer`). `package-lock.json` pins a specific commit: `npm install` normally reuses it and `npm ci` installs that exact revision. To pull a newer GitHub revision, run `npm update openatlas-vocabulary-viewer` in `histarchexplorer/static`, test the update, and commit the updated lockfile.

- **Filtering logic**: Empty lists show everything; include retains selected subtrees and ancestors, while exclude hides selected subtrees. Only one list may be nonempty. Entity visibility settings remain independent. Invalid stored filters fall back to the unfiltered vocabulary and are logged.
- **Custom templates**: Individual page type renders `uploads/templates/vocabulary.html` using the custom-template mechanism, falling back to the default widget when that file is absent.
- **API Proxy**: The local `/api/vocabulary/tree` and `/api/vocabulary/<id>` endpoints proxy OpenAtlas `/api/1/vocabulary/tree` and `/api/1/vocabulary/<id>`. They use the configured API URL, server-side authentication, proxy, and shared cache. Filters are presentation controls, **not** API access restrictions.
- **Cache Operation**: Refresh system cache triggers `warm_vocabulary_cache.py` in the background. This invalidates vocabulary memoize namespaces, reloads the full tree, and fetches unique type details with concurrency limits. Transient failures are retried with bounded backoff.
- **Coordination**: Uses a lifetime host lock and renewable owner lease. `VOCABULARY_REFRESH_DIR` defaults to `instance/vocabulary-refresh` and must be writable by web and worker users. Redis installations additionally use `VOCABULARY_REFRESH_REDIS_DB` (default: application cache DB + 1), which **must be dedicated** and differ from the main cache DB. Manual trigger: `uv run python warm_vocabulary_cache.py`.

### Entity Cache & Dashboard

**Admin → Cache options** provides a monitoring dashboard: backend statistics (entries, size, hit rate, lifetime; refreshed every two minutes), age distribution of cached entities, and live progress of entity and vocabulary jobs (`/admin/cache-status` returns the same data as JSON).

- **Age Tracking**: Each API fetch of an entity stores a timestamp. An entity older than `ENTITY_CACHE_MAX_AGE_DAYS` (default 7) is refetched when opened. Note that `CACHE_DEFAULT_TIMEOUT` still expires entries earlier if configured lower.
- **Background Worker**: `warm_entity_cache.py` runs detached, holds a process lock (preventing parallel runs), uses worker threads, retries transient API errors, and records status.
  - Modes:
    - `warm`: fetches only uncached entities.
    - `stale`: additionally refetches entities older than `ENTITY_CACHE_MAX_AGE_DAYS` (recommended for a weekly cron job).
    - `refresh`: refetches all entities unconditionally.
  - Delay: `ENTITY_WARMUP_DELAY` (default 1 s) applies only after real API fetches, skipping cached entities rapidly.
  - Base URL: `ENTITY_WARMUP_BASE_URL` (or `PUBLIC_BASE_URL`) sets the public site URL for caching absolute model links.
  - Example cron job: `uv run python warm_entity_cache.py --mode stale`.

---

## 🤝 Contributing

Contributions are welcome! Please ensure all code conforms to project guardrails, passes Ruff formatting, mypy type checks, ESLint, and pytest suites prior to submitting pull requests.

---

## 📜 License

This project is licensed under the [MIT License](LICENSE).
