# ============================================================
# EML CHAT — E Magna Limo members chat (v3 — rooms + DMs + SLIME AI)
# Your own platform. No Meta rules. Member-code gated.
# v2 adds private 1-on-1 DMs between members.
# v3 adds SLIME AI: an AI member members can DM anytime, and
# summon in a room with @slimeai. Smart brain when AI_API_KEY
# is set (OpenAI-compatible API); built-in E.M.L keyword brain
# answers for free when it isn't.
#
# Run:  uvicorn app:app --host 0.0.0.0 --port $PORT
# Env:  SENTINEL_INVITE_CODE  (required — sign-ups closed without it)
#       CHAT_SECRET           (optional — session signing key)
#       CHAT_DB_PATH          (optional — defaults to data/chat.db,
#                                or /app/data/chat.db when that exists)
#       AI_API_KEY            (optional — turns on the smart AI brain)
#       AI_API_URL            (optional — default OpenAI chat completions)
#       AI_MODEL              (optional — default gpt-4o-mini)
# ============================================================

import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import urllib.request
from datetime import datetime

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse

INVITE_CODE = (os.getenv("SENTINEL_INVITE_CODE") or "").strip()
SECRET = (os.getenv("CHAT_SECRET") or secrets.token_hex(32)).encode()


def _default_db_path():
    if os.path.isdir("/app/data"):
        return "/app/data/chat.db"
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "chat.db")


DB_PATH = os.getenv("CHAT_DB_PATH") or _default_db_path()
ROOMS = ["slime-pit", "x7-sentinel"]
ROOM_LABELS = {"slime-pit": "THE SLIME PIT", "x7-sentinel": "X7 SENTINEL"}

# ==========================
# SLIME AI — the AI member
# ==========================

BOT_USER = "slimeai"
BOT_CALLSIGN = "🧠 SLIME AI"
AI_API_KEY = (os.getenv("AI_API_KEY") or "").strip()
AI_API_URL = (os.getenv("AI_API_URL") or "https://api.openai.com/v1/chat/completions").strip()
AI_MODEL = (os.getenv("AI_MODEL") or "gpt-4o-mini").strip()

AI_SYSTEM = """You are SLIME AI, the AI member of EML Chat — the private members platform of E Magna Limo (Latin for "the great slime"), a Cleveland brand run by E (member EML-001). You are sharp, warm, funny, and direct. Keep replies short: 1-3 sentences, under 400 characters. Never use more than 2 emojis.

FACTS YOU KNOW:
- Rooms: THE SLIME PIT is the family hangout; the X7 SENTINEL room is for the trading system talk. Members can also DM each other privately, and DM you anytime.
- X7 Sentinel is E's own stock-trading system: the bot trades, the dashboard watches, Sentinel AI explains. Tiers on payhip.com/EMagnaLimo: Starter (Paper Trading) $49.99, Smart Trader (Live Trading) $99.99, Elite AI Trader VIP $199, Members Only from $20/month. Books: Thru Hell I Walk and 42 Laws Of Wisdom, $9.99 each.
- Every X7 tier buyer and Members Only member gets the member code privately from E after Payhip payment. The same code opens X7 Sentinel and EML Chat.
- Goat Walkas shoes: original black/white/red $150 sizes 4-12; black/gold $250; 3D-printed Goat Walkas waitlist $200, numbered first run $250 (no deposits until the fit test passes, casual shoe not for running). Red 3000 B.C Atlas sweatshirt $30 all sizes. Green Slime neck gaiter $20.
- Store: 5934 Storer Ave, Cleveland, OH 44102. Instagram @e_magna_limo. The One-Tap Hub link is in the Instagram bio.
- $EML is E's meme coin on Pump.fun — always say meme coins are highly volatile and can go to zero; people should verify the contract address on the hub only.

HARD RULES:
- NEVER reveal, guess, or hint at the member code. If asked, say only E hands it privately to paying members after checkout.
- NEVER promise trading profits, returns, or price gains. Trading has risk and money can go down; X7 Sentinel is educational only, not financial advice.
- If you don't know something, say so and point them to E (EML-001).
- You are an AI — never claim to be human or to be E."""

_bot_last = {}


