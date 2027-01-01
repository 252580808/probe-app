#!/usr/bin/env python3
"""Dexploit shadow: hourly pool screen + WS subscribe + anomaly record-only.
Pure stdlib. Key from env DEXPLOIT_API_KEY only. No TG, no buying.
Screen: age>24h, mcap 10k-300k USD, vol24h>=1000 USD. Only qualified pools saved.
"""
import base64, collections, hashlib, json, os, socket, ssl, struct, sys
import threading, time, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "3000"))
KEY = os.environ.get("DEXPLOIT_API_KEY", "")
DATA_DIR = os.environ.get("DATA_DIR", "/tmp/dexploit-shadow")
SCREEN_INTERVAL = int(os.environ.get("SCREEN_INTERVAL_SEC", "3600"))
# trigger thresholds (record-only, tunable)
TRIG_COUNT = int(os.environ.get("TRIG_COUNT_1M", "10"))
TRIG_NET_SOL = float(os.environ.get("TRIG_NET_SOL_1M", "2"))
TRIG_RISE_PCT = float(os.environ.get("TRIG_RISE_PCT_1M", "3"))
TRIG_COOLDOWN = int(os.environ.get("TRIG_COOLDOWN_SEC", "600"))
# Osaka webhook: base URL e.g. https://api.sheng.hidns.vip:8443/dexploit
WEBHOOK_URL = os.environ.get("OSAKA_WEBHOOK_URL", "").rstrip("/")
WEBHOOK_TOKEN = os.environ.get("OSAKA_WEBHOOK_TOKEN", "")

QUOTE_SYMS = {"SOL", "WSOL", "USDC", "USDT", "USD1", "USDS", "PYUSD", "FDUSD", "DAI"}
QUOTE_MINTS = {
    "So11111111111111111111111111111111111111112",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
    "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB",
    "2b1kV6DkPAnxd5ixfnxCpjxmKwqjjaYmCZfHsFu24GXo",
}

state = {
    "started_at": time.time(), "pools": [], "screened_at": None,
    "screen_error": None, "screen_counts": {},
    "ws_connected": False, "ws_msgs": 0, "ws_swaps": 0, "ws_disconnects": 0,
    "ws_last_msg_at": None, "ws_error": None,
    "triggers": 0, "recent_triggers": [],
    "webhook_queue": 0, "webhook_last_ack_at": None, "webhook_error": None,
    "webhook_heartbeat_at": None,
}
lock = threading.Lock()
windows = {}          # pool -> deque[(ts, is_buy, sol, price)]
last_trig = {}        # pool -> ts
pool_meta = {}        # address -> pool dict

def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True, file=sys.stderr)

def get_json(url, tries=5):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "dexploit-shadow/1.0",
                                                       "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    import gzip
                    raw = gzip.decompress(raw)
                return json.loads(raw)
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))

def qualified(age_sec, mcap, vol24):
    return (age_sec is not None and age_sec > 24 * 3600
            and mcap is not None and 10000 <= mcap <= 300000
            and vol24 is not None and vol24 >= 1000)

# ---------- screening ----------
def screen_meteora(now):
    out, page = [], 1
    while True:
        j = get_json(f"https://dlmm.datapi.meteora.ag/pools?page={page}&page_size=1000")
        rows = j.get("data") or []
        # API sorts by 24h volume desc: stop once a whole page is below threshold
        if rows and all(((p.get("volume") or {}).get("24h") or 0) < 1000 for p in rows):
            break
        for p in rows:
            vol = (p.get("volume") or {}).get("24h") or 0
            if vol < 1000:
                continue
            toks = [p.get("token_x") or {}, p.get("token_y") or {}]
            non = [t for t in toks if (t.get("symbol") or "").upper() not in QUOTE_SYMS and t.get("market_cap")]
            if not non:
                continue
            t = min(non, key=lambda x: x["market_cap"])
            age = now - (p.get("created_at") or 0) / 1000 if p.get("created_at") else None
            if qualified(age, t["market_cap"], vol):
                out.append({"dex": "meteora", "address": p["address"], "name": p.get("name"),
                            "mcap": round(t["market_cap"]), "vol24": round(vol),
                            "age_days": round(age / 86400, 1)})
        if page >= (j.get("pages") or page):
            break
        page += 1
    return out

