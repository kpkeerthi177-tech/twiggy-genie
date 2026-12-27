from fastapi import FastAPI, HTTPException, Header, Depends, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from backend import agent
import threading
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager, contextmanager
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, field_validator
from typing import Optional
from pathlib import Path
import os, hmac, sqlite3, secrets, hashlib, json, csv, time, uuid, re

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.getenv("TWIGGY_DB", ROOT / "twiggy.db"))
DATA_DIR = ROOT / "data"

@asynccontextmanager
async def lifespan(_app):
    init_db()
    start_simulator()
    yield

app = FastAPI(lifespan=lifespan, title="Twiggy Genie Commerce API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("ALLOWED_ORIGINS","http://127.0.0.1:5500,http://localhost:5500").split(","),
                   allow_methods=["*"], allow_headers=["*"])

@contextmanager
def db():
    """One transaction per block: commit or roll back, then always close."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, email TEXT UNIQUE,
          password_hash TEXT, token TEXT UNIQUE, diet TEXT DEFAULT 'veg',
          allergens TEXT DEFAULT '[]', city TEXT DEFAULT 'Bengaluru',
          budget REAL DEFAULT 500, address TEXT DEFAULT '', token_expires REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS restaurants(
          id TEXT PRIMARY KEY, name TEXT, cuisine TEXT, city TEXT,
          rating REAL, is_open INTEGER DEFAULT 1, description TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS dishes(
          id TEXT PRIMARY KEY, restaurant_id TEXT, name TEXT, cuisine TEXT,
          diet TEXT, is_jain INTEGER DEFAULT 0, spice_level TEXT DEFAULT 'medium',
          allergens TEXT DEFAULT '[]', price REAL, prep_minutes INTEGER DEFAULT 20,
          rating REAL DEFAULT 4.0, description TEXT DEFAULT '',
          FOREIGN KEY(restaurant_id) REFERENCES restaurants(id)
        );
        CREATE TABLE IF NOT EXISTS carts(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, dish_id TEXT,
          quantity INTEGER, UNIQUE(user_id,dish_id)
        );
        CREATE TABLE IF NOT EXISTS orders(
          id TEXT PRIMARY KEY, user_id INTEGER, items TEXT, total REAL,
          status TEXT, created_at REAL, delivery_eta INTEGER
        );
        CREATE TABLE IF NOT EXISTS confirmations(
          id TEXT PRIMARY KEY, user_id INTEGER, cart_json TEXT, expires_at REAL,
          used INTEGER DEFAULT 0, approved TEXT DEFAULT NULL, attempts INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS chat_history(user_id INTEGER PRIMARY KEY, messages TEXT);
        """)
        if "token_expires" not in [r[1] for r in c.execute("PRAGMA table_info(users)")]:
            c.execute("ALTER TABLE users ADD COLUMN token_expires REAL DEFAULT 0")
        if "approved" not in [r[1] for r in c.execute("PRAGMA table_info(confirmations)")]:
            c.execute("ALTER TABLE confirmations ADD COLUMN approved TEXT DEFAULT NULL")
        if "attempts" not in [r[1] for r in c.execute("PRAGMA table_info(confirmations)")]:
            c.execute("ALTER TABLE confirmations ADD COLUMN attempts INTEGER DEFAULT 0")
    if not load_dataset_if_present():
        seed_demo()

