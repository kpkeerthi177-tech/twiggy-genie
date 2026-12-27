"""API contract and safety tests. Run: python -m pytest"""
import os, tempfile
os.environ["TWIGGY_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
import pytest
from fastapi.testclient import TestClient
from backend import main

@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c

def auth(client, **profile):
    r = client.post("/api/eval/token", json=profile)
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}

def test_search_requires_auth(client):
    assert client.post("/api/search", json={}).status_code == 401

def test_diet_alias_and_unknown(client):
    h = auth(client, diet="Vegetarian")
    assert all(d["diet"] == "veg" for d in client.post("/api/search", headers=h, json={}).json())
    assert client.post("/api/eval/token", json={"diet": "vgan"}).status_code == 422

def test_allergen_blocked(client):
    h = auth(client, allergens=["Peanuts"])
    assert client.post("/api/cart/items", headers=h, json={"dish_id": "d4"}).status_code == 403

def test_order_confirmation(client):
    h, other = auth(client), auth(client)
    add = lambda: client.post("/api/cart/items", headers=h, json={"dish_id": "d6"})
    preview = lambda: client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    place = lambda cid, who=h: client.post("/api/orders", headers=who, json={"confirmation_id": cid}).status_code
    add(); stale = preview(); add()
    assert place(stale) == 409              # cart changed after approval
    cid = preview()
    assert place(cid, other) == 409         # someone else's confirmation
    assert place(cid) == 200
    assert place(cid) == 409                # replay

def test_csv_false_strings_fail_closed(tmp_path, monkeypatch):
    (tmp_path/"restaurants.csv").write_text("id,name,city,is_open\nx,X,Bengaluru,false\n")
    (tmp_path/"dishes.csv").write_text("id,restaurant_id,name,is_veg,price,allergens\ny,x,Fish,False,10,fish\n")
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "DB_PATH", tmp_path/"t.db")
    main.init_db()
    with main.db() as c:
        assert c.execute("SELECT diet FROM dishes").fetchall()[0][0] == "nonveg"
        assert c.execute("SELECT is_open FROM restaurants").fetchone()[0] == 0

def test_agent_memory_and_no_self_ordering(client, monkeypatch):
    seen = []
    script = iter([
        [{"type":"tool_use","id":"1","name":"add_to_cart","input":{"dish_id":"d6"}},
         {"type":"tool_use","id":"2","name":"preview_order","input":{}},
         {"type":"tool_use","id":"3","name":"place_order","input":{}}],
        [{"type":"text","text":"Please confirm."}],
        [{"type":"text","text":"Yes."}],
    ])
    def fake(system, messages):
        seen.append(str(messages)); return {"content": next(script)}
    monkeypatch.setattr(main.agent, "call_model", fake)
    h = auth(client)
    out = client.post("/api/chat", headers=h, json={"message":"order idli"}).json()
    assert out["preview"]["confirmation_id"] not in seen[1]   # model never sees the ID
    assert client.get("/api/orders", headers=h).json() == []  # nothing placed
    client.post("/api/chat", headers=h, json={"message":"thanks"})
    assert "order idli" in seen[2]

def test_simulator_and_ui(client):
    h = auth(client)
    client.post("/api/cart/items", headers=h, json={"dish_id":"d6"})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    oid = client.post("/api/orders", headers=h, json={"confirmation_id":cid}).json()["order_id"]
    main.advance_orders(0)
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "DELIVERED"
    assert client.get("/ui/").status_code == 200

# ---- end-to-end and security ----
import json, time

def signup(client, email, **profile):
    main.HITS.clear()
    body = {"name": "T", "email": email, "password": "password123", "profile": profile}
    r = client.post("/api/auth/signup", json=body); assert r.status_code == 200, r.text
    r = client.post("/api/auth/login", json={"email": email.upper(), "password": "password123"})
    return {"Authorization": "Bearer " + r.json()["token"]}