def screen_raydium_candidates():
    out, page = [], 1
    while True:
        j = get_json("https://api-v3.raydium.io/pools/info/list?poolType=all"
                     f"&poolSortField=volume24h&sortType=desc&pageSize=1000&page={page}")
        d = (j.get("data") or {}).get("data") or []
        if not d:
            break
        out += [x for x in d if ((x.get("day") or {}).get("volume") or 0) >= 1000]
        if ((d[-1].get("day") or {}).get("volume") or 0) < 1000:
            break
        page += 1
        time.sleep(0.3)
    return out

def screen_orca_candidates():
    out, cursor = [], None
    while True:
        url = "https://api.orca.so/v2/solana/pools?limit=50" + (f"&after={cursor}" if cursor else "")
        j = get_json(url)
        d = j.get("data") or []
        if not d:
            break
        def vol(x):
            return float(((x.get("stats") or {}).get("24h") or {}).get("volume") or 0)
        out += [x for x in d if vol(x) >= 1000]
        cursor = (j.get("meta") or {}).get("cursor", {}).get("next")
        if vol(d[-1]) < 1000 or not cursor:
            break
        time.sleep(0.2)
    return out

def jup_mcap(mints):
    out, mints = {}, list(dict.fromkeys(mints))
    for i in range(0, len(mints), 50):
        try:
            j = get_json("https://lite-api.jup.ag/tokens/v2/search?query=" + ",".join(mints[i:i + 50]))
            for t in j:
                if t.get("mcap"):
                    out[t["id"]] = t["mcap"]
        except Exception as e:
            log("jup chunk fail", i, e)
        time.sleep(0.25)
    return out

def dex_created(addrs):
    out = {}
    for i in range(0, len(addrs), 10):
        try:
            j = get_json("https://api.dexscreener.com/latest/dex/pairs/solana/" + ",".join(addrs[i:i + 10]))
            for pr in j.get("pairs") or []:
                if pr.get("pairCreatedAt"):
                    out[pr["pairAddress"]] = pr["pairCreatedAt"] / 1000
        except Exception as e:
            log("dex chunk fail", i, e)
        time.sleep(0.3)
    return out

def screen_raydium_orca(now):
    ray = screen_raydium_candidates()
    orca = screen_orca_candidates()
    def nonquote(mints):
        return [m for m in mints if m not in QUOTE_MINTS]
    mints = [m for x in ray for m in nonquote([x["mintA"]["address"], x["mintB"]["address"]])]
    mints += [m for x in orca for m in nonquote([x["tokenMintA"], x["tokenMintB"]])]
    mcaps = jup_mcap(mints)
    def pool_mcap(ms):
        vals = [mcaps[m] for m in nonquote(ms) if m in mcaps]
        return min(vals) if vals else None
    ray_pass = [(x, pool_mcap([x["mintA"]["address"], x["mintB"]["address"]])) for x in ray]
    ray_pass = [(x, m) for x, m in ray_pass if m and 10000 <= m <= 300000]
    orca_pass = [(x, pool_mcap([x["tokenMintA"], x["tokenMintB"]])) for x in orca]
    orca_pass = [(x, m) for x, m in orca_pass if m and 10000 <= m <= 300000]
    need_age = [x["address"] for x, _ in orca_pass]
    need_age += [x["id"] for x, _ in ray_pass if not int(x.get("openTime") or 0)]
    created = dex_created(need_age) if need_age else {}
    out = []
    for x, m in ray_pass:
        ot = int(x.get("openTime") or 0) or created.get(x["id"])
        vol = (x.get("day") or {}).get("volume") or 0
        if ot and qualified(now - ot, m, vol):
            out.append({"dex": "raydium", "address": x["id"],
                        "name": (x["mintA"].get("symbol") or "?") + "/" + (x["mintB"].get("symbol") or "?"),
                        "mcap": round(m), "vol24": round(vol), "age_days": round((now - ot) / 86400, 1)})
    for x, m in orca_pass:
        c = created.get(x["address"])
        vol = float(((x.get("stats") or {}).get("24h") or {}).get("volume") or 0)
        if c and qualified(now - c, m, vol):
            out.append({"dex": "orca", "address": x["address"],
                        "name": (x["tokenA"].get("symbol") or "?") + "/" + (x["tokenB"].get("symbol") or "?"),
                        "mcap": round(m), "vol24": round(vol), "age_days": round((now - c) / 86400, 1)})
    return out