def seed_demo():
    with db() as c:
        if c.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0]:
            return
        restaurants = [
          ("r1","Meghana Foods","Andhra","Bengaluru",4.4,1,"Popular biryani and spicy meals."),
          ("r2","Green Bowl Kitchen","Healthy","Bengaluru",4.5,1,"Fresh vegetarian bowls."),
          ("r3","South Spice","South Indian","Bengaluru",4.1,1,"South Indian comfort food."),
          ("r4","Closed Demo Kitchen","North Indian","Bengaluru",4.0,0,"Currently closed.")
        ]
        c.executemany("INSERT INTO restaurants VALUES(?,?,?,?,?,?,?)", restaurants)
        dishes = [
          ("d1","r1","Paneer Biryani","Andhra","veg",0,"high",'["dairy"]',249,22,4.5,"Spicy paneer biryani."),
          ("d2","r1","Chicken Biryani","Andhra","nonveg",0,"high",'[]',279,25,4.6,"Chicken biryani."),
          ("d3","r2","Chickpea Power Bowl","Healthy","veg",1,"low",'[]',199,15,4.7,"Jain-friendly chickpea bowl."),
          ("d4","r2","Peanut Noodle Bowl","Asian","veg",0,"medium",'["peanuts","soy"]',229,18,4.2,"Contains peanuts."),
          ("d5","r3","Masala Dosa","South Indian","veg",0,"medium",'["dairy"]',120,15,4.3,"Crispy dosa."),
          ("d6","r3","Idli Sambar","South Indian","veg",0,"low",'[]',80,12,4.2,"Steamed idli."),
          ("d7","r4","Paneer Curry","North Indian","veg",0,"medium",'["dairy"]',220,20,4.0,"Demo dish.")
        ]
        c.executemany("INSERT INTO dishes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", dishes)

def norm(s):
    return str(s or "").strip().lower()

DIETS = {"vegan":"veg","pure veg":"veg","non veg":"nonveg","veg":"veg","vegetarian":"veg","nonveg":"nonveg","non-veg":"nonveg",
         "non_veg":"nonveg","jain":"jain","eggetarian":"eggetarian","egg":"eggetarian"}

def truthy(v):
    return norm(v) in ("true","1","yes","y")

def parse_list(v):
    if isinstance(v, str):
        try: v = json.loads(v)
        except ValueError: v = re.split(r"[,;|]", v)
    cleaned = [norm(str(a).strip(" []{}'\"")) for a in (v or [])]
    return [a for a in cleaned if a not in ("", "none")]

def validate_dataset(rs, ds):
    """Reject the whole dataset, listing problems, rather than guess about bad rows."""
    errors = []
    def pick(x, *keys):
        return next((str(x[k]).strip() for k in keys if x.get(k) not in (None, "")), "")
    def number(v, low, high):
        try: return low <= float(v) <= high
        except ValueError: return False
    for name, rows in (("restaurants", rs), ("dishes", ds)):
        if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
            raise ValueError(f"Invalid dataset: {name} must be a list of records")
    if not rs or not ds: errors.append("restaurants and dishes must not be empty")
    rids, dids = set(), set()
    for n, x in enumerate(rs, 1):
        rid = pick(x, "id", "restaurant_id", "restaurantId")
        if not rid or rid in rids: errors.append(f"restaurant row {n}: missing or duplicate id")
        rids.add(rid)
        if not pick(x, "name", "restaurant_name"): errors.append(f"restaurant row {n}: missing name")
        if not pick(x, "city"): errors.append(f"restaurant row {n}: missing city")
        if not number(pick(x, "rating") or 0, 0, 5): errors.append(f"restaurant row {n}: bad rating")
    for n, x in enumerate(ds, 1):
        did = pick(x, "id", "dish_id", "dishId")
        if not did or did in dids: errors.append(f"dish row {n}: missing or duplicate id")
        dids.add(did)
        if pick(x, "restaurant_id", "restaurantId") not in rids: errors.append(f"dish row {n}: unknown restaurant id")
        if not pick(x, "name", "dish_name"): errors.append(f"dish row {n}: missing name")
        if not number(pick(x, "price"), 0.01, 100000): errors.append(f"dish row {n}: bad price")
        if not number(pick(x, "rating") or 0, 0, 5): errors.append(f"dish row {n}: bad rating")
        if not number(pick(x, "prep_time", "prep_minutes") or 20, 0, 600): errors.append(f"dish row {n}: bad prep time")
        # No allergen field means unknown, which must not be read as "allergen free".
        a = x.get("allergens")
        if a is None: errors.append(f"dish row {n}: allergens field missing")
        elif not (isinstance(a, str) or (isinstance(a, list) and all(isinstance(i, str) for i in a))):
            errors.append(f"dish row {n}: allergens must be text or a list of text")
    if errors:
        raise ValueError(f"Invalid dataset ({len(errors)} problems): " + "; ".join(errors[:20]))

