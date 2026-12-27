"""All eight MCP tools plus failure cases. Needs the API (8000) and MCP server (8001), demo menu."""
import asyncio, json, uuid, requests
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
API, URL = "http://127.0.0.1:8000", "http://127.0.0.1:8001/mcp"

def account():
    body = {"name": "M", "email": f"mcp{uuid.uuid4().hex}@x.com", "password": "password123"}
    return requests.post(API+"/api/auth/signup", json=body, timeout=10).json()["token"]

def token():
    return requests.post(API+"/api/eval/token", json={}, timeout=10).json()["token"]

async def session(tok, body):
    headers = {"Authorization": "Bearer "+tok} if tok else {}
    async with streamablehttp_client(URL, headers=headers) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            async def call(name, fail=False, **args):
                x = await s.call_tool(name, args)
                assert bool(x.isError) == fail, f"{name} {args}: {x.content[0].text}"
                print("ok", name, "(rejected)" if fail else "")
                return None if fail else json.loads(x.content[0].text)
            await body(s, call)

async def main():
    mine = account(); made = {}
    async def flow(s, call):
        assert len((await s.list_tools()).tools) == 8
        await call("search_restaurants"); await call("get_menu", restaurant_id="r3")
        await call("get_menu", True, restaurant_id="nope")
        await call("add_to_cart", True, dish_id="d6", quantity=0)
        await call("preview_order", True)                      # empty cart
        await call("add_to_cart", dish_id="d6"); await call("view_cart")
        await call("place_order", True, confirmation_id="forged")
        p = await call("preview_order")
        o = await call("place_order", confirmation_id=p["confirmation_id"])
        await call("place_order", True, confirmation_id=p["confirmation_id"])
        made["id"] = o["order_id"]
        await call("track_order", order_id=o["order_id"]); await call("cancel_order", order_id=o["order_id"])
        await call("cancel_order", True, order_id=o["order_id"])
        # Above 2,000: refused over MCP until the user approves outside it.
        await call("add_to_cart", dish_id="d5", quantity=20); await call("add_to_cart", dish_id="d6", quantity=20)
        p = await call("preview_order"); assert p["requires_approval"], p["cart"]["total"]
        await call("place_order", True, confirmation_id=p["confirmation_id"])
        bad = requests.post(API+"/api/orders/approve", timeout=10, headers={"Authorization": "Bearer "+mine},
                            json={"confirmation_id": p["confirmation_id"], "amount": p["cart"]["total"], "password": "guess"})
        assert bad.status_code == 403, bad.text     # the token alone cannot approve
        print("ok approve without password (rejected)")
        r = requests.post(API+"/api/orders/approve", timeout=10, headers={"Authorization": "Bearer "+mine},
                          json={"confirmation_id": p["confirmation_id"], "amount": p["cart"]["total"], "password": "password123"})
        assert r.ok, r.text
        await call("place_order", confirmation_id=p["confirmation_id"])
    async def stranger(s, call):
        await call("track_order", True, order_id=made["id"]); await call("cancel_order", True, order_id=made["id"])
    async def anonymous(s, call):
        await call("view_cart", True)
    async def bad_token(s, call):
        await call("view_cart", True)
    await session(mine, flow); await session(token(), stranger)
    await session(None, anonymous); await session("wrong", bad_token)
    print("MCP SMOKE PASSED")

asyncio.run(main())