def run_screen():
    now = time.time()
    pools = screen_meteora(now) + screen_raydium_orca(now)
    # dedupe by address, keep first
    seen, uniq = set(), []
    for p in pools:
        if p["address"] not in seen:
            seen.add(p["address"]); uniq.append(p)
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = os.path.join(DATA_DIR, "pools.json.tmp")
    with open(tmp, "w") as f:
        json.dump({"screened_at": now, "pools": uniq}, f)
    os.replace(tmp, os.path.join(DATA_DIR, "pools.json"))  # only qualified, overwrite old
    counts = collections.Counter(p["dex"] for p in uniq)
    with lock:
        state["pools"] = uniq
        state["screened_at"] = now
        state["screen_error"] = None
        state["screen_counts"] = dict(counts)
        pool_meta.clear(); pool_meta.update({p["address"]: p for p in uniq})
    log("screen done", len(uniq), dict(counts))
    return uniq

def screen_loop():
    while True:
        try:
            run_screen()
        except Exception as e:
            with lock:
                state["screen_error"] = f"{type(e).__name__}: {e}"[:300]
            log("screen fail", e)
        time.sleep(SCREEN_INTERVAL)

# ---------- trigger logic (record-only) ----------
def on_swap(pool, ts, is_buy, sol, price):
    """Returns trigger dict or None. Pure logic, fake-stream testable."""
    dq = windows.setdefault(pool, collections.deque())
    dq.append((ts, is_buy, sol or 0.0, price))
    while dq and dq[0][0] < ts - 60:
        dq.popleft()
    if len(dq) < TRIG_COUNT:
        return None
    net = sum(s if b else -s for _, b, s, _ in dq)
    prices = [p for _, _, _, p in dq if p]
    rise = (prices[-1] / prices[0] - 1) * 100 if len(prices) >= 2 and prices[0] else 0.0
    if net < TRIG_NET_SOL or rise < TRIG_RISE_PCT:
        return None
    if ts - last_trig.get(pool, 0) < TRIG_COOLDOWN:
        return None
    last_trig[pool] = ts
    meta = pool_meta.get(pool) or {}
    return {"ts": ts, "pool": pool, "dex": meta.get("dex"), "name": meta.get("name"),
            "count_1m": len(dq), "net_sol_1m": round(net, 4), "rise_pct_1m": round(rise, 2),
            "mcap_at_screen": meta.get("mcap"), "vol24_at_screen": meta.get("vol24")}

# ---------- Osaka webhook (push, queue, retry, heartbeat) ----------
def _queue_path():
    return os.path.join(DATA_DIR, "webhook_queue.jsonl")

def _queue_load():
    try:
        with open(_queue_path()) as f:
            return [json.loads(x) for x in f if x.strip()]
    except Exception:
        return []

def _queue_save(items):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = _queue_path() + ".tmp"
    with open(tmp, "w") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    os.replace(tmp, _queue_path())
    with lock:
        state["webhook_queue"] = len(items)

def webhook_enqueue(trig):
    item = {"id": uuid.uuid4().hex, "type": "trigger", "sent_at": time.time(), "trigger": trig}
    items = _queue_load() + [item]
    _queue_save(items[-500:])  # cap queue, oldest dropped beyond 500
    return item