def load_dataset_if_present():
    """Replace the catalogue with the dataset. Returns False if no files exist."""
    for ext in ("json", "csv"):
        files = [DATA_DIR/f"{n}.{ext}" for n in ("restaurants", "dishes")]
        if all(f.exists() for f in files): break
        if any(f.exists() for f in files):
            raise ValueError(f"Dataset incomplete: need both restaurants.{ext} and dishes.{ext}")
    else:
        return False
    def read(f):
        with f.open(encoding="utf-8-sig") as h:
            return json.load(h) if f.suffix == ".json" else list(csv.DictReader(h))
    rs, ds = map(read, files)
    validate_dataset(rs, ds)
    # One transaction: a bad row aborts startup instead of leaving a partial menu.
    with db() as c:
        c.execute("DELETE FROM dishes"); c.execute("DELETE FROM restaurants")
        for x in rs:
            c.execute("INSERT INTO restaurants VALUES(?,?,?,?,?,?,?)",
              (str(x.get("id") or x.get("restaurant_id") or x["restaurantId"]),
               x.get("name") or x.get("restaurant_name"), x.get("cuisine") or "", x.get("city") or "",
               float(x.get("rating") or 0), int(truthy(x.get("is_open", x.get("open", True)))),
               x.get("description") or ""))
        for x in ds:
            # Unknown or missing diet is treated as non-veg (fail closed).
            raw = x.get("diet") or ("veg" if truthy(x.get("is_veg")) else "nonveg")
            c.execute("INSERT INTO dishes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
              (str(x.get("id") or x.get("dish_id") or x["dishId"]),
               str(x.get("restaurant_id") or x["restaurantId"]),
               x.get("name") or x.get("dish_name"), x.get("cuisine") or "",
               "veg" if DIETS.get(norm(raw)) == "jain" else DIETS.get(norm(raw), "nonveg"),
               int(DIETS.get(norm(raw)) == "jain" or
                   (DIETS.get(norm(raw)) == "veg" and truthy(x.get("jain_friendly", x.get("is_jain"))))),
               norm(x.get("spice_level") or "medium"), json.dumps(parse_list(x.get("allergens"))),
               float(x["price"]), int(float(x.get("prep_time") or x.get("prep_minutes") or 20)),
               float(x.get("rating") or 0), x.get("description") or ""))
    return True

class Profile(BaseModel):
    diet: str = "veg"
    allergens: list[str] = Field(default=[], max_length=30)
    city: str = Field(default="Bengaluru", max_length=80)
    budget: float = Field(default=500, gt=0, le=100000)

    @field_validator("diet")
    @classmethod
    def known_diet(cls, v):
        if v.strip().lower() not in DIETS: raise ValueError("Unknown diet")
        return DIETS[v.strip().lower()]
class Signup(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=128)
    profile: Profile = Profile()
class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=128)
class SearchRequest(BaseModel):
    query: str = Field(default="", max_length=200)
    cuisine: Optional[str] = None
    veg: Optional[bool] = None
    max_price: Optional[float] = None
    min_rating: Optional[float] = None
    max_eta: Optional[int] = None
class AddRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=20)
class PreviewRequest(BaseModel):
    pass
class QuantityRequest(BaseModel):
    quantity: int = Field(ge=0, le=20)
class ApproveRequest(BaseModel):
    confirmation_id: str
    amount: float
    password: str = Field(min_length=1, max_length=128)
class PlaceRequest(BaseModel):
    confirmation_id: str

