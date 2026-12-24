# Business Hub

**Making data cost predictable.**

A standalone, governed data lake with medallion architecture (bronze → silver →
gold), a DuckDB query engine, ingestion pipelines, SQL transforms, and a fully
animated, drag-and-resize dashboard builder — all running locally, no external
services required.

![Business Hub demo](docs/demo.gif)

▶️ **[Watch the full demo video (~1 min)](docs/demo.mp4)**

## Stack

- **Backend**: FastAPI (sync endpoints) + DuckDB (single embedded file, doubles
  as both the app's catalog and the data warehouse itself) + sqlglot (read-only
  SQL validation) + httpx (SSRF-safe outbound requests for API sources).
- **Frontend**: React 18 + Vite + Tailwind + Framer Motion + Recharts +
  react-grid-layout. Built once into static files — the running app needs only
  Python, not Node.

No Docker, no Postgres, no Redis, no message broker required to get started.
Real data warehouses (BigQuery, Athena) and message queues (SQS, Pub/Sub) are
supported as *integration types* when you want to point at one.

## Running it

```bash
python run.py
```

That's the whole thing — first run creates the backend venv, installs
dependencies, builds the frontend, starts the server, and opens
**http://127.0.0.1:8420** in your browser. Later runs just start the server
(it detects what's already set up). Ctrl+C to stop.

Other useful commands:

```bash
python run.py start --seed     # start, then seed mock demo data once it's up
python run.py setup            # (re)install deps + rebuild the frontend, without starting
python run.py build            # rebuild the frontend only
python run.py dev              # backend + Vite dev server together, for live-reloading frontend work
python run.py reset            # delete local DuckDB/SQLite data files (asks first)
python run.py reset-password ana   # set a new password for a locked-out user (stop the app first)
```

After pulling a new version, run `python run.py setup` once to pick up new
dependencies and rebuild the frontend.

Prefer to run it by hand instead of through `run.py`:

```bash
cd backend
python -m venv .venv && .venv\Scripts\activate      # Windows; source .venv/bin/activate elsewhere
pip install -r requirements.txt
cd ../frontend && npm install && npm run build
cd ../backend && python main.py
```

On first run, the app has no data. Click **"Seed Demo Data"** (sidebar or
homepage) to populate it with a full mock medallion chain:

- A synthetic SQLite "orders" database (650 rows) as a database source
- JSONPlaceholder's public `/users` endpoint as an API source
- A silver transform cleaning and typing the orders
- Five gold aggregate tables (revenue by category, orders by status, revenue
  by customer, monthly trend, revenue by city)
- An "Executive Overview" dashboard with 9 widgets, fully editable

Re-running the seed is idempotent — it updates existing rows rather than
duplicating them.

## Data sources

**Pull sources** (an ingestion pipeline fetches on demand or you click "Run
Now"): SQLite, PostgreSQL, Google BigQuery, AWS Athena, and REST APIs. The
API integration type supports the full configuration a real API is likely to
need: GET or POST, bearer/basic/API-key/OAuth2-client-credentials
authentication, arbitrary default headers and query parameters, pagination
(page-number or cursor), TLS verification toggle, and per-request timeout.

**Push / streaming sources** (data arrives on its own, no "run" step):

- **Webhook** — each pipeline gets a stable endpoint at
  `POST /api/ingest/webhook/{pipeline_id}`, secured by a shared secret sent
  as `X-Webhook-Secret`. Post a JSON object or array of objects; each call
  *appends* to the bronze table rather than replacing it. The endpoint URL
  is shown on the pipeline's own page once it's saved.
- **AWS SQS** / **GCP Pub/Sub** — start a pipeline from the pipelines list
  and a background thread long-polls the queue/subscription, appending each
  message as it arrives, for as long as the app is running. Stop it the same
  way. If the app restarts while a stream was active, it resumes
  automatically on the next startup.

## AI Builder

**AI Builder** (sidebar) turns bronze tables into a full medallion model:
pick tables, optionally describe what you want to learn, and the AI designs
silver transforms, gold aggregates, and a dashboard.

Nothing is created blindly. Every transform and widget query is dry-run
inside a DuckDB transaction that is always rolled back. If any SQL fails,
the error goes back to the model, which repairs its own plan (up to two
rounds). You then review the flow and a live-data preview of the dashboard
before clicking **Create everything**. All generated SQL still passes
through the same read-only `sql_guard` as user-written queries.

The provider is your choice (the settings button on the AI Builder page):

- **Anthropic (Claude)** through the official SDK. Default model
  `claude-opus-5-5`. Uses a key saved in settings, or `ANTHROPIC_API_KEY`.
- **Any OpenAI-compatible API**: OpenAI, DeepSeek, Groq, OpenRouter, Google
  Gemini, or a custom endpoint. Ollama and LM Studio run fully on your machine.

What gets sent: column names, types and summary stats for the selected
tables, plus min/max values and 5 sample rows unless you untick "Share
sample values". Values the AI policy marks as sensitive (see
[Governance](#governance)) are always removed. Keys are stored in the local
DuckDB catalog and never returned to the browser.

## Governance

Access control is off by default: whoever opens the app can do everything.
Open **Governance** and create the first admin to turn it on. From then on
everyone signs in, and only admins manage access.

### Default users

To try the roles without setting anything up, choose **Use the default users**
on that same page instead. It creates one user per built-in role and signs you
in as `admin`:

| Username   | Password       | Role     | Can do                                                       | Data            |
| ---------- | -------------- | -------- | ------------------------------------------------------------ | --------------- |
| `admin`    | `hub-admin`    | Admin    | Everything, including users, rules and AI policy             | Everything      |
| `engineer` | `hub-engineer` | Engineer | Sources, pipelines, transforms, SQL, dashboards, AI Builder  | Read and write  |
| `analyst`  | `hub-analyst`  | Analyst  | SQL and dashboards                                           | Silver and gold |
| `viewer`   | `hub-viewer`   | Viewer   | View dashboards                                              | Silver and gold |

> **These passwords are public.** Change them (key icon in the sidebar, or
> Governance → Users and roles) before anyone else can reach the app.
> Governance lists every user who still has one. The default users are never
> created on their own, and can't be added once you have your own admin.

### Roles, rules and guardrails

**Roles** decide which features a user gets. Admin, Engineer, Analyst and
Viewer come built in; edit them or add your own. Admin is fixed, and the last
active admin can't be removed.

**Dataset rules** decide which data they see. A rule gives a user or a role
no access, read or write on one dataset, a layer, or everything. The most
specific rule decides (dataset, then layer, then everything; a user's own rule
beats their role's), and no rule means no access. Read access can also:

- **mask columns**: text reads `***`, other types are empty
- **filter rows** with a SQL condition such as `country = 'BR'`

Rules apply to queries, previews and every dashboard widget, for whoever is
looking. Someone with masked or filtered access can't build transforms or AI
plans from that data, because the copy would escape the restriction.

**AI guardrails** apply on top, for everyone: turn AI off, allow only models on
this machine, cap generations per user per day, set each dataset to samples,
schema only or blocked, and list the column names whose values are never sent.
Emails, card numbers and national IDs are also removed from any column, the
goal text and the error messages sent back for repair.

**The audit log** records every change, denied request, query, dashboard view,
dataset preview and AI generation, including which tables went to which model.

Know the limits:

- Masks don't follow data into other tables. If an admin builds a silver table
  from a masked bronze one, give the silver table its own rule.
- Rules protect data inside the app. Anyone who can read the `data/` folder on
  this machine can read everything, including stored credentials.
- The server listens on this machine only, over plain HTTP. Put an HTTPS proxy
  in front before letting others reach it.
- Webhook endpoints use their own secret, not a user account.

## Frontend development

For live-reloading frontend work:

```bash
cd backend && python main.py        # terminal 1 — API on :8420
cd frontend && npm run dev          # terminal 2 — Vite dev server on :5173, proxies /api to :8420
```

Work against `http://localhost:5173` during development. When done, `npm run
build` regenerates `frontend/dist/`, which `main.py` serves directly — no
need to keep the Vite dev server running for normal use.

The access control and AI guardrail checks run with
`cd backend && python test_governance.py` (in-memory database, no network).

## Architecture notes

- **DuckDB is both catalog and warehouse.** Tables prefixed `_` (`_integrations`,
  `_pipelines`, `_transforms`, `_datasets`, `_saved_queries`, `_dashboards`,
  `_widgets`, plus `_users`, `_roles`, `_sessions`, `_dataset_rules` and
  `_audit_log`) hold app metadata; everything else (`bronze_*`, `silver_*`,
  `gold_*`) is real ingested/transformed data, queryable directly.
- **Every user-supplied SQL statement is AST-validated** (`sql_guard.py`,
  via `sqlglot`) before it runs — only single read-only `SELECT`s against
  known non-catalog tables are allowed. Catalog tables are structurally
  invisible to transforms/queries, so a transform can never read another
  integration's stored credentials.
- **Dataset rules are enforced in the SQL itself** (`access.py`). Every query
  runs against the tables its user may read; masked or filtered ones are
  replaced by a restricted `SELECT` before DuckDB sees the statement.
- **A single `threading.Lock()`** serializes all DuckDB access, since FastAPI
  runs sync endpoints in a thread pool. Slow external I/O (HTTP calls, source
  DB reads) happens *outside* the lock; only the final DuckDB write is
  guarded.
- **Outbound API requests are SSRF-guarded** (`http_safety.py`) — every host
  is resolved and checked against private/loopback/link-local ranges before
  connecting, re-checked on every redirect hop.
- **Streaming pipelines run as daemon threads inside the same process**
  (`streaming.py`) — one thread per active SQS/Pub/Sub pipeline, tracked in
  an in-memory registry. They write through the same `append_rows_to_table`
  path a webhook call uses. No separate worker process or message broker.

## Data location

Everything lives under `data/` at the project root: `business_hub.duckdb`
(the whole app's state) and `mock_orders.sqlite` (the demo source database).
Delete both and restart to reset to a truly empty state (or use the "Reseed
Demo Data" button, which is idempotent and safe to run repeatedly).

## License

[MIT](LICENSE): free to use, modify and share. Contributions, issues and ideas are welcome.