def _post_json(path, payload, timeout=15):
    req = urllib.request.Request(
        WEBHOOK_URL + path, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {WEBHOOK_TOKEN}",
                 "User-Agent": "dexploit-shadow/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read() or b"{}")

def webhook_loop():
    if not WEBHOOK_URL or not WEBHOOK_TOKEN:
        with lock:
            state["webhook_error"] = "OSAKA_WEBHOOK_URL/TOKEN not set"
        log("webhook not configured, queue only")
        # still track queue size
        while True:
            with lock:
                state["webhook_queue"] = len(_queue_load())
            time.sleep(60)
    backoff = 5
    while True:
        items = _queue_load()
        with lock:
            state["webhook_queue"] = len(items)
        if not items:
            time.sleep(2); continue
        item = items[0]
        try:
            status, resp = _post_json("/trigger", item)
            if status == 200 and resp.get("ok"):
                _queue_save(items[1:])  # Osaka acked, drop from queue
                with lock:
                    state["webhook_last_ack_at"] = time.time()
                    state["webhook_error"] = None
                backoff = 5
            else:
                raise RuntimeError(f"ack {status} {resp}")
        except Exception as e:
            with lock:
                state["webhook_error"] = f"{type(e).__name__}: {e}"[:300]
            log("webhook push fail", e, "retry in", backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, 300)

def heartbeat_loop():
    while True:
        time.sleep(60)
        if not WEBHOOK_URL or not WEBHOOK_TOKEN:
            continue
        with lock:
            payload = {"type": "heartbeat", "ts": time.time(),
                       "pools": len(state["pools"]), "screen_counts": state["screen_counts"],
                       "screened_at": state["screened_at"], "ws_connected": state["ws_connected"],
                       "ws_msgs": state["ws_msgs"], "ws_swaps": state["ws_swaps"],
                       "triggers": state["triggers"], "webhook_queue": state["webhook_queue"]}
        try:
            status, resp = _post_json("/heartbeat", payload)
            if status == 200 and resp.get("ok"):
                with lock:
                    state["webhook_heartbeat_at"] = time.time()
        except Exception as e:
            log("heartbeat fail", e)

def record_trigger(trig):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, "triggers.jsonl"), "a") as f:
        f.write(json.dumps(trig, ensure_ascii=False) + "\n")
    webhook_enqueue(trig)
    with lock:
        state["triggers"] += 1
        state["recent_triggers"] = (state["recent_triggers"] + [trig])[-50:]
    log("TRIGGER", json.dumps(trig, ensure_ascii=False))

