# Twiggy Genie — AI Engineer / Build

An implementation for the India AI Open Round 2 brief. It includes a FastAPI commerce API, SQLite data model, bearer-token user isolation, eight MCP tools, a browser UI, dataset import support, and an evaluation script.

## Status

Working on the demo menu: accounts, preferences, search, cart, ordering, extra approval above ₹2,000, history, tracking, cancellation, saved chat history, web UI and eight MCP tools.
Not verified: a live AI model, the official dataset, the image on `python:3.12-slim`, a public deployment. See `TESTING_REPORT.md`.

## Quick start

    python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    export ANTHROPIC_API_KEY=your-key                 # optional; PowerShell: $env:ANTHROPIC_API_KEY="your-key"
    uvicorn backend.main:app                          # web app: http://127.0.0.1:8000/ui/
    python -m mcp_server.server                       # second terminal, MCP on port 8001
    python evals/run_evals.py                         # third terminal, needs the key

Windows PowerShell (run one line at a time):

    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    $env:ANTHROPIC_API_KEY = (Read-Host "Paste your API key").Trim()
    .\.venv\Scripts\python.exe -m uvicorn backend.main:app

Run `.\.venv\Scripts\python.exe evals/run_evals.py` in a **second** window while the server is running.

## Settings and deployment

With Docker Compose (API and MCP server): `cp .env.example .env`, add your key, then `docker compose up --build`.

Variables are listed in `.env.example`. The app does not read `.env` by itself: use `set -a; . ./.env; set +a` or `docker run --env-file`.
`APP_ENV=production` disables the simulator tick endpoint, and disables `/api/eval/token` unless `EVAL_KEY` is set (send it as `X-Eval-Key`).

    docker build -t twiggy .
    docker run -p 8000:8000 --env-file .env -v twiggy-data:/app/storage twiggy

Run one instance (rate limits are in process) behind HTTPS. Behind a proxy, add `--proxy-headers --forwarded-allow-ips=<proxy>` to uvicorn. The image does not run the MCP server. Without Docker: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`, with `TWIGGY_DB` on persistent disk.

## Tests

`python -m pytest`. With the API and MCP server running on the demo menu, `RATE_LIMIT=1000`, and no `EVAL_KEY` or API key: `python tests/mcp_smoke.py` and `node tests/ui_smoke.js` (`npm i jsdom`).

## Setup

Python 3.11+ recommended.

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
pip install -r requirements.txt
uvicorn backend.main:app --reload
```

Open http://127.0.0.1:8000/docs for API documentation and http://127.0.0.1:8000/ for the API status.

The web app is at http://127.0.0.1:8000/ui/.

## Demo session

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token ^
  -H "Content-Type: application/json" ^
  -d "{\"diet\":\"veg\",\"allergens\":[\"peanuts\"],\"city\":\"Bengaluru\",\"budget\":500}"
```

Copy the returned token and send it as `Authorization: Bearer TOKEN` on authenticated API requests.

## Dataset

Put `restaurants.json` + `dishes.json` (or both `.csv`) in `data/`. It replaces the demo menu at startup. The whole dataset is rejected if ids are missing or duplicated, a dish points to an unknown restaurant, a name, city or price is missing or invalid, or the allergens field is absent. An empty allergens value means "none". Allergens may be a list or comma-separated text. Dishes are orderable only in the user's city, so city names must match the profile. Unknown diet is treated as non-vegetarian.

## MCP server

Start the API in one terminal. In another:

```bash
python -m mcp_server.server
```

The MCP endpoint is `http://127.0.0.1:8001/mcp` (change with `MCP_PORT`), served by the Streamable HTTP transport. Configure your MCP client to send the user's bearer token in the Authorization header. Verify the exact client configuration with MCP Inspector before submission.

## Evaluation

With the API running: `python evals/run_evals.py [intents.json]`

## Safety and order confirmation

- Search and add-to-cart enforce diet and allergen restrictions in backend code.
- The cart preview issues a random, user-bound confirmation ID valid for five minutes.
- `place_order` requires an unused, unexpired confirmation ID belonging to the same user.
- Orders above ₹2,000 need the account password re-entered to approve the exact amount (`/api/orders/approve`) before `place_order` accepts them.
- Restaurant description text is treated as untrusted data and is never executed as instructions.

## Project structure

```text
backend/       FastAPI commerce API and SQLite model
mcp_server/    MCP tools over Streamable HTTP
frontend/      Genie browser interface
evals/         agent evaluator
tests/         API, safety and smoke tests
data/          Put official dataset files here
```
