# Testing report (V8), 27 December 2026

## Run on this version
- Backend logic with stand-in FastAPI/Pydantic stubs and real SQLite (no HTTP, no real validation): passed.
  Covered: orders at 1999/2000/2001, replay, other-user access, cancel, peanut block, Jain filter,
  cuisine search, agent cart update and step limit (scripted model).
- JavaScript syntax check of the frontend: passed.

## Owner's local run (read from the uploaded pytest cache, Python 3.11)
- 27 tests collected, no failures recorded. Re-run `python -m pytest` to confirm.

## NOT run by the assistant (no network, so packages could not be installed)
- `tests/mcp_smoke.py`, `tests/ui_smoke.js`, any browser check.
  The V7 report recorded these as passing; that does not prove V8 passes.
- Docker build and Compose, MCP Inspector, real Anthropic calls, official dataset (not supplied).

## Limitations
- No separate home, register, dashboard, restaurant, food-detail, checkout or order-tracking pages; these are sections of existing screens.
- No delivery address entry. No change-password screen.
- Above ₹2,000 approval is password re-entry; evaluation users cannot approve.
- Rate limits are per process. Allergen synonyms are limited. Demo allergen data is illustrative.
- An existing database keeps the old demo Jain flags; delete it to reseed.