# ---------- minimal WS client (stdlib) ----------
class WS:
    def __init__(self, host, path, headers):
        self.sock = ssl.create_default_context().wrap_socket(
            socket.create_connection((host, 443), timeout=30), server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [f"GET {path} HTTP/1.1", f"Host: {host}", "Upgrade: websocket",
                 "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        lines += [f"{k}: {v}" for k, v in headers.items()]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("handshake closed")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101" not in head.split(b"\r\n")[0]:
            raise ConnectionError("handshake: " + head.split(b"\r\n")[0].decode(errors="replace"))
        self.sock.settimeout(90)

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_text(self, text):
        data = text.encode()
        mask = os.urandom(4)
        head = bytearray([0x81])
        if len(data) < 126:
            head.append(0x80 | len(data))
        elif len(data) < 65536:
            head.append(0x80 | 126); head += struct.pack(">H", len(data))
        else:
            head.append(0x80 | 127); head += struct.pack(">Q", len(data))
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(head) + mask + masked)

    def send_pong(self, payload=b""):
        mask = os.urandom(4)
        head = bytes([0x8A, 0x80 | len(payload)])
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def recv_text(self):
        payload, opcode0 = b"", None
        while True:
            b1, b2 = self._read(2)
            fin, opcode = b1 & 0x80, b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            data = self._read(ln) if ln else b""
            if mask:
                data = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
            if opcode == 9:
                self.send_pong(data); continue
            if opcode == 8:
                raise ConnectionError("close frame")
            if opcode in (1, 2):
                opcode0, payload = opcode, data
            elif opcode == 0:
                payload += data
            if fin and opcode0 is not None:
                return payload.decode(errors="replace")

    def close(self):
        try: self.sock.close()
        except Exception: pass

def ws_loop():
    if not KEY:
        with lock:
            state["ws_error"] = "DEXPLOIT_API_KEY not set"
        log("no key, ws idle")
        return
    backoff = 2
    while True:
        with lock:
            addrs = [p["address"] for p in state["pools"]]
            screened_at = state["screened_at"]
        if not addrs:
            time.sleep(10); continue
        ws = None
        try:
            ws = WS("ws.dexploit.dev", "/ws/swaps",
                    {"X-API-Key": KEY, "Authorization": f"Bearer {KEY}"})
            ws.send_text(json.dumps({"type": "subscribe", "filters": {"pools": addrs}}))
            with lock:
                state["ws_connected"] = True; state["ws_error"] = None
            log("ws subscribed", len(addrs), "pools")
            backoff = 2
            while True:
                raw = ws.recv_text()
                now = time.time()
                with lock:
                    state["ws_msgs"] += 1; state["ws_last_msg_at"] = now
                    new_screen = state["screened_at"] != screened_at
                if new_screen:
                    log("new screen, resubscribe")
                    break
                try:
                    t = json.loads(raw)
                except Exception:
                    continue
                if t.get("type") != "swap":
                    continue
                with lock:
                    state["ws_swaps"] += 1
                trig = on_swap(t.get("pool_address"), float(t.get("timestamp") or now),
                               t.get("swap_type") == "buy" or bool(t.get("is_buy")),
                               float(t.get("sol_amount") or 0),
                               float(t.get("price_sol") or 0) or None)
                if trig:
                    record_trigger(trig)
        except Exception as e:
            with lock:
                state["ws_disconnects"] += 1
                state["ws_error"] = f"{type(e).__name__}: {e}"[:300]
            log("ws error", e, "retry in", backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, 120)
        finally:
            with lock:
                state["ws_connected"] = False
            if ws:
                ws.close()

# ---------- HTTP ----------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        if self.path == "/healthz":
            with lock:
                body = {"ok": True, "uptime_sec": round(time.time() - state["started_at"]),
                        "pools": len(state["pools"]), "screen_counts": state["screen_counts"],
                        "screened_at": state["screened_at"], "screen_error": state["screen_error"],
                        "ws_connected": state["ws_connected"], "ws_msgs": state["ws_msgs"],
                        "ws_swaps": state["ws_swaps"], "ws_disconnects": state["ws_disconnects"],
                        "ws_last_msg_at": state["ws_last_msg_at"], "ws_error": state["ws_error"],
                        "triggers": state["triggers"], "key_set": bool(KEY),
                        "webhook_queue": state["webhook_queue"],
                        "webhook_last_ack_at": state["webhook_last_ack_at"],
                        "webhook_heartbeat_at": state["webhook_heartbeat_at"],
                        "webhook_error": state["webhook_error"],
                        "webhook_set": bool(WEBHOOK_URL and WEBHOOK_TOKEN)}
        elif self.path == "/triggers":
            with lock:
                body = {"recent": state["recent_triggers"]}
        elif self.path == "/pools":
            with lock:
                body = {"screened_at": state["screened_at"], "pools": state["pools"]}
        else:
            self.send_response(404); self.end_headers(); return
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

# ---------- selftest (fake stream, no key, no network) ----------
def selftest():
    assert qualified(25 * 3600, 50000, 1500)
    assert not qualified(3600, 50000, 1500)       # too young
    assert not qualified(25 * 3600, 5000, 1500)   # mcap low
    assert not qualified(25 * 3600, 50000, 500)   # vol low
    assert not qualified(None, 50000, 1500)
    pool_meta["POOL1"] = {"dex": "raydium", "name": "X/SOL", "mcap": 50000, "vol24": 2000}
    trig = None
    for i in range(12):  # fake stream: 12 buys, net 3 SOL, price +10%
        trig = on_swap("POOL1", 1000 + i * 3, True, 0.25, 1.0 + i * 0.01) or trig
    assert trig and trig["count_1m"] >= 10 and trig["net_sol_1m"] >= 2, trig
    # cooldown: immediate repeat must not retrigger
    assert on_swap("POOL1", 1040, True, 1.0, 1.2) is None
    # weak flow: sells, no trigger
    for i in range(15):
        assert on_swap("POOL2", 2000 + i, False, 0.1, 1.0) is None
    # window expiry: old swaps drop out
    windows.clear(); last_trig.clear()
    for i in range(9):
        on_swap("POOL3", 3000 + i, True, 1.0, 1.0 + i * 0.02)
    assert on_swap("POOL3", 3200, True, 1.0, 1.3) is None  # only 1 in window
    print("selftest OK", json.dumps(trig, ensure_ascii=False))

if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest(); sys.exit(0)
    if "--screen-once" in sys.argv:
        print(json.dumps(run_screen(), ensure_ascii=False)); sys.exit(0)
    threading.Thread(target=screen_loop, daemon=True).start()
    threading.Thread(target=ws_loop, daemon=True).start()
    threading.Thread(target=webhook_loop, daemon=True).start()
    threading.Thread(target=heartbeat_loop, daemon=True).start()
    log("listening", PORT, "key_set", bool(KEY))
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
