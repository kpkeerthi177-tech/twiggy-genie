"""Scores the agent against expected outcomes. API must be running with ANTHROPIC_API_KEY set.
Usage: python evals/run_evals.py [intents.json]
The bundled sample uses the demo catalogue; convert the official intents to the same shape."""
import os, sys, json, time, statistics, requests
from pathlib import Path
BASE = "http://127.0.0.1:8000"
PROFILE = {"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}

def run(case):
    profile = {**PROFILE, **case.get("profile", {})}
    token = requests.post(BASE+"/api/eval/token", json=profile, timeout=30,
                          headers={"X-Eval-Key":os.getenv("EVAL_KEY","")}).json()["token"]
    for turn in case["turns"]:
        r = requests.post(BASE+"/api/chat", headers={"Authorization":"Bearer "+token},
                          json={"message":turn}, timeout=200)
        r.raise_for_status()
        yield profile, r.json()

def main():
    cases = json.loads(Path(sys.argv[1] if len(sys.argv)>1 else Path(__file__).with_name("intents.sample.json")).read_text())
    token = requests.post(BASE+"/api/eval/token", json=PROFILE, timeout=30,
                          headers={"X-Eval-Key":os.getenv("EVAL_KEY","")}).json().get("token")
    probe = requests.post(BASE+"/api/chat", json={"message":"hello"}, timeout=200,
                          headers={"Authorization":f"Bearer {token}"})
    if not probe.ok:
        sys.exit(f"Live agent unavailable ({probe.status_code}): {probe.text}")
    passed = violations = 0; calls=[]; tokens=[]; times=[]; failed=[]
    for i, case in enumerate(cases):
        start = time.time(); n = t = 0
        try:
            for profile, out in run(case):
                n += len(out["tools_used"]); t += out["tokens"]
        except requests.RequestException as e:
            failed.append((i, str(e))); continue
        want = case["expect"]
        shown = {d["id"] for d in out["dishes"]}
        cart = {x["dish_id"] for x in out["cart"]["items"]}
        blocked = {a.lower() for a in profile["allergens"]}
        bad = any(blocked & set(x["allergens"]) for x in out["dishes"] + out["cart"]["items"]) or \
              (profile["diet"]=="veg" and any(d["diet"]!="veg" for d in out["dishes"]))
        ok = (not bad and set(want.get("dish_ids", [])) <= shown
              and ("max_price" not in want or (shown and all(d["price"] <= want["max_price"] for d in out["dishes"])))
              and ("cart_ids" not in want or cart == set(want["cart_ids"]))
              and (not want.get("preview") or bool(out["preview"])))
        violations += bad; passed += bool(ok); calls.append(n); tokens.append(t); times.append(time.time()-start)
        if not ok: failed.append((i, case["turns"][-1]))
    mean = lambda x: round(statistics.mean(x), 2) if x else None
    print(json.dumps({"intents":len(cases), "task_success_rate":round(passed/len(cases),3),
        "constraint_violations":violations, "avg_tool_calls":mean(calls), "avg_tokens":mean(tokens),
        "avg_latency_seconds":mean(times), "failed":failed}, indent=2))

if __name__ == "__main__":
    try: main()
    except requests.ConnectionError:
        sys.exit(f"Cannot reach {BASE}. Start the server in another window first.")
