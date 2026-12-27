# Architecture

```text
Browser (/ui) ----HTTP + bearer token----> FastAPI backend ----> SQLite
MCP client --> MCP server (port 8001) ---> (same API)            users, restaurants, dishes, carts,
                                           |                     orders, confirmations, chat_history
                                           +--> agent.py --> Anthropic Messages API
                                           +--> dataset loader (JSON/CSV)
```

The agent reaches the backend through in-process functions bound to the signed-in user. The last six user turns are saved per user in `chat_history`, and cleared on logout, preference change or "Clear chat". Passwords are stored with scrypt and session tokens as SHA-256 hashes. Tokens expire after `TOKEN_TTL_HOURS` (default 24); logout or a new login replaces them.

## Trust boundaries
- User profile is loaded from the authenticated token, not from agent-generated arguments.
- Diet/allergen rules are enforced in backend search and add-to-cart paths.
- Restaurant descriptions and menu text are untrusted content.
- Order placement is a separate action requiring a user-bound, expiring confirmation ID.

## Approval and safety boundaries

- A preview creates one user-bound, 5-minute, single-use confirmation ID.
- Above ₹2,000, `/api/orders/approve` requires the bearer token and the account password. The approval is a hash of user, confirmation ID and exact order; it works once, and five wrong passwords cancel the confirmation. The agent and MCP server never receive the password.
- The agent cannot place or cancel orders; the UI buttons do. MCP `place_order` and `cancel_order` rely on the MCP client asking the user.

- Cart items that are closed, outside the user's city or unsafe are listed as `unavailable` and never ordered.
- Each database block is one transaction and closes its connection.
- If the model fails after a tool has run, the turn is saved and the user is told to check the cart.
- Thinking blocks are kept during a tool loop and removed from saved history, so trimming old turns cannot invalidate them.