def test_end_to_end_with_approval(client):
    h, other = signup(client, "a@x.com"), signup(client, "b@x.com")
    assert client.put("/api/profile", headers=h, json={"diet": "veg", "allergens": ["peanuts"]}).status_code == 200
    assert client.get("/api/restaurants", headers=h).json()
    dish = client.post("/api/search", headers=h, json={"query": "idli"}).json()[0]
    client.post("/api/cart/items", headers=h, json={"dish_id": dish["id"]})
    with main.db() as c: c.execute("UPDATE dishes SET price=500 WHERE id=?", (dish["id"],))
    assert client.put(f"/api/cart/items/{dish['id']}", headers=h, json={"quantity": 5}).json()["total"] == 2500
    pv = client.post("/api/orders/preview", headers=h).json()
    cid = {"confirmation_id": pv["confirmation_id"]}
    assert pv["requires_approval"]
    assert client.post("/api/orders", headers=h, json=cid).status_code == 403
    assert client.post("/api/orders/approve", headers=other, json={**cid, "amount": 2500, "password": "password123"}).status_code == 409
    assert client.post("/api/orders/approve", headers=h, json={**cid, "amount": 100, "password": "password123"}).status_code == 409
    assert client.post("/api/orders/approve", headers=h, json={**cid, "amount": 2500, "password": "password123"}).status_code == 200
    client.put(f"/api/cart/items/{dish['id']}", headers=h, json={"quantity": 6})
    assert client.post("/api/orders", headers=h, json=cid).status_code == 409   # cart changed
    pv = client.post("/api/orders/preview", headers=h).json()
    cid = {"confirmation_id": pv["confirmation_id"]}
    assert client.post("/api/orders", headers=h, json=cid).status_code == 403   # approval not carried over
    client.post("/api/orders/approve", headers=h, json={**cid, "amount": 3000, "password": "password123"})
    oid = client.post("/api/orders", headers=h, json=cid).json()["order_id"]
    assert client.post("/api/orders", headers=h, json=cid).status_code == 409   # replay
    assert client.get(f"/api/orders/{oid}", headers=other).status_code == 404
    assert client.post(f"/api/orders/{oid}/cancel", headers=other).status_code == 404
    assert client.post(f"/api/orders/{oid}/cancel", headers=h).status_code == 200
    assert client.post(f"/api/orders/{oid}/cancel", headers=h).status_code == 409

def test_expiry_logout_validation(client):
    h = signup(client, "c@x.com")
    client.post("/api/cart/items", headers=h, json={"dish_id": "d5"})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    with main.db() as c: c.execute("UPDATE confirmations SET expires_at=0 WHERE id=?", (cid,))
    assert client.post("/api/orders", headers=h, json={"confirmation_id": cid}).status_code == 409
    assert client.post("/api/cart/items", headers=h, json={"dish_id": "d5", "quantity": -1}).status_code == 422
    assert client.post("/api/auth/signup", json={"name": "x", "email": "bad", "password": "1"}).status_code == 422
    client.post("/api/auth/logout", headers=h)
    assert client.get("/api/profile", headers=h).status_code == 401

def test_eval_key_and_rate_limit(client, monkeypatch):
    main.HITS.clear()
    monkeypatch.setenv("EVAL_KEY", "s3cret")
    assert client.post("/api/eval/token", json={}).status_code == 403
    assert client.post("/api/eval/token", json={}, headers={"X-Eval-Key": "s3cret"}).status_code == 200
    monkeypatch.setenv("AUTH_RATE_LIMIT", "1")
    body = {"email": "no@x.com", "password": "nope"}
    assert [client.post("/api/auth/login", json=body).status_code for _ in range(2)] == [401, 429]
    main.HITS.clear()

def test_agent_cancel_needs_button_and_errors(client, monkeypatch):
    h = auth(client)
    client.post("/api/cart/items", headers=h, json={"dish_id": "d6"})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    oid = client.post("/api/orders", headers=h, json={"confirmation_id": cid}).json()["order_id"]
    script = iter([[{"type": "tool_use", "id": "1", "name": "propose_cancel", "input": {"order_id": oid}}],
                   [{"type": "text", "text": "Press the button."}]])
    monkeypatch.setattr(main.agent, "call_model", lambda s, m: {"content": next(script)})
    assert client.post("/api/chat", headers=h, json={"message": "cancel it"}).json()["cancel_order_id"] == oid
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "PLACED"
    monkeypatch.undo()
    def boom(*a, **k): raise main.agent.requests.Timeout()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x"); monkeypatch.setattr(main.agent.requests, "post", boom)
    assert client.post("/api/chat", headers=h, json={"message": "hi"}).status_code == 504