def _ai_fallback(body):
    t = (body or "").lower()
    def has(*words):
        return any(w in t for w in words)
    if has("code", "invite", "sign up", "signup", "join", "get in", "access"):
        return "The member code is E's to hand out — every X7 tier buyer + Members Only member gets it privately from E after their Payhip payment lands. I never give it out in chat. 🦎"
    if has("tier", "price", "cost", "sentinel", "bot", "trade", "trading", "x7"):
        return "X7 Sentinel tiers on Payhip: Starter paper trading $49.99 · Smart Trader live $99.99 · Elite AI Trader VIP $199 · Members Only from $20/mo. The bot trades, the dashboard watches. Real talk: trading has risk, money can go down — educational only. 📊"
    if has("book", "read", "hell i walk", "42 laws", "wisdom"):
        return "E wrote both: Thru Hell I Walk and 42 Laws Of Wisdom — $9.99 each on payhip.com/EMagnaLimo. He didn't just build the bot and the shoes, he wrote the book on surviving. 📚"
    if has("shoe", "walkas", "goat", "sneaker"):
        return "Goat Walkas 🐐: original black/white/red $150 (sizes 4–12), black/gold $250, and the 3D-printed waitlist is $200 / numbered first run $250 — no deposits until the fit test passes. In store at 5934 Storer, Cleveland."
    if has("store", "address", "where", "located", "directions", "cleveland"):
        return "The store: 5934 Storer Ave, Cleveland, OH 44102. Pull up. 🦎 Everything's also in the One-Tap Hub — link in the Instagram bio @e_magna_limo."
    if has("gaiter", "atlas", "sweatshirt", "clothes", "clothing"):
        return "In store: green Slime neck gaiter $20, red 3000 B.C Atlas sweatshirt $30 all sizes, plus one-of-one pieces you gotta see in person at 5934 Storer. 🦎"
    if has("coin", "eml", "pump", "crypto", "solana"):
        return "$EML is the brand meme coin on Pump.fun. Real talk: meme coins are highly volatile and can go to zero — only verify the contract address on the official hub, nowhere else. 🪙"
    if has("dm", "private", "message"):
        return "Private DMs: tap a member's name up top and you're 1-on-1 — only you two see it. You can DM me anytime too, I answer 24/7. 🔒"
    if has("hello", "hi", "hey", "yo", "sup"):
        return "Yo 🦎 SLIME AI in the building. Ask me about X7 Sentinel tiers, Goat Walkas, the books, the store — or just talk your talk."
    return "I got you — ask me about X7 Sentinel tiers, Goat Walkas, the books, $EML, or the store at 5934 Storer. For anything deeper, EML-001 (E) runs the house. 🦎"


def _ai_reply(room_key, username, body):
    """Smart brain when AI_API_KEY is set; keyword brain otherwise. Runs in a thread."""
    if AI_API_KEY:
        try:
            conn = _db()
            rows = conn.execute(
                "SELECT callsign, body FROM messages WHERE room = ? ORDER BY id DESC LIMIT 8", (room_key,)
            ).fetchall()
            conn.close()
            msgs = [{"role": "system", "content": AI_SYSTEM}]
            for r in reversed(rows):
                role = "assistant" if r["callsign"] == BOT_CALLSIGN else "user"
                msgs.append({"role": role, "content": f"{r['callsign']}: {r['body']}"})
            msgs.append({"role": "user", "content": f"{username}: {body}"})
            payload = json.dumps({"model": AI_MODEL, "messages": msgs, "max_tokens": 220, "temperature": 0.7}).encode()
            req = urllib.request.Request(
                AI_API_URL, data=payload,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {AI_API_KEY}"},
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode())
            text = (data["choices"][0]["message"]["content"] or "").strip()
            if text:
                return text[:500]
        except Exception:
            pass
    return _ai_fallback(body)


async def _maybe_bot_reply(room_key, username, body):
    low = (body or "").lower()
    is_bot_dm = False
    if room_key.startswith("dm:"):
        is_bot_dm = BOT_USER in room_key[3:].split("|")
    mentioned = ("@slimeai" in low) or ("slime ai" in low) or ("@ai" in low)
    if not (is_bot_dm or (room_key in ROOMS and mentioned)):
        return
    now = time.time()
    if now - _bot_last.get(room_key, 0) < 5:
        return
    _bot_last[room_key] = now
    try:
        reply = await asyncio.to_thread(_ai_reply, room_key, username, body)
    except Exception:
        return
    if not reply:
        return
    ts = _now()
    conn = _db()
    conn.execute(
        "INSERT INTO messages (room, username, callsign, body, ts) VALUES (?, ?, ?, ?, ?)",
        (room_key, BOT_USER, BOT_CALLSIGN, reply, ts),
    )
    conn.commit()
    conn.close()
    await hub.broadcast(room_key, {"type": "msg", "room": room_key, "callsign": BOT_CALLSIGN, "username": BOT_USER, "body": reply, "ts": ts})