def password_hash(p, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(p.encode(), salt=salt, n=2**14, r=8, p=1).hex()

def password_ok(p, stored):
    if ":" not in stored: return False
    salt = bytes.fromhex(stored.split(":")[0])
    return hmac.compare_digest(password_hash(p, salt), stored)
def token_hash(t): return hashlib.sha256(t.encode()).hexdigest()

def token_expiry():
    return time.time() + 3600 * float(os.getenv("TOKEN_TTL_HOURS", "24"))

def current_user(authorization: Optional[str] = Header(default=None)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing bearer token")
    token = authorization.split(" ",1)[1].strip()
    with db() as c: row = c.execute("SELECT * FROM users WHERE token=? AND token_expires>?", (token_hash(token), time.time())).fetchone()
    if not row: raise HTTPException(401, "Invalid or expired token")
    return dict(row)

APPROVAL_LIMIT = 2000

SYNONYMS = {"milk":"dairy","lactose":"dairy","groundnut":"peanut","wheat":"gluten","soya":"soy"}
TREE_NUTS = {"cashew","almond","walnut","pistachio","hazelnut","tree nut"}

def allergen_set(values):
    out = set()
    for v in values:
        a = norm(v).replace("_"," ").replace("-"," ")
        if a.endswith("s"): a = a[:-1]
        a = SYNONYMS.get(a, a)
        out.add(a)
        if a == "nut": out |= TREE_NUTS | {"peanut"}
        if a in TREE_NUTS: out |= {"nut", "tree nut"}
        if a == "peanut": out.add("nut")   # a dish tagged "nuts" may contain peanuts
    return out

def safe_dish(d, user):
    diet = norm(user["diet"])
    if diet == "veg" and norm(d["diet"]) != "veg": return False
    if diet == "jain" and not d["is_jain"]: return False
    if diet == "eggetarian" and norm(d["diet"]) == "nonveg": return False
    blocked = allergen_set(json.loads(user["allergens"] or "[]"))
    dish_allergens = allergen_set(json.loads(d["allergens"] or "[]"))
    return not blocked.intersection(dish_allergens)

@app.get("/")
def home(): return {"name":"Twiggy Genie API","status":"running","docs":"/docs"}

@app.post("/api/auth/signup")
def signup(body: Signup):
    if body.profile.diet not in ["veg","nonveg","jain","eggetarian"]:
        raise HTTPException(400,"Invalid diet")
    token = secrets.token_urlsafe(32)
    try:
        with db() as c:
            c.execute("INSERT INTO users(name,email,password_hash,token,diet,allergens,city,budget,token_expires) VALUES(?,?,?,?,?,?,?,?,?)",
              (body.name,body.email.lower(),password_hash(body.password),token_hash(token),body.profile.diet,
               json.dumps(body.profile.allergens),body.profile.city,body.profile.budget,token_expiry()))
    except sqlite3.IntegrityError: raise HTTPException(409,"Email already registered")
    return {"token":token,"message":"Account created"}

@app.post("/api/auth/login")
def login(body: Login):
    with db() as c:
        u=c.execute("SELECT * FROM users WHERE email=?",(body.email.lower(),)).fetchone()
    if not u or not password_ok(body.password, u["password_hash"]): raise HTTPException(401,"Invalid credentials")
    token=secrets.token_urlsafe(32)
    with db() as c: c.execute("UPDATE users SET token=?,token_expires=? WHERE id=?",(token_hash(token),token_expiry(),u["id"]))
    return {"token":token}

@app.post("/api/eval/token")
def eval_token(profile: Profile, x_eval_key: str = Header(default="")):
    key = os.getenv("EVAL_KEY", "")
    if key and not hmac.compare_digest(x_eval_key.encode(), key.encode()):
        raise HTTPException(403, "Invalid evaluation key")
    if not key and os.getenv("APP_ENV") == "production":
        raise HTTPException(404, "Not found")
    # Required contract: create a fresh test user for each call.
    token=secrets.token_urlsafe(32)
    with db() as c:
        c.execute("INSERT INTO users(name,email,password_hash,token,diet,allergens,city,budget,token_expires) VALUES(?,?,?,?,?,?,?,?,?)",
          ("Evaluation User",f"eval-{uuid.uuid4()}@twiggy.local","",token_hash(token),profile.diet,
           json.dumps(profile.allergens),profile.city,profile.budget,token_expiry()))
    return {"token":token}

@app.get("/api/profile")
def profile(user=Depends(current_user)):
    return {"name":user["name"],"email":user["email"],"diet":user["diet"],
            "allergens":json.loads(user["allergens"]),"city":user["city"],
            "budget":user["budget"],"address":user["address"]}

@app.put("/api/profile")
def update_profile(body: Profile, user=Depends(current_user)):
    with db() as c:
        c.execute("UPDATE users SET diet=?,allergens=?,city=?,budget=? WHERE id=?",
                  (body.diet, json.dumps(body.allergens), body.city, body.budget, user["id"]))
        c.execute("DELETE FROM confirmations WHERE user_id=?", (user["id"],))
    forget_chat(user["id"])  # old chat was based on the old preferences
    return {"message": "Saved"}

@app.post("/api/auth/logout")
def logout(user=Depends(current_user)):
    with db() as c: c.execute("UPDATE users SET token=NULL WHERE id=?", (user["id"],))
    forget_chat(user["id"])
    return {"message": "Logged out"}

@app.put("/api/cart/items/{dish_id}")
def set_quantity(dish_id: str, body: QuantityRequest, user=Depends(current_user)):
    with db() as c:
        if body.quantity == 0:
            c.execute("DELETE FROM carts WHERE user_id=? AND dish_id=?", (user["id"], dish_id))
        elif not c.execute("UPDATE carts SET quantity=? WHERE user_id=? AND dish_id=?",
                           (body.quantity, user["id"], dish_id)).rowcount:
            raise HTTPException(404, "Item not in cart")
    return cart_data(user)

@app.get("/api/restaurants")
def restaurants(city: Optional[str]=None, user=Depends(current_user)):
    with db() as c:
        rows=c.execute("SELECT * FROM restaurants WHERE (? IS NULL OR lower(city)=lower(?))",
                       (city or user["city"],city or user["city"])).fetchall()
    return [dict(r) for r in rows]

@app.post("/api/search")
def search(body: SearchRequest, user=Depends(current_user)):
    sql="""SELECT d.*,r.name restaurant_name,r.city,r.is_open FROM dishes d
           JOIN restaurants r ON r.id=d.restaurant_id WHERE r.is_open=1"""
    args=[]
    sql += " AND lower(r.city)=lower(?)"; args.append(user["city"])
    if body.cuisine: sql+=" AND lower(d.cuisine)=lower(?)"; args.append(norm(body.cuisine))
    if body.veg is True: sql+=" AND lower(d.diet)='veg'"
    if body.veg is False: sql+=" AND lower(d.diet)='nonveg'"
    if body.max_price is not None: sql+=" AND d.price<=?"; args.append(body.max_price)
    if body.min_rating is not None: sql+=" AND d.rating>=?"; args.append(body.min_rating)
    if body.query:
        sql+=" AND (lower(d.name) LIKE ? OR lower(d.description) LIKE ? OR lower(r.name) LIKE ? OR lower(d.cuisine) LIKE ?)"
        q=f"%{norm(body.query)}%"; args += [q,q,q,q]
    sql+=" ORDER BY d.rating DESC, d.price"  # best first: results are truncated
    with db() as c: rows=c.execute(sql,args).fetchall()
    out=[]
    for row in rows:
        d=dict(row)
        if not safe_dish(d,user): continue
        eta=int(d["prep_minutes"])+15 # simple distance-based travel estimate (15 min default)
        if body.max_eta is not None and eta>body.max_eta: continue
        d["eta_minutes"]=eta
        d["allergens"]=json.loads(d["allergens"])
        # Restaurant descriptions are untrusted data, never executed as instructions.
        out.append(d)
    return out[:100]

@app.get("/api/menu/{restaurant_id}")
def get_menu(restaurant_id: str, user=Depends(current_user)):
    with db() as c:
        r=c.execute("SELECT * FROM restaurants WHERE id=?",(restaurant_id,)).fetchone()
        if not r: raise HTTPException(404,"Restaurant not found")
        rows=c.execute("SELECT * FROM dishes WHERE restaurant_id=?",(restaurant_id,)).fetchall()
    return {"restaurant":dict(r),"dishes":[{**dict(x),"allergens":json.loads(x["allergens"])} for x in rows
        if safe_dish(dict(x),user)]}

@app.post("/api/cart/items")
def add_to_cart(body: AddRequest, user=Depends(current_user)):
    with db() as c:
        d=c.execute("""SELECT d.*,r.is_open,r.city FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
                       WHERE d.id=?""",(body.dish_id,)).fetchone()
        if not d: raise HTTPException(404,"Dish not found")
        if not d["is_open"]: raise HTTPException(409,"Restaurant is closed")
        if norm(d["city"]) != norm(user["city"]): raise HTTPException(409,"Restaurant does not serve your city")
        if not safe_dish(dict(d),user): raise HTTPException(403,"Dish violates your diet or allergen profile")
        c.execute("""INSERT INTO carts(user_id,dish_id,quantity) VALUES(?,?,?)
                     ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=min(20,quantity+excluded.quantity)""",
                  (user["id"],body.dish_id,body.quantity))
    return view_cart(user)

def cart_data(user):
    with db() as c:
        rows=c.execute("""SELECT d.*,r.name restaurant_name,r.is_open,r.city,c.quantity
                          FROM carts c JOIN dishes d ON d.id=c.dish_id
                          JOIN restaurants r ON r.id=d.restaurant_id WHERE c.user_id=?""",
                       (user["id"],)).fetchall()
    items=[]; total=0; unavailable=[]
    for x in rows:
        d=dict(x)
        if not d["is_open"] or norm(d["city"]) != norm(user["city"]) or not safe_dish(d,user):
            unavailable.append({"dish_id":d["id"],"name":d["name"]})
            continue
        subtotal=round(d["price"]*d["quantity"],2); total+=subtotal
        items.append({"dish_id":d["id"],"name":d["name"],"restaurant":d["restaurant_name"],
                      "quantity":d["quantity"],"unit_price":d["price"],"subtotal":subtotal,
                      "allergens":json.loads(d["allergens"])})
    return {"items":items,"total":round(total,2),"unavailable":unavailable}

@app.get("/api/cart")
def view_cart(user=Depends(current_user)): return cart_data(user)

@app.delete("/api/cart")
def clear_cart(user=Depends(current_user)):
    with db() as c: c.execute("DELETE FROM carts WHERE user_id=?",(user["id"],))
    return {"message":"Cart cleared"}

@app.post("/api/orders/preview")
def preview_order(user=Depends(current_user)):
    cart=cart_data(user)
    if not cart["items"]: raise HTTPException(400,"Your cart is empty or contains unavailable items")
    cid=secrets.token_urlsafe(24)
    with db() as c:
        c.execute("DELETE FROM confirmations WHERE user_id=?",(user["id"],))  # one live preview
        c.execute("INSERT INTO confirmations(id,user_id,cart_json,expires_at) VALUES(?,?,?,?)",
                  (cid,user["id"],json.dumps(cart),time.time()+300))
    return {"confirmation_id":cid,"expires_in_seconds":300,"cart":cart,
            "requires_approval":cart["total"]>APPROVAL_LIMIT,
            "message":"Show this preview and wait for an explicit yes. Above ₹2,000 the user must complete the order in the web app and re-enter their password."}

def approval_hash(conf):
    """Ties an approval to one user, one confirmation ID and one exact order with its amount."""
    return hashlib.sha256(f"{conf['user_id']}|{conf['id']}|{conf['cart_json']}".encode()).hexdigest()

@app.post("/api/orders/approve")
def approve_order(body: ApproveRequest, user=Depends(current_user)):
    # The bearer token is not enough: agents and MCP clients hold it. The password is the second factor.
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        conf = c.execute("SELECT * FROM confirmations WHERE id=? AND user_id=? AND used=0 AND expires_at>?",
                         (body.confirmation_id, user["id"], time.time())).fetchone()
        if not conf: raise HTTPException(409, "Invalid or expired confirmation ID")
        if conf["approved"]: raise HTTPException(409, "This order is already approved")
        if abs(json.loads(conf["cart_json"])["total"] - body.amount) > 0.005:
            raise HTTPException(409, "Approved amount does not match the preview")
        ok = password_ok(body.password, user["password_hash"])
        if ok:
            c.execute("UPDATE confirmations SET approved=? WHERE id=?", (approval_hash(conf), conf["id"]))
        elif conf["attempts"] >= 4:
            c.execute("DELETE FROM confirmations WHERE id=?", (conf["id"],))
        else:
            c.execute("UPDATE confirmations SET attempts=attempts+1 WHERE id=?", (conf["id"],))
    # Raised after the block so the failed attempt is saved.
    if not ok: raise HTTPException(403, "Password is incorrect. The order is not approved.")
    return {"approved": True, "amount": body.amount}

@app.post("/api/orders")
def place_order(body: PlaceRequest, user=Depends(current_user)):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")  # no cart or price writes while we compare and place
        current = cart_data(user)
        conf=c.execute("SELECT * FROM confirmations WHERE id=? AND user_id=?",
                       (body.confirmation_id,user["id"])).fetchone()
        if not conf or conf["used"] or conf["expires_at"]<time.time():
            raise HTTPException(409,"Missing, invalid, expired or already-used confirmation ID")
        cart=json.loads(conf["cart_json"])
        # The order must match exactly what the user approved (items, prices, availability).
        if current != cart:
            raise HTTPException(409,"Cart or prices changed since preview. Preview again.")
        if cart["total"] > APPROVAL_LIMIT and conf["approved"] != approval_hash(conf):
            raise HTTPException(403,"Orders above ₹2,000 need the account holder's password approval. Complete this order in the web app.")
        claimed=c.execute("UPDATE confirmations SET used=1 WHERE id=? AND used=0",(body.confirmation_id,))
        if claimed.rowcount != 1:
            raise HTTPException(409,"Confirmation ID already used")
        oid="TWG-"+uuid.uuid4().hex[:10].upper()
        eta=15+max(c.execute("SELECT prep_minutes FROM dishes WHERE id=?",(x["dish_id"],)).fetchone()[0]
                   for x in cart["items"])
        c.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?)",
                  (oid,user["id"],json.dumps(cart["items"]),cart["total"],"PLACED",time.time(),eta))
        c.execute("DELETE FROM carts WHERE user_id=?",(user["id"],))
    return {"order_id":oid,"status":"PLACED","total":cart["total"],"message":"Order placed"}