def test_history_persists_and_is_private(client, monkeypatch):
    h, other = auth(client), auth(client)
    monkeypatch.setattr(main.agent, "call_model", lambda s, m: {"content": [{"type": "text", "text": "Noted."}]})
    client.post("/api/chat", headers=h, json={"message": "I like it spicy"})
    with TestClient(main.app) as restarted:          # history comes from the database
        assert restarted.get("/api/chat/history", headers=h).json()[0]["text"] == "I like it spicy"
    assert client.get("/api/chat/history", headers=other).json() == []
    client.delete("/api/chat/history", headers=h)
    assert client.get("/api/chat/history", headers=h).json() == []

def test_allergen_synonyms_and_jain(client):
    h = auth(client, allergens=["peanut"])
    assert client.post("/api/cart/items", headers=h, json={"dish_id": "d4"}).status_code == 403
    jain = client.post("/api/search", headers=auth(client, diet="jain"), json={}).json()
    assert jain and all(d["is_jain"] and d["diet"] == "veg" for d in jain)

# Synthetic rows that exist only to exercise the validator; never loaded by the app.
@pytest.mark.parametrize("change", [{"price": -1}, {"price": "nan"}, {"restaurant_id": "zz"}, {"name": ""}, {"allergens": None}])
def test_dataset_rejected(change):
    r = [{"id": "r", "name": "R", "city": "C"}]
    d = {"id": "d", "restaurant_id": "r", "name": "D", "price": 10, "allergens": []}
    main.validate_dataset(r, [d])
    with pytest.raises(ValueError):
        main.validate_dataset(r, [{**d, **change}])

def test_token_expires(client, monkeypatch):
    monkeypatch.setenv("TOKEN_TTL_HOURS", "0")
    assert client.get("/api/profile", headers=auth(client)).status_code == 401

def test_city_and_unavailable_items(client):
    r = client.post("/api/cart/items", headers=auth(client, city="Delhi"), json={"dish_id": "d6"})
    assert r.status_code == 409
    h = auth(client)
    client.post("/api/cart/items", headers=h, json={"dish_id": "d6"})
    client.put("/api/profile", headers=h, json={"city": "Delhi"})
    cart = client.get("/api/cart", headers=h).json()
    assert cart["items"] == [] and cart["unavailable"][0]["dish_id"] == "d6"

def test_errors_do_not_echo_input_or_crash(client):
    r = client.post("/api/auth/signup", json={"name": "a", "email": "bad", "password": "hunter2"})
    assert r.status_code == 422 and "hunter2" not in r.text
    r = client.post("/api/eval/token", content='{"budget":NaN}', headers={"content-type": "application/json"})
    assert r.status_code == 422

def test_dataset_formats(client):
    assert main.parse_list("['Peanuts', 'Dairy']") == ["peanuts", "dairy"]
    assert main.DIETS["vegan"] == "veg"
    rows = [{"id": "r", "name": "R", "city": "C"}]
    with pytest.raises(ValueError):
        main.validate_dataset({"restaurants": rows}, [])
    with pytest.raises(ValueError):
        main.validate_dataset(rows, [{"id": "d", "restaurant_id": "r", "name": "D", "price": 1, "allergens": 5}])

def test_failure_after_tool_keeps_turn(client, monkeypatch):
    h = auth(client)
    script = iter([[{"type": "tool_use", "id": "1", "name": "add_to_cart", "input": {"dish_id": "d1"}}]])
    def fake(system, messages):
        for content in script: return {"content": content}
        raise main.HTTPException(504, "The AI service timed out")
    monkeypatch.setattr(main.agent, "call_model", fake)
    r = client.post("/api/chat", headers=h, json={"message": "add it"})
    assert r.status_code == 200 and "check your cart" in r.json()["reply"]
    assert len(r.json()["cart"]["items"]) == 1 and client.get("/api/chat/history", headers=h).json()