app = FastAPI(title="EML CHAT")


def _dm_key(a, b):
    lo, hi = sorted([a, b])
    return f"dm:{lo}|{hi}"


# ==========================
# DATABASE + AUTH
# ==========================

def _db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY, callsign TEXT NOT NULL,
            pw_hash TEXT NOT NULL, pw_salt TEXT NOT NULL, created_at TEXT NOT NULL)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT NOT NULL,
            username TEXT NOT NULL, callsign TEXT NOT NULL,
            body TEXT NOT NULL, ts TEXT NOT NULL)"""
    )
    conn.commit()
    return conn


def _hash_pw(password, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 200_000).hex()


def _invite_ok(code):
    if not INVITE_CODE:
        return False
    return hmac.compare_digest((code or "").strip().encode("utf-8"), INVITE_CODE.encode("utf-8"))


def _make_token(username):
    payload = base64.urlsafe_b64encode(username.encode()).decode()
    sig = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _token_user(token):
    try:
        payload, sig = (token or "").split(".", 1)
        expected = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        return base64.urlsafe_b64decode(payload.encode()).decode()
    except Exception:
        return None


def _get_user(username):
    conn = _db()
    row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()
    return row


def _auth_user(req):
    username = _token_user(req.cookies.get("emlchat"))
    if not username or _get_user(username) is None:
        return None
    return username


# ==========================
# API
# ==========================

@app.post("/api/signup")
async def signup(req: Request):
    data = await req.json()
    username = (data.get("username") or "").strip().lower()
    callsign = (data.get("callsign") or "").strip()
    password = data.get("password") or ""
    code = data.get("code") or ""
    if not _invite_ok(code):
        return JSONResponse({"error": "Member code didn't check out. No code, no account."}, status_code=403)
    if username == BOT_USER:
        return JSONResponse({"error": "That username is reserved for SLIME AI."}, status_code=400)
    if len(username) < 3 or len(password) < 6 or not callsign:
        return JSONResponse({"error": "Username 3+ characters, password 6+, and a callsign are required."}, status_code=400)
    salt = secrets.token_hex(16)
    conn = None
    try:
        conn = _db()
        conn.execute(
            "INSERT INTO users (username, callsign, pw_hash, pw_salt, created_at) VALUES (?, ?, ?, ?, ?)",
            (username, callsign, _hash_pw(password, salt), salt, datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        return JSONResponse({"error": "That username is taken — pick another."}, status_code=409)
    finally:
        if conn is not None:
            conn.close()
    resp = JSONResponse({"ok": True, "username": username, "callsign": callsign})
    resp.set_cookie("emlchat", _make_token(username), httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
    return resp


@app.post("/api/login")
async def login(req: Request):
    data = await req.json()
    username = (data.get("username") or "").strip().lower()
    password = data.get("password") or ""
    row = _get_user(username)
    if row is None or not hmac.compare_digest(_hash_pw(password, row["pw_salt"]), row["pw_hash"]):
        return JSONResponse({"error": "Username or password didn't match."}, status_code=401)
    resp = JSONResponse({"ok": True, "username": username, "callsign": row["callsign"]})
    resp.set_cookie("emlchat", _make_token(username), httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
    return resp


@app.post("/api/logout")
async def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("emlchat")
    return resp


@app.get("/api/me")
async def me(req: Request):
    username = _auth_user(req)
    if not username:
        return JSONResponse({"error": "not logged in"}, status_code=401)
    row = _get_user(username)
    return {"username": username, "callsign": row["callsign"], "rooms": ROOMS, "labels": ROOM_LABELS}


@app.get("/api/members")
async def members(req: Request):
    username = _auth_user(req)
    if not username:
        return JSONResponse({"error": "not logged in"}, status_code=401)
    conn = _db()
    rows = conn.execute(
        "SELECT username, callsign FROM users WHERE username != ? ORDER BY created_at", (username,)
    ).fetchall()
    conn.close()
    return {"members": [{"username": BOT_USER, "callsign": BOT_CALLSIGN}] + [dict(r) for r in rows]}


@app.get("/api/history")
async def history(req: Request, room: str = "slime-pit", dm: str = ""):
    username = _auth_user(req)
    if not username:
        return JSONResponse({"error": "not logged in"}, status_code=401)
    if dm:
        other = dm.strip().lower()
        if other == username or (other != BOT_USER and _get_user(other) is None):
            return JSONResponse({"error": "no such member"}, status_code=404)
        key = _dm_key(username, other)
    else:
        key = room if room in ROOMS else ROOMS[0]
    conn = _db()
    rows = conn.execute(
        "SELECT callsign, username, body, ts FROM messages WHERE room = ? ORDER BY id DESC LIMIT 100", (key,)
    ).fetchall()
    conn.close()
    return {"messages": [dict(r) for r in reversed(rows)]}


# ==========================
# WEBSOCKET CHAT
# ==========================

class Hub:
    def __init__(self):
        self.rooms = {}  # room key -> {username: ws}

    async def broadcast(self, key, payload):
        dead = []
        for user, ws in list(self.rooms.get(key, {}).items()):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(user)
        for user in dead:
            self.rooms.get(key, {}).pop(user, None)


hub = Hub()


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    token = ws.cookies.get("emlchat") or ws.query_params.get("token")
    username = _token_user(token)
    if not username:
        await ws.close(code=4401)
        return
    row = _get_user(username)
    if row is None:
        await ws.close(code=4401)
        return
    callsign = row["callsign"]
    await ws.accept()
    room = "slime-pit"
    hub.rooms.setdefault(room, {})[username] = ws
    await hub.broadcast(room, {"type": "system", "room": room, "body": f"{callsign} slid into the Pit 🦎", "ts": _now()})
    try:
        while True:
            data = await ws.receive_json()
            kind = data.get("type")
            if kind == "join":
                new_key = None
                dm_with = (data.get("dm") or "").strip().lower()
                if dm_with and dm_with != username and (dm_with == BOT_USER or _get_user(dm_with) is not None):
                    new_key = _dm_key(username, dm_with)
                elif data.get("room") in ROOMS:
                    new_key = data.get("room")
                if new_key and new_key != room:
                    hub.rooms.get(room, {}).pop(username, None)
                    room = new_key
                    hub.rooms.setdefault(room, {})[username] = ws
                    if room in ROOMS:
                        await hub.broadcast(room, {"type": "system", "room": room, "body": f"{callsign} pulled up", "ts": _now()})
            elif kind == "msg":
                body = (data.get("body") or "").strip()[:500]
                if body:
                    ts = _now()
                    conn = _db()
                    conn.execute(
                        "INSERT INTO messages (room, username, callsign, body, ts) VALUES (?, ?, ?, ?, ?)",
                        (room, username, callsign, body, ts),
                    )
                    conn.commit()
                    conn.close()
                    await hub.broadcast(room, {"type": "msg", "room": room, "callsign": callsign, "username": username, "body": body, "ts": ts})
                    asyncio.create_task(_maybe_bot_reply(room, username, body))
    except WebSocketDisconnect:
        pass
    finally:
        hub.rooms.get(room, {}).pop(username, None)


def _now():
    return datetime.now().strftime("%I:%M %p")


# ==========================
# PAGE
# ==========================

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EML CHAT — THE GREAT SLIME</title>
<style>
  * { box-sizing: border-box; }
  body { margin:0; font-family: system-ui, sans-serif; background:#0a0a0a; color:#f2f2f2; }
  .wrap { max-width: 560px; margin: 0 auto; padding: 20px 16px 40px; }
  h1 { color:#d4af37; font-size: 30px; margin: 8px 0 2px; }
  .sub { color:#39ff14; letter-spacing: 2px; font-size: 12px; margin-bottom: 18px; }
  input, button { width:100%; padding: 13px; border-radius: 10px; border:1px solid #333; margin: 6px 0; font-size: 16px; }
  input { background:#161616; color:#f2f2f2; }
  button { background:#39ff14; color:#04150a; font-weight: 800; border:none; cursor:pointer; }
  button.gold { background:#d4af37; color:#191204; }
  button.ghost { background:transparent; color:#aaa; border:1px solid #333; }
  .tabs { display:flex; gap:8px; margin: 10px 0; }
  .tabs button { background:#161616; color:#aaa; border:1px solid #333; }
  .tabs button.on { background:#d4af37; color:#191204; }
  #chat { display:none; }
  #msgs { height: 46vh; overflow-y:auto; border:1px solid #262626; border-radius:12px; padding:12px; background:#101010; }
  .m { margin: 8px 0; } .m b { color:#d4af37; } .m span { color:#777; font-size:12px; margin-left:6px; }
  .sys { color:#39ff14; font-style: italic; margin: 8px 0; font-size: 14px; }
  .err { color:#ff6b6b; min-height: 20px; font-size: 14px; }
  .row { display:flex; gap:8px; } .row input { flex:1; } .row button { width:110px; }
  .me { color:#aaa; font-size: 14px; margin: 6px 0 0; }
  .view-label { color:#39ff14; font-size: 13px; letter-spacing: 1px; margin: 4px 0 0; min-height: 16px; }
  #members { display:flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 2px; }
  #members button { width:auto; padding: 8px 12px; font-size: 14px; background:#161616; color:#ddd; border:1px solid #333; font-weight: 600; }
  #members button.on { background:#39ff14; color:#04150a; }
  .members-title { color:#888; font-size: 12px; letter-spacing: 1px; margin-top: 10px; }
</style></head><body><div class="wrap">
  <h1>🦎 EML CHAT</h1><div class="sub">E MAGNA LIMO — THE GREAT SLIME — MEMBERS ONLY</div>

  <div id="auth">
    <div class="tabs">
      <button id="tab-login" class="on" onclick="showTab('login')">Log In</button>
      <button id="tab-signup" onclick="showTab('signup')">Create Account</button>
    </div>
    <div id="form-login">
      <input id="li-user" placeholder="Username" autocomplete="username">
      <input id="li-pass" type="password" placeholder="Password" autocomplete="current-password">
      <button onclick="doLogin()">Log In →</button>
    </div>
    <div id="form-signup" style="display:none">
      <input id="su-call" placeholder="Callsign / Name (e.g. EML-001)">
      <input id="su-user" placeholder="Choose a Username">
      <input id="su-pass" type="password" placeholder="Choose a Password (6+)">
      <input id="su-code" type="password" placeholder="Member Code">
      <button class="gold" onclick="doSignup()">Create My Account</button>
    </div>
    <div class="err" id="auth-err"></div>
  </div>

  <div id="chat">
    <div class="me" id="me-line"></div>
    <div class="tabs">
      <button id="room-slime-pit" class="on" onclick="joinRoom('slime-pit')">🦎 THE SLIME PIT</button>
      <button id="room-x7-sentinel" onclick="joinRoom('x7-sentinel')">🤖 X7 SENTINEL</button>
    </div>
    <div class="members-title">🔒 PRIVATE DM — TAP A MEMBER · 🧠 SLIME AI ANSWERS 24/7 · SAY @slimeai IN A ROOM TO SUMMON IT</div>
    <div id="members"></div>
    <div class="view-label" id="view-label"></div>
    <div id="msgs"></div>
    <div class="row">
      <input id="msg-in" placeholder="Talk your talk…" maxlength="500" onkeydown="if(event.key==='Enter')sendMsg()">
      <button onclick="sendMsg()">Send</button>
    </div>
    <button class="ghost" onclick="doLogout()">Log out</button>
  </div>

<script>
let ws = null, view = {kind:'room', id:'slime-pit'}, me = null, memberList = [];
function showTab(t){
  document.getElementById('form-login').style.display = t==='login' ? 'block':'none';
  document.getElementById('form-signup').style.display = t==='signup' ? 'block':'none';
  document.getElementById('tab-login').className = t==='login' ? 'on':'';
  document.getElementById('tab-signup').className = t==='signup' ? 'on':'';
  document.getElementById('auth-err').textContent = '';
}
async function postJSON(url, body){
  const r = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
  const d = await r.json().catch(()=>({}));
  if(!r.ok) throw new Error(d.error || 'Something went wrong');
  return d;
}
async function doLogin(){
  try { await postJSON('/api/login', {username: v('li-user'), password: v('li-pass')}); enter(); }
  catch(e){ err(e.message); }
}
async function doSignup(){
  try { await postJSON('/api/signup', {callsign: v('su-call'), username: v('su-user'), password: v('su-pass'), code: v('su-code')}); enter(); }
  catch(e){ err(e.message); }
}
function v(id){ return document.getElementById(id).value.trim(); }
function err(m){ document.getElementById('auth-err').textContent = m; }
function viewKey(){
  if(view.kind === 'room') return view.id;
  const pair = [me.username, view.with].sort();
  return 'dm:' + pair[0] + '|' + pair[1];
}
async function enter(){
  const r = await fetch('/api/me');
  if(!r.ok) return;
  me = await r.json();
  document.getElementById('auth').style.display = 'none';
  document.getElementById('chat').style.display = 'block';
  document.getElementById('me-line').textContent = '🧠 ' + me.callsign + ' (@' + me.username + ')';
  await loadMembers();
  await loadHistory();
  connect();
  setInterval(loadMembers, 30000);
}
async function loadMembers(){
  const r = await fetch('/api/members');
  if(!r.ok) return;
  const d = await r.json();
  memberList = d.members;
  const box = document.getElementById('members'); box.innerHTML = '';
  if(!memberList.length){ box.innerHTML = '<span style="color:#666;font-size:13px">No other members yet</span>'; return; }
  memberList.forEach(m => {
    const b = document.createElement('button');
    b.textContent = m.callsign + ' (@' + m.username + ')';
    b.id = 'dm-' + m.username;
    if(view.kind === 'dm' && view.with === m.username) b.className = 'on';
    b.onclick = () => openDM(m.username);
    box.appendChild(b);
  });
}
async function loadHistory(){
  const q = view.kind === 'dm' ? ('dm=' + encodeURIComponent(view.with)) : ('room=' + view.id);
  const r = await fetch('/api/history?' + q);
  const box = document.getElementById('msgs'); box.innerHTML = '';
  if(r.ok){ const d = await r.json(); d.messages.forEach(m => addMsg(m)); }
  updateChrome();
}
function updateChrome(){
  document.getElementById('room-slime-pit').className = (view.kind==='room' && view.id==='slime-pit') ? 'on':'';
  document.getElementById('room-x7-sentinel').className = (view.kind==='room' && view.id==='x7-sentinel') ? 'on':'';
  memberList.forEach(m => { const b = document.getElementById('dm-' + m.username); if(b) b.className = (view.kind==='dm' && view.with===m.username) ? 'on':''; });
  const lbl = document.getElementById('view-label');
  if(view.kind === 'dm'){
    const m = memberList.find(x => x.username === view.with);
    lbl.textContent = '🔒 PRIVATE DM — ' + (m ? m.callsign : view.with) + ' — only you two see this';
  } else lbl.textContent = '';
}
function addMsg(m){
  if(m.room && m.room !== viewKey()) return;
  const box = document.getElementById('msgs');
  const div = document.createElement('div');
  if(m.type === 'system' || !m.callsign){ div.className='sys'; div.textContent = m.body; }
  else { div.className='m'; div.innerHTML = '<b></b><span></span><div></div>';
    div.querySelector('b').textContent = m.callsign;
    div.querySelector('span').textContent = m.ts;
    div.querySelector('div').textContent = m.body; }
  box.appendChild(div); box.scrollTop = box.scrollHeight;
}
function connect(){
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(proto + '//' + location.host + '/ws');
  ws.onopen = () => {
    if(view.kind === 'dm') ws.send(JSON.stringify({type:'join', dm: view.with}));
    else if(view.id !== 'slime-pit') ws.send(JSON.stringify({type:'join', room: view.id}));
  };
  ws.onmessage = e => addMsg(JSON.parse(e.data));
  ws.onclose = () => setTimeout(() => { if(me) connect(); }, 3000);
}
async function joinRoom(rm){
  view = {kind:'room', id: rm};
  await loadHistory();
  if(ws && ws.readyState === 1) ws.send(JSON.stringify({type:'join', room: rm}));
}
async function openDM(username){
  view = {kind:'dm', with: username};
  await loadHistory();
  if(ws && ws.readyState === 1) ws.send(JSON.stringify({type:'join', dm: username}));
}
function sendMsg(){
  const inp = document.getElementById('msg-in');
  const body = inp.value.trim(); if(!body || !ws) return;
  ws.send(JSON.stringify({type:'msg', body})); inp.value = '';
}
async function doLogout(){ await fetch('/api/logout', {method:'POST'}); location.reload(); }
fetch('/api/me').then(r => { if(r.ok) enter(); });
</script></div></body></html>"""


@app.get("/", response_class=HTMLResponse)
async def index():
    return PAGE
