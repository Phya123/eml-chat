# ============================================================
# EML CHAT — E Magna Limo members chat (v1)
# Your own platform. No Meta rules. Member-code gated.
#
# Run:  uvicorn app:app --host 0.0.0.0 --port $PORT
# Env:  SENTINEL_INVITE_CODE  (required — sign-ups closed without it)
#       CHAT_SECRET           (optional — session signing key)
#       CHAT_DB_PATH          (optional — defaults to data/chat.db,
#                                or /app/data/chat.db when that exists)
# ============================================================

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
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

app = FastAPI(title="EML CHAT")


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
    username = _token_user(req.cookies.get("emlchat"))
    if not username:
        return JSONResponse({"error": "not logged in"}, status_code=401)
    row = _get_user(username)
    if row is None:
        return JSONResponse({"error": "not logged in"}, status_code=401)
    return {"username": username, "callsign": row["callsign"], "rooms": ROOMS, "labels": ROOM_LABELS}


@app.get("/api/history")
async def history(req: Request, room: str = "slime-pit"):
    username = _token_user(req.cookies.get("emlchat"))
    if not username:
        return JSONResponse({"error": "not logged in"}, status_code=401)
    if room not in ROOMS:
        room = ROOMS[0]
    conn = _db()
    rows = conn.execute(
        "SELECT callsign, username, body, ts FROM messages WHERE room = ? ORDER BY id DESC LIMIT 100", (room,)
    ).fetchall()
    conn.close()
    return {"messages": [dict(r) for r in reversed(rows)]}


# ==========================
# WEBSOCKET CHAT
# ==========================

class Hub:
    def __init__(self):
        self.rooms = {r: {} for r in ROOMS}  # room -> {username: ws}

    async def broadcast(self, room, payload):
        dead = []
        for user, ws in list(self.rooms[room].items()):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(user)
        for user in dead:
            self.rooms[room].pop(user, None)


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
    hub.rooms[room][username] = ws
    await hub.broadcast(room, {"type": "system", "body": f"{callsign} slid into the Pit 🦎", "ts": _now()})
    try:
        while True:
            data = await ws.receive_json()
            kind = data.get("type")
            if kind == "join":
                new_room = data.get("room")
                if new_room in ROOMS and new_room != room:
                    hub.rooms[room].pop(username, None)
                    room = new_room
                    hub.rooms[room][username] = ws
                    await hub.broadcast(room, {"type": "system", "body": f"{callsign} pulled up", "ts": _now()})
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
                    await hub.broadcast(room, {"type": "msg", "callsign": callsign, "username": username, "body": body, "ts": ts})
    except WebSocketDisconnect:
        pass
    finally:
        hub.rooms[room].pop(username, None)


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
  #msgs { height: 52vh; overflow-y:auto; border:1px solid #262626; border-radius:12px; padding:12px; background:#101010; }
  .m { margin: 8px 0; } .m b { color:#d4af37; } .m span { color:#777; font-size:12px; margin-left:6px; }
  .sys { color:#39ff14; font-style: italic; margin: 8px 0; font-size: 14px; }
  .err { color:#ff6b6b; min-height: 20px; font-size: 14px; }
  .row { display:flex; gap:8px; } .row input { flex:1; } .row button { width:110px; }
  .me { color:#aaa; font-size: 14px; margin: 6px 0 0; }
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
    <div id="msgs"></div>
    <div class="row">
      <input id="msg-in" placeholder="Talk your talk…" maxlength="500" onkeydown="if(event.key==='Enter')sendMsg()">
      <button onclick="sendMsg()">Send</button>
    </div>
    <button class="ghost" onclick="doLogout()">Log out</button>
  </div>

<script>
let ws = null, room = 'slime-pit', me = null;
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
async function enter(){
  const r = await fetch('/api/me');
  if(!r.ok) return;
  me = await r.json();
  document.getElementById('auth').style.display = 'none';
  document.getElementById('chat').style.display = 'block';
  document.getElementById('me-line').textContent = '🧠 ' + me.callsign + ' (@' + me.username + ')';
  await loadHistory(room);
  connect();
}
async function loadHistory(rm){
  const r = await fetch('/api/history?room=' + rm);
  const box = document.getElementById('msgs'); box.innerHTML = '';
  if(r.ok){ const d = await r.json(); d.messages.forEach(m => addMsg(m)); }
}
function addMsg(m){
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
  ws.onmessage = e => addMsg(JSON.parse(e.data));
  ws.onclose = () => setTimeout(() => { if(me) connect(); }, 3000);
}
async function joinRoom(rm){
  room = rm;
  document.getElementById('room-slime-pit').className = rm==='slime-pit' ? 'on':'';
  document.getElementById('room-x7-sentinel').className = rm==='x7-sentinel' ? 'on':'';
  await loadHistory(rm);
  if(ws && ws.readyState === 1) ws.send(JSON.stringify({type:'join', room: rm}));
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