# ---- approval second factor ----
def big_preview(client, h):
    client.delete("/api/cart", headers=h)
    for dish in ("d5", "d6"):
        client.post("/api/cart/items", headers=h, json={"dish_id": dish, "quantity": 20})
    with main.db() as c: c.execute("UPDATE restaurants SET is_open=1 WHERE name!='Closed Demo Kitchen'")
    p = client.post("/api/orders/preview", headers=h).json()
    assert p["requires_approval"], p
    return p["confirmation_id"], p["cart"]["total"]

@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "a.db")
    main.HITS.clear(); main.init_db()

def test_token_alone_cannot_approve(client, fresh):
    h = signup(client, "p@x.com")
    cid, total = big_preview(client, h)
    body = {"confirmation_id": cid, "amount": total}
    assert client.post("/api/orders/approve", headers=h, json=body).status_code == 422
    for _ in range(5):
        main.HITS.clear()
        assert client.post("/api/orders/approve", headers=h, json={**body, "password": "guess"}).status_code == 403
    # five wrong guesses destroy the confirmation
    assert client.post("/api/orders/approve", headers=h, json={**body, "password": "password123"}).status_code == 409
    ev = auth(client)                                    # evaluation users have no password
    cid, total = big_preview(client, ev)
    r = client.post("/api/orders/approve", headers=ev, json={"confirmation_id": cid, "amount": total, "password": "x"})
    assert r.status_code == 403

def test_approval_is_bound_and_single_use(client, fresh):
    h = signup(client, "q@x.com")
    cid, total = big_preview(client, h)
    body = {"confirmation_id": cid, "amount": total, "password": "password123"}
    assert client.post("/api/orders/approve", headers=h, json=body).status_code == 200
    assert client.post("/api/orders/approve", headers=h, json=body).status_code == 409
    with main.db() as c:   # an approval must not carry over to altered order contents
        c.execute("UPDATE confirmations SET cart_json=cart_json||' ' WHERE id=?", (cid,))
    assert client.post("/api/orders", headers=h, json={"confirmation_id": cid}).status_code == 403

def test_every_api_endpoint_needs_auth(client):
    public = {"/api/auth/signup", "/api/auth/login", "/api/eval/token"}
    checked = 0
    for path, ops in main.app.openapi()["paths"].items():
        if not path.startswith("/api/") or path in public: continue
        for method in ops:
            main.HITS.clear()
            url = path.replace("{dish_id}", "x").replace("{restaurant_id}", "x").replace("{order_id}", "x")
            r = client.request(method.upper(), url, json={"confirmation_id": "x", "amount": 1, "password": "x",
                                                          "dish_id": "x", "quantity": 1, "message": "x"})
            assert r.status_code == 401, (method, path, r.status_code)
            checked += 1
    assert checked >= 20

def test_long_chat_sends_no_stale_thinking(client, monkeypatch):
    """Offline model of the API's prefix rule: thinking may appear only in the turn in progress."""
    def fake(system, messages):
        start = max(i for i, m in enumerate(messages) if m["role"] == "user" and isinstance(m["content"], str))
        old = [b["type"] for m in messages[:start] if isinstance(m["content"], list) for b in m["content"]]
        assert "thinking" not in old
        think = {"type": "thinking", "thinking": "", "signature": "s"}
        if messages[-1]["content"] == "go":
            return {"content": [think, {"type": "tool_use", "id": str(len(messages)), "name": "view_cart", "input": {}}]}
        assert messages[-2]["content"][0]["type"] == "thinking"   # kept inside the tool loop
        return {"content": [think, {"type": "text", "text": "ok"}]}
    monkeypatch.setattr(main.agent, "call_model", fake)
    h = auth(client)
    for _ in range(9):
        assert client.post("/api/chat", headers=h, json={"message": "go"}).status_code == 200
