"""
Twiggy Genie MCP server.
Run: TWIGGY_API=http://127.0.0.1:8000 python -m mcp_server.server
The connected MCP client must pass Authorization: Bearer <user-token>.
"""
import os, requests
from urllib.parse import quote
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp import Context

API=os.getenv("TWIGGY_API","http://127.0.0.1:8000")
mcp=FastMCP("Twiggy Genie", stateless_http=True, host=os.getenv("MCP_HOST","127.0.0.1"),
            port=int(os.getenv("MCP_PORT","8001")))

def call(ctx, method, path, payload=None):
    request=ctx.request_context.request
    auth=request.headers.get("authorization","")
    if not auth.lower().startswith("bearer "):
        raise ValueError("Provide a user bearer token in the Authorization header.")
    try: r=requests.request(method,API+path,json=payload,headers={"Authorization":auth},timeout=20)
    except requests.RequestException: raise ValueError("Commerce API is unreachable.")
    if r.status_code>=400: raise ValueError(f"Commerce API error {r.status_code}: {r.text}")
    return r.json()

@mcp.tool()
def search_restaurants(ctx: Context, city: str="", cuisine: str="") -> dict:
    """Find restaurants in the authenticated user's city."""
    data=call(ctx,"GET","/api/restaurants")
    if city: data=[x for x in data if x["city"].lower()==city.lower()]
    if cuisine: data=[x for x in data if cuisine.lower() in x["cuisine"].lower()]
    return {"restaurants":data}

@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> dict:
    """Get dishes for a restaurant, filtered for the user's diet and allergens."""
    return call(ctx,"GET",f"/api/menu/{quote(restaurant_id,safe='')}")

@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: int=1) -> dict:
    """Add a safe dish to the authenticated user's cart."""
    return call(ctx,"POST","/api/cart/items",{"dish_id":dish_id,"quantity":quantity})

@mcp.tool()
def view_cart(ctx: Context) -> dict:
    """View the current user's cart and total."""
    return call(ctx,"GET","/api/cart")

@mcp.tool()
def preview_order(ctx: Context) -> dict:
    """Create a five-minute confirmation ID. Always show cart and wait for user yes."""
    return call(ctx,"POST","/api/orders/preview",{})

@mcp.tool()
def place_order(ctx: Context, confirmation_id: str) -> dict:
    """Place an order only with the valid confirmation ID returned by preview_order after user approval."""
    return call(ctx,"POST","/api/orders",{"confirmation_id":confirmation_id})

@mcp.tool()
def track_order(ctx: Context, order_id: str) -> dict:
    """Track an order belonging to the authenticated user."""
    return call(ctx,"GET",f"/api/orders/{quote(order_id,safe='')}")

@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> dict:
    """Cancel an eligible order belonging to the authenticated user."""
    return call(ctx,"POST",f"/api/orders/{quote(order_id,safe='')}/cancel",{})

if __name__=="__main__":
    mcp.run(transport="streamable-http")
