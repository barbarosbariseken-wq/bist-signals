"""Deneme: tavandaki/tabandaki hisselerde bid_size/ask_size ne sıklıkta güncelleniyor? Oturumsuz (gecikmeli) bağlantı; fiyat/lot değeri yazdırılmaz."""
import json, random, re, string, time, requests, websocket, devre
r = requests.post("https://scanner.tradingview.com/turkey/scan", json={"columns": ["name", "close", "change", "volume"], "range": [0, 900], "sort": {"sortBy": "volume", "sortOrder": "desc"}}, timeout=20).json()["data"]
D = [(x["d"][0], x["d"][1], x["d"][2]) for x in r]
kil = [s for s, p, c in D if devre.kilit(p, c)][:16]; ser = [s for s, p, c in D if s not in kil][:8]
A, B = kil[::2], kil[1::2]
print("kilitli", len(kil), "serbest", len(ser))
F = ["lp", "bid", "ask", "bid_size", "ask_size", "volume", "current_session", "update_mode", "lp_time", "rt-update-time"]
pk = lambda m, p: (lambda j: f"~m~{len(j)}~m~{j}")(json.dumps({"m": m, "p": p}, separators=(",", ":")))
def ac(syms, sess_fields=F):
    ws = websocket.create_connection("wss://data.tradingview.com/socket.io/websocket", header=["Origin: https://www.tradingview.com"], timeout=2)
    q = "qs_" + "".join(random.choice(string.ascii_lowercase) for _ in range(12))
    ws.send(pk("set_auth_token", ["unauthorized_user_token"])); ws.send(pk("quote_create_session", [q])); ws.send(pk("quote_set_fields", [q] + sess_fields)); ws.send(pk("quote_add_symbols", [q] + ["BIST:" + s for s in syms]))
    return ws, q
def oku(ws, sure, G, her=None):
    t0 = time.time(); son = 0
    while time.time() - t0 < sure:
        if her and time.time() - son > 5: son = time.time(); her()
        try: h = ws.recv()
        except websocket.WebSocketTimeoutException: continue
        for par in re.split(r"~m~\d+~m~", h):
            if par.startswith("~h~"): ws.send(f"~m~{len(par)}~m~{par}"); continue
            try: j = json.loads(par)
            except Exception: continue
            if j.get("m") == "qsd":
                d = j["p"][1]; s = d["n"].replace("BIST:", ""); z = G.setdefault(s, {"mesaj": 0, "lotmsj": 0, "lotdeg": 0, "hacdeg": 0, "v": {}}); v = d.get("v", {})
                z["mesaj"] += 1
                for k in ("bid_size", "ask_size"):
                    if v.get(k) is not None:
                        z["lotmsj"] += 1; z["lotdeg"] += k in z["v"] and z["v"][k] != v[k]
                if "volume" in v: z["hacdeg"] += "volume" in z["v"] and z["v"]["volume"] != v["volume"]
                z["v"].update({k: x for k, x in v.items() if x is not None})
            elif j.get("m") not in (None, "quote_completed"): print("mesaj", j.get("m"), str(j)[:120])
ws, q = ac(kil + ser); G = {}
def taze():
    L = ["BIST:" + s for s in A]; ws.send(pk("quote_remove_symbols", [q] + L)); ws.send(pk("quote_add_symbols", [q] + L))
oku(ws, 240, G, taze)
ws2, q2 = ac(kil + ser); G2 = {}; oku(ws2, 12, G2)
for ad, L in (("tazelenen kilitli", A), ("tazelenmeyen kilitli", B), ("serbest", ser)):
    print("==", ad)
    for i, s in enumerate(L):
        z, y = G.get(s, {}), G2.get(s, {}).get("v", {})
        v = z.get("v", {}); f = lambda k: None if not v.get(k) or not y.get(k) else round(y[k] / v[k], 3)
        print(i, {k: z.get(k) for k in ("mesaj", "lotmsj", "lotdeg", "hacdeg")}, "alanlar", sorted(k for k in v), "yeni bağlantı/eski oranı bid", f("bid_size"), "ask", f("ask_size"), v.get("update_mode"), v.get("current_session"))