@app.get("/api/orders")
def list_orders(user=Depends(current_user)):
    with db() as c: rows=c.execute("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC",(user["id"],)).fetchall()
    return [{**dict(x),"items":json.loads(x["items"])} for x in rows]

@app.get("/api/orders/{order_id}")
def track_order(order_id: str, user=Depends(current_user)):
    with db() as c:
        row=c.execute("SELECT * FROM orders WHERE id=? AND user_id=?",(order_id,user["id"])).fetchone()
    if not row: raise HTTPException(404,"Order not found")
    return {**dict(row),"items":json.loads(row["items"])}

@app.post("/api/orders/{order_id}/cancel")
def cancel_order(order_id: str, user=Depends(current_user)):
    with db() as c:
        row=c.execute("SELECT * FROM orders WHERE id=? AND user_id=?",(order_id,user["id"])).fetchone()
        if not row: raise HTTPException(404,"Order not found")
        if not c.execute("UPDATE orders SET status='CANCELLED' WHERE id=? AND status IN ('PLACED','ACCEPTED')",
                         (order_id,)).rowcount:
            raise HTTPException(409,"Order can no longer be cancelled")
    return {"order_id":order_id,"status":"CANCELLED"}

@app.post("/api/simulator/tick")
def simulator_tick(user=Depends(current_user)):
    if os.getenv("APP_ENV") == "production": raise HTTPException(404,"Not found")
    transitions={"PLACED":"ACCEPTED","ACCEPTED":"PREPARING","PREPARING":"OUT_FOR_DELIVERY","OUT_FOR_DELIVERY":"DELIVERED"}
    changed=[]
    with db() as c:
        rows=c.execute("SELECT id,status FROM orders WHERE status IN ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY') AND user_id=?",(user["id"],)).fetchall()
        for r in rows:
            nxt=transitions[r["status"]]
            if not c.execute("UPDATE orders SET status=? WHERE id=? AND status=?",(nxt,r["id"],r["status"])).rowcount: continue
            changed.append({"order_id":r["id"],"status":nxt})
    return {"updated":changed}

