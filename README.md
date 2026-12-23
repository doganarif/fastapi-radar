![FastAPI Radar — Live request monitoring for FastAPI](https://raw.githubusercontent.com/doganarif/fastapi-radar/main/.github/cover.png)

# FastAPI Radar

[![Python Version](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![PyPI](https://img.shields.io/pypi/v/fastapi-radar)](https://pypi.org/project/fastapi-radar/)

**See what happened in every request of your FastAPI app: the exception, the queries, the calls to other services and models, and the logs. Your coding agent can see it too.**

### Featured In

- [**Python Weekly**](https://www.pythonweekly.com/p/python-weekly-issue-715-september-25-2025) — Issue 715, Sep 2025
- [**PythonHub**](https://x.com/PythonHub/status/1973527222435680356) — Featured project
- [**PythonHub Weekly Digest**](https://pythonhub.dev/digest/2025-10-05/) — Oct 2025

## See it in Action

![FastAPI Radar Dashboard Demo](https://raw.githubusercontent.com/doganarif/fastapi-radar/main/assets/demo.gif)

## Installation

```bash
pip install fastapi-radar
```

Or with your favorite package manager:

```bash
# Using poetry
poetry add fastapi-radar

# Using pipenv
pipenv install fastapi-radar
```

**Note:** The dashboard comes pre-built! No need to build anything - just install and use.

## Quick Start

```python
from fastapi import FastAPI
from fastapi_radar import Radar
from sqlalchemy import create_engine

app = FastAPI()
engine = create_engine("sqlite:///./app.db")

radar = Radar(app, db_engine=engine)  # leave out db_engine if you do not use SQLAlchemy
radar.create_tables()

# Your routes work unchanged
@app.get("/users")
async def get_users():
    return {"users": []}
```

Open **http://localhost:8000/__radar/** and use your app.

## What You See

- **Requests** arrive live. A colored strip shows where the time of each one went: SQL, HTTP, a model, or your own code. Select one to see its exception with the failing line, its calls, logs, background tasks, headers and bodies.
- **Issues** groups what needs your attention: exceptions, slow queries, and queries that one request runs again and again (N+1).
- **Endpoints** compares your routes by traffic, errors and response times.
- **Calls** lists SQL queries, outgoing HTTP calls (httpx, requests, aiohttp) and model calls (OpenAI, Anthropic, Gemini and compatible APIs) with the line of your code they come from. Model calls include token counts.
- **Logs** and **Tasks** show what your app logs and runs in the background, linked to the request.

You can replay a request or copy it as cURL. The dashboard is available in English and Chinese, light and dark.

### Filtering Requests

Type part of a path, or combine:

| Filter | Finds requests that |
| --- | --- |
| `status:500`, `status:4xx` | answered with this status |
| `method:POST` | used this method |
| `route:/orders/{id}` | matched this route |
| `slower:200ms` | took longer |
| `has:error`, `has:repeat` | failed, or repeated the same call |
| `has:sql`, `has:http`, `has:llm` | made such a call |
| `-/health` | do not match, works with every filter |

## Working With a Coding Agent

**Copy for agent** puts a request with everything needed to fix it on your clipboard, ready to paste into any chat.

Radar is also an [MCP](https://modelcontextprotocol.io/) server, so agents can look things up by themselves. Choose **Connect agent** in the dashboard for the exact command, or run:

```bash
claude mcp add --transport http radar http://localhost:8000/__radar/mcp
codex mcp add radar --url http://localhost:8000/__radar/mcp
```

Then ask, for example: *"Look at the latest issue in Radar and fix it."*

The tools are read-only: `list_issues`, `list_requests`, `get_request`, `list_endpoints`, `list_calls` and `search_logs`. Your `auth_dependency` protects them like the rest of the dashboard, and `enable_mcp=False` turns them off.

Captured requests contain text from whoever called your app. Radar marks it as untrusted for the agent, but review what an agent does with traffic from strangers.

## Configuration

```python
radar = Radar(
    app,
    db_engine=engine,            # SQLAlchemy engine to watch, sync or async
    storage_engine=None,         # Engine for Radar's own storage (default: a DuckDB file)
    db_path=None,                # Where to put the DuckDB file (default: current directory)
    dashboard_path="/__radar",
    max_requests=1000,           # Older requests are deleted
    retention_hours=24,          # So is everything older than this
    slow_query_threshold=100,    # Milliseconds after which a query is slow
    capture_sql_bindings=True,   # Store the parameters of queries
    max_body_size=10000,         # Bytes stored of each body
    exclude_paths=["/health"],   # Paths that are not recorded
    auth_dependency=None,        # Dependency that protects the dashboard, API and MCP server
    enable_mcp=True,             # Serve the MCP endpoint for coding agents
    enable_tracing=True,         # Record outgoing HTTP and model calls
    service_name="fastapi-app",  # Name of your app, shown to agents
    theme="auto",                # "light", "dark" or "auto"
    include_in_schema=True,      # List Radar's routes in your OpenAPI schema
)
```

## Securing the Dashboard

By default, FastAPI Radar is accessible without authentication, and anyone who can open the dashboard can read captured requests and replay them. Set `auth_dependency` before exposing it beyond your own machine.

Passwords, tokens, cookies and other values with a telling name are removed before anything is stored. That is a safety net, not a guarantee: a secret in an unusual place can still end up in the storage. Replayed requests are sent without credentials.

### HTTP Basic Authentication

```python
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi_radar import Radar
import secrets

app = FastAPI()
security = HTTPBasic()

def verify_credentials(credentials: HTTPBasicCredentials = Depends(security)):
    correct_username = secrets.compare_digest(credentials.username, "admin")
    correct_password = secrets.compare_digest(credentials.password, "secret")
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials

radar = Radar(app, auth_dependency=verify_credentials)
radar.create_tables()
```

### Bearer Token Authentication

```python
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi_radar import Radar

app = FastAPI()
security = HTTPBearer()

def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if credentials.credentials != "your-secret-token":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )
    return credentials

radar = Radar(app, auth_dependency=verify_token)
radar.create_tables()
```

### Custom Authentication

You can use any FastAPI dependency for authentication:

```python
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi_radar import Radar

app = FastAPI()

async def custom_auth(request: Request):
    # Your custom authentication logic
    api_key = request.headers.get("X-API-Key")
    if api_key != "your-api-key":
        raise HTTPException(status_code=401, detail="Unauthorized")
    return True

radar = Radar(app, auth_dependency=custom_auth)
radar.create_tables()
```

The `auth_dependency` parameter accepts any FastAPI dependency function, giving you full flexibility to implement OAuth2, JWT, API keys, or any other authentication mechanism.

### Custom Database Location

By default, FastAPI Radar stores its monitoring data in a `radar.duckdb` file in your current working directory. You can customize this location using the `db_path` parameter:

```python
# Store in a specific directory
radar = Radar(app, db_path="/var/data/monitoring")
# Creates: /var/data/monitoring/radar.duckdb

# Store with a specific filename
radar = Radar(app, db_path="/var/data/my_app_monitoring.duckdb")
# Creates: /var/data/my_app_monitoring.duckdb

# Use a relative path
radar = Radar(app, db_path="./data")
# Creates: ./data/radar.duckdb
```

If the specified path cannot be created, FastAPI Radar will fallback to using the current directory with a warning.

### Custom Storage Engine

For full control over where Radar's monitoring data is stored, pass any SQLAlchemy-compatible engine via the `storage_engine` parameter. This lets you store Radar data in PostgreSQL, MySQL, SQLite, or any other supported database instead of the default DuckDB file.

```python
from fastapi import FastAPI
from fastapi_radar import Radar
from sqlalchemy import create_engine

app = FastAPI()

# Store Radar data in PostgreSQL
radar_storage = create_engine("postgresql+psycopg2://user:password@localhost/radar_db")
radar = Radar(app, storage_engine=radar_storage)
radar.create_tables()
```

```python
# Store Radar data in MySQL
radar_storage = create_engine("mysql+pymysql://user:password@localhost/radar_db")
radar = Radar(app, storage_engine=radar_storage)
radar.create_tables()
```

`storage_engine` must be a synchronous engine. Async engines are supported for `db_engine`, the database Radar monitors.

You can also set the `RADAR_STORAGE_URL` environment variable to any SQLAlchemy URL and Radar will use it automatically without any code changes:

```bash
export RADAR_STORAGE_URL="postgresql+psycopg2://user:password@localhost/radar_db"
```

The `storage_engine` parameter takes precedence over `RADAR_STORAGE_URL`, which in turn takes precedence over `db_path`.

### Development Mode with Auto-Reload

Only one process can open a DuckDB file. With `fastapi dev`, `uvicorn --reload`, or when another process already uses the file, Radar keeps its data in memory. It is gone after a reload, and with several workers each shows only its own requests. Use `storage_engine` with SQLite or another database to share and keep the data.

With `gunicorn --preload`, call `radar.create_tables()` in the [lifespan](https://fastapi.tiangolo.com/advanced/events/) of your app and not at import time. A DuckDB database that is open when the process forks does not work in the workers.

## Capturing Logs

FastAPI Radar can capture Python log records and display them in the dashboard. Call `attach_logger()` after creating the `Radar` instance to register a logging handler.

### Attach to the root logger (captures everything)

```python
import logging
from fastapi import FastAPI
from fastapi_radar import Radar

app = FastAPI()
radar = Radar(app)
radar.create_tables()

# Capture all log records at DEBUG level and above
radar.attach_logger()
```

### Attach to a specific logger

```python
import logging
from fastapi import FastAPI
from fastapi_radar import Radar

app = FastAPI()
radar = Radar(app)
radar.create_tables()

# Only capture records from your application's logger
app_logger = logging.getLogger("myapp")
radar.attach_logger(logger=app_logger, level=logging.WARNING)
```

`attach_logger()` returns the `logging.Handler` instance in case you need to remove it later. The `level` parameter filters which records are stored (default: `logging.DEBUG`).

## Tracking Background Tasks

```python
from fastapi_radar import track_background_task

@track_background_task(radar.get_session)
def send_receipt(order_id: int): ...
```

## Reporting a Vulnerability

Please report security issues privately through [GitHub Security Advisories](https://github.com/doganarif/fastapi-radar/security/advisories/new), not in a public issue.

## Contributing

We welcome contributions! Please see our [Contributing Guide](https://github.com/doganarif/fastapi-radar/blob/main/CONTRIBUTING.md) for details.

### Development Setup

For contributors who want to modify the codebase:

1. Clone the repository:

```bash
git clone https://github.com/doganarif/fastapi-radar.git
cd fastapi-radar
```

2. Install development dependencies:

```bash
pip install -e ".[dev]"
```

3. (Optional) If modifying the dashboard UI:

```bash
cd fastapi_radar/dashboard
npm install
npm run dev  # For development with hot reload
# or
npm run build  # To rebuild the production bundle
```

4. Run the example apps:

```bash
# Example with SQL database
python example_app.py

# Example without SQL database (NoSQL/in-memory)
python example_nosql_app.py
```

## License

This project is licensed under the MIT License - see the [LICENSE](https://github.com/doganarif/fastapi-radar/blob/main/LICENSE) file for details.

## Acknowledgments

- Built with [FastAPI](https://fastapi.tiangolo.com/)
- Dashboard powered by [React](https://react.dev/)

<!-- arif-signature:start -->

---

Built by [Arif Dogan](https://arif.sh) - production AI and backend engineer.

I help SaaS teams ship production AI features, fast backends, and reliable developer tools.

[Work with me](https://arif.sh/work) | [Book a 30-min intro](https://calendar.superhuman.com/book/11SzDRA4zo8tuYoehO/A3kIl)

<!-- arif-signature:end -->