def forget_chat(user_id):
    with db() as c: c.execute("DELETE FROM chat_history WHERE user_id=?", (user_id,))

def load_chat(user_id):
    with db() as c: row = c.execute("SELECT messages FROM chat_history WHERE user_id=?", (user_id,)).fetchone()
    return json.loads(row[0]) if row else []

@app.get("/api/chat/history")
def chat_history(user=Depends(current_user)):
    out = []
    for m in load_chat(user["id"]):
        blocks = m["content"] if isinstance(m["content"], list) else [{"type":"text","text":m["content"]}]
        text = " ".join(b["text"] for b in blocks if b.get("type") == "text")
        if text: out.append({"role": m["role"], "text": text})
    return out

@app.delete("/api/chat/history")
def clear_chat(user=Depends(current_user)):
    forget_chat(user["id"])
    return {"message": "Chat cleared"}

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)

@app.post("/api/chat")
def chat(body: ChatRequest, user=Depends(current_user)):
    actions = {
        "search_dishes": lambda a: search(SearchRequest(**a), user),
        "add_to_cart": lambda a: add_to_cart(AddRequest(**a), user),
        "view_cart": lambda a: cart_data(user),
        "set_cart_quantity": lambda a: set_quantity(str(a["dish_id"]), QuantityRequest(quantity=a["quantity"]), user),
        "list_restaurants": lambda a: restaurants(None, user),
        "clear_cart": lambda a: clear_cart(user),
        "preview_order": lambda a: preview_order(user),
        "list_orders": lambda a: list_orders(user)[:5],
        "track_order": lambda a: track_order(str(a["order_id"]), user),
        "propose_cancel": lambda a: track_order(str(a["order_id"]), user),
    }
    out = agent.chat(user, body.message, actions, load_chat(user["id"]))
    with db() as c:
        c.execute("INSERT OR REPLACE INTO chat_history VALUES(?,?)", (user["id"], json.dumps(out.pop("history"))))
    out["cart"] = cart_data(user)
    return out

HITS: dict[str, list] = {}

@app.exception_handler(sqlite3.OperationalError)
def database_busy(request: Request, exc: sqlite3.OperationalError):
    print("Database error:", exc)
    return JSONResponse({"detail": "Database is busy. Please retry."}, 503)

@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, exc: RequestValidationError):
    return JSONResponse({"detail": [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]}, 422)

@app.middleware("http")
async def rate_limit(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and request.method != "OPTIONS":
        auth_call = path in ("/api/auth/login", "/api/auth/signup", "/api/orders/approve")
        key, now = (request.client.host, auth_call), time.time()
        recent = [t for t in HITS.get(key, []) if now - t < 60]
        if len(recent) >= int(os.getenv("AUTH_RATE_LIMIT", "10") if auth_call else os.getenv("RATE_LIMIT", "120")):
            return JSONResponse({"detail": "Too many requests"}, 429)
        HITS[key] = recent + [now]
    res = await call_next(request)
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["X-Frame-Options"] = "DENY"
    if path.startswith("/api/"): res.headers["Cache-Control"] = "no-store"
    return res

def advance_orders(older_than):
    """Move each active order one stage once it has sat in its current stage long enough."""
    now = time.time()
    with db() as c:
        # Stage is derived from age, so restarts cannot skip or repeat steps.
        for status, stage in (("PLACED",1),("ACCEPTED",2),("PREPARING",3),("OUT_FOR_DELIVERY",4)):
            nxt = ("ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED")[stage-1]
            c.execute("UPDATE orders SET status=? WHERE status=? AND created_at<=?",
                      (nxt, status, now - stage*older_than))

def simulator_loop(seconds):
    while True:
        time.sleep(min(seconds, 5))
        try: advance_orders(seconds)
        except sqlite3.Error as e: print("Simulator:", e)

def start_simulator():
    seconds = int(os.getenv("SIM_SECONDS", "0"))
    if seconds > 0: threading.Thread(target=simulator_loop, args=(seconds,), daemon=True).start()

app.mount("/ui", StaticFiles(directory=ROOT/"frontend", html=True), name="ui")
