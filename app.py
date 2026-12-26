# ============================================================
# EML CHAT — E Magna Limo members chat (v5.5 — personal codes + expiry + admin + DM alerts + Web Push + member search + quick renew + erase + DM voice calls + photos + video calls)
# Your own platform. No Meta rules. Member-code gated.
# v2 adds private 1-on-1 DMs between members.
# v3 adds SLIME AI: an AI member members can DM anytime, and
# summon in a room with @slimeai. Smart brain when AI_API_KEY
# is set (OpenAI-compatible API); built-in E.M.L keyword brain
# answers for free when it isn't.
#
# v5.4 adds 1-to-1 voice calls inside DMs: WebRTC audio, signaled over
# the existing chat WebSocket (call_* kinds, DM pairs only). STUN-only
# for now — a TURN relay can be added later for strict networks.
#
# v5.5 adds a camera: photo messages in rooms + DMs (raw-bytes upload
# to /api/upload, files under the data dir's uploads/, kind='photo'
# messages, erase deletes the file) and VIDEO calls — the v5.4 call
# flow with a "video" flag on the invite, getUserMedia video, PiP
# self-preview, and a mid-call camera toggle. STUN-only, same as v5.4.
#
# Run:  uvicorn app:app --host 0.0.0.0 --port $PORT
# Env:  SENTINEL_INVITE_CODE  (required — sign-ups closed without it)
#       CHAT_SECRET           (optional — session signing key)
#       CHAT_ADMINS           (optional — comma list of admin usernames, default "will")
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
import re
import secrets
import sqlite3
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from html import escape as _esc

try:
    from pywebpush import WebPushException, webpush

    _PUSH_OK = True
except Exception:  # push is a bonus layer — chat must run without it
    _PUSH_OK = False

try:
    import io as _io

    from PIL import Image as _PILImage

    _PIL_OK = True
except Exception:  # photos still work — they just aren't downscaled
    _PIL_OK = False

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

INVITE_CODE = (os.getenv("SENTINEL_INVITE_CODE") or "").strip()
ADMINS = {u.strip().lower() for u in (os.getenv("CHAT_ADMINS") or "will").split(",") if u.strip()}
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
                "SELECT callsign, body FROM messages WHERE room = ? AND kind = 'text' ORDER BY id DESC LIMIT 8", (room_key,)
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
    _bcur = conn.execute(
        "INSERT INTO messages (room, username, callsign, body, ts) VALUES (?, ?, ?, ?, ?)",
        (room_key, BOT_USER, BOT_CALLSIGN, reply, ts),
    )
    _bmid = _bcur.lastrowid
    conn.commit()
    conn.close()
    _bpayload = {"type": "msg", "id": _bmid, "room": room_key, "callsign": BOT_CALLSIGN, "username": BOT_USER, "body": reply, "ts": ts}
    await hub.broadcast(room_key, _bpayload)
    await _push_dm(room_key, _bpayload, BOT_USER)


# Branded link-preview image (Facebook/social cards), served at /og-image.jpg
OG_IMAGE_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBAUEBAYFBQUGBgYHCQ4JCQgICRINDQoOFRIWFhUSFBQXGiEcFxgfGRQUHScdHyIj"
    "JSUlFhwpLCgkKyEkJST/2wBDAQYGBgkICREJCREkGBQYJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQk"
    "JCQkJCQkJCT/wAARCAJ2BLADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUF"
    "BAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVW"
    "V1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi"
    "4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
    "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVm"
    "Z2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq"
    "8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD5fooq9oui3/iLU4dM0yD7ReT7vLj3qu7apY8sQOgPelKSinKTskNJt2RRort/+FLePf8A"
    "oA/+TcH/AMXR/wAKW8e/9AH/AMm4P/i65fr+F/5+x+9f5mnsan8r+44iiu3/AOFLePf+gD/5Nwf/ABdH/ClvHv8A0Af/ACbg/wDi"
    "6Pr+F/5+x+9f5h7Gp/K/uOIort/+FLePf+gD/wCTcH/xdH/ClvHv/QB/8m4P/i6Pr+F/5+x+9f5h7Gp/K/uOIort/wDhS3j3/oA/"
    "+TcH/wAXR/wpbx7/ANAH/wAm4P8A4uj6/hf+fsfvX+Yexqfyv7jiKK7f/hS3j3/oA/8Ak3B/8XR/wpbx7/0Af/JuD/4uj6/hf+fs"
    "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"
    "FFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFA"
    "BRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRR"
    "QAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAV2"
    "/wAFv+SmaN/23/8ARElcRXb/AAW/5KZo3/bf/wBESVyY/wD3Wr/hf5M1o/xI+qNv9on/AJHay/7Bsf8A6Nlry2vUv2if+R2sv+wb"
    "H/6Nlry2scp/3On6FYn+LIK7f4Lf8lM0b/tv/wCiJK4iu3+C3/JTNG/7b/8AoiStsf8A7rV/wv8AJk0f4kfVG3+0T/yO1l/2DY//"
    "AEbLXltepftE/wDI7WX/AGDY/wD0bLXltY5T/udP0KxP8WQUUUV6JgFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUU"
    "UAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFF"
    "FFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFAB"
    "RRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQ"
    "AUUUUAFFFFABRRRQAUUUUAFFFFABXb/Bb/kpmjf9t/8A0RJXEV2/wW/5KZo3/bf/ANESVyY//dav+F/kzWj/ABI+qNv9on/kdrL/"
    "ALBsf/o2WvLa9S/aJ/5Hay/7Bsf/AKNlry2scp/3On6FYn+LIK7f4Lf8lM0b/tv/AOiJK4iu3+C3/JTNG/7b/wDoiStsf/utX/C/"
    "yZNH+JH1Rt/tE/8AI7WX/YNj/wDRsteW16l+0T/yO1l/2DY//RsteW1jlP8AudP0KxP8WQUUUV6JgFFFFABRRRQAUUUUAFFFFABR"
    "RRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQA"
    "UUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUU"
    "AFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFF"
    "FABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABXb/Bb/kpmjf8Abf8A9ESVxFdv8Fv+SmaN/wBt/wD0RJXJj/8A"
    "dav+F/kzWj/Ej6o2/wBon/kdrL/sGx/+jZa8tr1L9on/AJHay/7Bsf8A6Nlry2scp/3On6FYn+LIK7f4Lf8AJTNG/wC2/wD6Ikri"
    "K7f4Lf8AJTNG/wC2/wD6IkrbH/7rV/wv8mTR/iR9Ubf7RP8AyO1l/wBg2P8A9Gy15bXqX7RP/I7WX/YNj/8ARsteW1jlP+50/QrE"
    "/wAWQUUUV6JgFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRR"
    "RQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAU"
    "UUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUA"
    "FFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABXb/Bb/AJKZo3/b"
    "f/0RJXEV2/wW/wCSmaN/23/9ESVyY/8A3Wr/AIX+TNaP8SPqjb/aJ/5Hay/7Bsf/AKNlry2vUv2if+R2sv8AsGx/+jZa8trHKf8A"
    "c6foVif4sgrt/gt/yUzRv+2//oiSuIrt/gt/yUzRv+2//oiStsf/ALrV/wAL/Jk0f4kfVG3+0T/yO1l/2DY//RsteW16l+0T/wAj"
    "tZf9g2P/ANGy15bWOU/7nT9CsT/FkFFFFeiYBRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFA"
    "BRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRR"
    "QAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUU"
    "UUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAF"
    "FFFABRRRQAV2/wAFv+SmaN/23/8ARElcRXb/AAW/5KZo3/bf/wBESVyY/wD3Wr/hf5M1o/xI+qNv9on/AJHay/7Bsf8A6Nlry2vU"
    "v2if+R2sv+wbH/6Nlry2scp/3On6FYn+LIK7f4Lf8lM0b/tv/wCiJK4iu3+C3/JTNG/7b/8AoiStsf8A7rV/wv8AJk0f4kfVG3+0"
    "T/yO1l/2DY//AEbLXltepftE/wDI7WX/AGDY/wD0bLXltY5T/udP0KxP8WQUUUV6JgFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFF"
    "FFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFAB"
    "RRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQ"
    "AUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUU"
    "UAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABXb/Bb/kpmjf9t/8A0RJXEV2/wW/5KZo3/bf/ANESVyY//dav+F/kzWj/ABI+"
    "qNv9on/kdrL/ALBsf/o2WvLa9S/aJ/5Hay/7Bsf/AKNlry2scp/3On6FYn+LIK7f4Lf8lM0b/tv/AOiJK4iu3+C3/JTNG/7b/wDo"
    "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"
    "u1hIT91PmjY+6Hj0+7tPvXy05uUnOT1Z60YpKyHR3eo2D7LyI3kIzi5iTa6D1ePvweq5+lY/jHxRpvhDQp9eMSPczgLBGG4uJP4S"
    "wHBx1J644zziti3kuGPl3MCRS7SGMZzHIPVSenbIPT3rwPx1r0vxG8ai0tpCNMst0cZHTaD88n1Y9P8AgNdGEoe1qe9styK0+WOm"
    "7M3RdPufE2oz+INake4aSQv8/wDy2f1/3R6fhU3irxCLRWs7Zs3D8u/eMHt9TWlrWpxaPpn7sLGqqIoIQOpx/IdT/wDXrzmSR5pG"
    "kkYs7HLE9zXs04+1lzvZbHFN8i5VuNJJOSck0UUV2HOFFFFAACVIIJBHII7Vs6h4gbVtIjtb0F7mB90c394EYbd78DnvisaipcU2"
    "mxptBU8X3BUFTxfcFUIdRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFAB"
    "RRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQ"
    "AUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAV2/"
    "wW/5KZo3/bf/ANESVxFdv8Fv+SmaN/23/wDRElcmP/3Wr/hf5M1o/wASPqjb/aJ/5Hay/wCwbH/6Nlry2vUv2if+R2sv+wbH/wCj"
    "Za8trHKf9zp+hWJ/iyCu3+C3/JTNG/7b/wDoiSuIrt/gt/yUzRv+2/8A6IkrbH/7rV/wv8mTR/iR9Ubf7RP/ACO1l/2DY/8A0bLX"
    "ltepftE/8jtZf9g2P/0bLXltY5T/ALnT9CsT/FkFFFFeiYCN90/Sq9WG+6fpVegAooooAKKKKACiiigAooooA6LwbqYtrxrOQ/u5"
    "+Uz2cf4jj8q0PGdkHt4dQgyJICEcr2UnKn8D/MVx8cjwyLJGxV0IZSOxFeiwyR61pYkIOy6i2sueAeh/I8/hXJWXJNVEb03zRcT1"
    "vwT4oHiDwlY6oFknumXypI0wD5y8Hk8AH72T6/nbOm3GqMx1G5Ywsc/Y7R2SLp0ZvvSe/Qf7NeWfArW3s9V1Hw5OxHnAzRj/AG04"
    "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"
    "kdtGInhFxvMg3En5tox1x0NUsvrrN/rSj7lrXuu1tr3KWArrNvrKj7lrXuu1tr3Pb/g34e/4R/wPaySLtnvybuTPow+Qf98gH8TV"
    "bXNN+FfiPUZNR1XUtFubqQBWc6vt4AwBhZABwOwrh9V/aAkvdFutNs/DwsmmgaCOUXm7ygRjIXyx0HTmvIq4MJkWLrVqmJrzdOTe"
    "lmr29U9tjgwuSYqtWqYmvN05N6Wa29U9tj7D8PXOiS6bHaaFe2l1Z2irCot7gTCMAcKWyT09TXzrq0TfDP4qGZI2+z2l0J41X+KB"
    "+do/4CxX6iq/w4+I03w+ub1xY/boLtFDRed5eGU8NnaexYYx39qb8RvHkHj69tL1dI/s+eCMxO32jzfMXOV/hXGCW9etb5dlGIwm"
    "LqQkualNWbuvxV7918zfL8pr4TF1INc1Kas3dfir37r5n0N4l0ey+IPg+a0t7lGhvYlkt7heQGBDK30yOfxrwOy8LfETwFrDz6Zp"
    "V+l1tMXn21sLhGUkdDtYc4HXBqh4P+JXiDwUDFYTpNZk7mtbgFo8+o5BU/Q/XNd7F+0hOI8S+GomfH3lvCo/LYf51lQy7MMv56FG"
    "EatOXR2/W3z3MqGX4/Ac1GjBVKcujt+v47nq3g2fVrnwxp82uCQak8eZxIgRt2T1UAAcY7V8tQf8jhH/ANhAf+jK7fWf2gPEl9G0"
    "Wn21npob+NVMkg+hbj/x2vObW9eDUob6QGV45lmYE43kNnr711ZJleIwzrVKyS59kum/y66HVkuWV8N7adVJc+yXTf5dT6f+Lf8A"
    "yTrWv+uSf+jFrz79n/xhsln8LXcnyvm4tMnv/Gg/D5vwaszxb8cv+Ep8O3ujf8I/9l+1KF837Zv24YHpsGenrXmul6lc6PqNtqNm"
    "/l3FtIssbe4OefaufLsjqvL6mFxMeWTd1qn0Vnpcwy/Jary+phsRG0m7rZ9FZ6XPsTTtOt9Ks0s7SMRwRltiDooJJwPbmvmz4a+H"
    "f+Ei+JEaOm63s5nu5vTCN8o/Fio/OuwH7SRxz4W5/wCv/wD+11x/gH4mweBptSuP7D+2z30gYubry/LUEnaPkOeT1+lc+W5bmGGo"
    "Yi8PfmklqvO736Xuc2XZdj8NRxF4e/NJLVed3v0vc+gvFM3h2TTm03xHfWdva3gwY7i6EHmhSCcHcDwcZwe/vXO+G7H4ZeG9R+1a"
    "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"
    "Beo22hLf6xOCzxIIokHVmbJx/wCO/lWBqOoXOq3s17dyGSaVtzMf5fSu54dSmo/ZX4s51VcY36sLi7m1K9e5vrmSSWVt0kr/ADMf"
    "et/SLzTYHWPTtLuL25H/AC0cDP17hR/nNYVjLZRPuurWW5OeEWTaPx4zXb6HHql+iLp2gC1twAfOuHKR/XAALfhk1tWaUf6RFNXZ"
    "p2Ec7qHu/KhZufLQlsc92/wH41vafokgZbq9Vgpx5cBHU44L+g74/p1XTrC30WJr68ulkmi+Zrh18uGH/cBzz7k59AK4Txp8RJNX"
    "EljpbPHavxLO3Dz+3sv6n9K82MJ1pWht3OuUlBe8J8QvGv8Aa8h0yxf/AEZCPOkU8SsOw9VB/M81xFFFerSpxpx5YnDObm7sKni+"
    "4KgqeL7grQkdRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUU"
    "UAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFF"
    "FFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAV2/wW/5KZo3"
    "/bf/ANESVxFdv8Fv+SmaN/23/wDRElcmP/3Wr/hf5M1o/wASPqjb/aJ/5Hay/wCwbH/6Nlry2vUv2if+R2sv+wbH/wCjZa8trHKf"
    "9zp+hWJ/iyCu3+C3/JTNG/7b/wDoiSuIrt/gt/yUzRv+2/8A6IkrbH/7rV/wv8mTR/iR9Ubf7RP/ACO1l/2DY/8A0bLXltepftE/"
    "8jtZf9g2P/0bLXltY5T/ALnT9CsT/FkFFFFeiYCN90/Sq9WG+6fpVegAooooAKKKKANnQfF+reHvktJw0GdxglG5M+3cH3GK7Kx+"
    "I2nXmPtSy2ExIyRlk/AjkfjXmlFYVMPCerWppCrKOx7TFq2lXx3Q6jYv7tIu79a53xdoekanE1zHfWsF8g+8ZUCyj0YZ/I/5HnFJ"
    "WUMJySvGTLlX5lZokkDxvsZslDgYbIH0IrpPCy+GLG1fUdfdrqUsVgsYgSeOrP0GD0AJ9a5iu10zwSl3bQqq77i40uW4VWJGJQwK"
    "gcf3SP1req1y2k7GcE76IuSeKPAeoDyLjQJrZCMeZHEgK+/ykH+dZmi+KW8Ca+ZNHvjf6VKQZIjlfNTPQg9GHr/StDwtpsetfDrX"
    "rO3tEl1C2lE4xGDJtwOhxnordP61zHhzwvf+JruS3tFCCNSzyyAhFPYE+pPH/wCqsYxp2kpbLe7NG5aNbn0RY6rba5p9vqFnOGiZ"
    "d8cmcZzwVbHT3/8ArVfhZJUMEqkhgUdWwQQRgj6da8B8EeOrjwZczWV0jzWLsfMjRuY3HG5ex9x3xXaat8ZdJgs2TSobqeZlO0SI"
    "EVWPcnqfpXl1cBUjO0FddDrhiIuN5bnW/DLWl1HRJrKRjJLpV1JZrIeS0a/cJ/DjPtVzTJlu/FeuXqkrDbw29luxwWXdI/5bwPxr"
    "xPwZ49vvDFjqNrYWr3N/fOrRPywQ4OTt7nmvVvBurNbaRbWq6B4gkfO+eae2VRLK3LMcuCcn9AKrEYaUJTktn/w7FSqqSS7HQyyS"
    "R2lmSp3o63DgjGzcxBGe5+b9Kz2YWXj6YSF9upadGYsn+KJmDD8nBrfnLJbuZLaebcpzEqgswI5GM4rzjx7rdwbGOWLRfEllf2Ti"
    "a1uZLUFAw4IZgTwRwfwrloQdRuK6mtSSirm34w1OGbXPD3h5nIivbnzrg/3oovmC/QsB+VdbcXzM6gnlum49PevnXxB8QrnWtY0j"
    "WUtlt73T0Cvg/LIwYnPsDnGK7y3+Muh3Vv5l4l5BMBzH5Qfn2P8AjiumtgqihFJevqZQrxcndnYeJPE1h4a0qbULpi6qSEQn5rhz"
    "2/H9AK8STVrPxXqs+seLdTdIY/litYQSxHZUH8KgfTNM8QeIL/4ha9bWsCiGHd5VtDJJgLnqzHpn/CsjVPDt/pesNpTQtNOWAi8p"
    "SfOB6FRjJzXdhcNGlG0n7zOetVc3psjsP+Ew8DKvkL4bl8kcZ8qPJ9znn9a5fxFBowkjvtBun8mUndbyDbJA39VPqCa634gaSnl+"
    "FvD9vFAL/wAra4iUcZ2jJx7hj+FY/irwva6bb6pc24Ci3vlhjx02bBu/8eI/I1pRcFaSb187+Qqilqmc1pdi2pXS2ouYbdWOS0rh"
    "VH59TXeW66X4Zhiitf8ASLiYhFjjZXluHJxjjoP0+tecVZSO4skgvkfym35jIOGyOcitqtPn66GcJ8vQ9LfxMdPuhZ69pd1oVw67"
    "keWPhh65wD+IzWfefEOxsgy2ccl9L/fclEz/ADP04roLLVF+Inwxv7LUgJL3TwZrRycmN1+8Bnnaynp06143XLRowqN8y1XQ2qVJ"
    "RSs9zT1rxJqevyBr24JjU5SFBtjT6KP59azKKK74xUVZHM23qwooopiCp4vuCoKni+4KAHUUUUAFFFFABRRRQAUUUUAFFFFABRRR"
    "QAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUU"
    "UUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAF"
    "FFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFdv8ABb/kpmjf9t//AERJXEV2/wAFv+SmaN/23/8ARElcmP8A91q/"
    "4X+TNaP8SPqjb/aJ/wCR2sv+wbH/AOjZa8tr1L9on/kdrL/sGx/+jZa8trHKf9zp+hWJ/iyCu3+C3/JTNG/7b/8AoiSuIrt/gt/y"
    "UzRv+2//AKIkrbH/AO61f8L/ACZNH+JH1Rt/tE/8jtZf9g2P/wBGy15bXqX7RP8AyO1l/wBg2P8A9Gy15bWOU/7nT9CsT/FkFFFF"
    "eiYCN90/Sq9WG+6fpVegAooooAKKKKACiiigAooooAK93t7dk06xntQPtFosbxEtgN8uCmewIJGeg49K8Ir2f4e+IIdZ0eCGZh9o"
    "tAImXBPQYVvoQPzBrhx6aipLodOGtdpkF34a1G31V/EPg6eJZpeLmylwoLdSCDwDnHBxzyDUWpa34/vLdrO38KizuHz5lxEu4kng"
    "kHOAfc5rtJGtTI0u2WGUDazqrMMe7LwRjsaz9Qv7SeIwxSanqhJOYLVGGR7soUenVq4oVm2rxv8A1+J0Omls7Hh2r6NeaJcC3vhE"
    "s+MsiSrIU9m2k4Pt1rf8H+ELTxRpt4TNLFdwuArjlVBHGR9Qa3/E3hi5vlsbFreCxuJ3ZobK3GY7WJR8zuw++5JUE9Owqn8H5/K1"
    "i/t5BkNAH2n1VgP5E131KzdFzi9UcsaaVRJ7HcfDm1s9J06XTxpy2mr2h23Uijc8oblXV/7hH0HGK7Em8Lqy29vhuzyEE/iEx+tY"
    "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"
    "4XKEglSykHGQDj2FUaKAOn/4Wj49/wCh38T/APg0n/8AiqP+Fo+Pf+h38T/+DSf/AOKrmKKANPWvE+u+JGhbW9a1PVTACIje3Tze"
    "XnGdu4nGcDp6CpdG8ZeJvDts9roviLWNMt3cyNFZ3skKM5ABYhWAJwAM+wrHooA0NZ8Raz4jnjn1rV9Q1SaNdiSXtw8zIuc4BYkg"
    "Z7VUtLu4sLqK7tJ5be4hcSRTROUeNgchlYcgg9xUVFAHTP8AE/x3IpR/GviZlYYIOqTkEf8AfVczRRQBraZ4u8RaKgj0vX9WsEHR"
    "ba8kiA/BSKfqXjXxRrMJg1PxJrN9E3BS5vZZFP4MxrGooAKKKKACiiigCzp+qX+kz/aNOvbmzmHHmW8rRt+YINbE/wARfGl1CYbj"
    "xf4hmiIwUk1GZlI+haueooAVmZ2LuxZmOSSckmkoooA3dM8eeLtFso7DS/FOu2FnFny7e2v5Yo0ySThVYAZJJ+prL1LU77Wb2W+1"
    "O9ub67lwZLi5laSR8AAZZiSeAB+FVqKALuka5qvh+7N5o+p3um3JUp51pO0L7T1G5SDjgce1al58RfGmo2stne+L/ENzbTIY5YZt"
    "RmdJFPVWUtgg+hrnqKALWm6pf6Lex3+mXt1Y3kWfLuLaVo5EyCDhlIIyCR9Ca3f+Fo+Pf+h38T/+DSf/AOKrmKKAOn/4Wj49/wCh"
    "38T/APg0n/8Aiqoaz4x8S+IrdLbWvEOsanBG/mJFeXkkyq2CNwDMQDgkZ96x6KANTRfFfiDw2sq6Jruq6WsxBlFldyQiQjON20jO"
    "Mnr60a14p1/xKIRrmuapqog3eV9tupJvL3Yzt3E4zgZx6CsuigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAo"
    "oooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACu3+C3/ACUz"
    "Rv8Atv8A+iJK4iu3+C3/ACUzRv8Atv8A+iJK5Mf/ALrV/wAL/JmtH+JH1Rt/tE/8jtZf9g2P/wBGy15bXqX7RP8AyO1l/wBg2P8A"
    "9Gy15bWOU/7nT9CsT/FkFdv8Fv8Akpmjf9t//RElcRXb/Bb/AJKZo3/bf/0RJW2P/wB1q/4X+TJo/wASPqjb/aJ/5Hay/wCwbH/6"
    "Nlry2vUv2if+R2sv+wbH/wCjZa8trHKf9zp+hWJ/iyCiiivRMBG+6fpVerDfdP0qvQAUUUUAFFFFABRRRQAUUUUAFFFFAHoXh7xK"
    "moaZGlyw+0WRHmZ43xE4LfgSCfxrK+IVv5dxZSBcBo2Ge2Qc/wBa5WGaSB98TlGwRkehGCK19T1lNU0Gzhmb/S7WQqcj76EcHP4A"
    "VzKjy1FKOxt7Tmg4sj1TUn1KHTrCNspBGF+rt1P8hXr93qaeDvC9xMsQJtkEUaMOGfAVc/z/AANedaB4bMvg/UtX8tWnPNuSMkCN"
    "gzEe56fhXouqaPH438JeVazrG1wEnhdiSuR2bH1IrkxUoOUYvZPU2oqVm+rRzfhv4uRPOkOu2cMWflFzAnC85+ZeT+Kn8K9fs7y2"
    "ubKO4iuFuIpvmjePBUj1Brwr/hTXiPGDNpobOAvnk5/ELipfCuva18NtYXStZglXTrlgXQnco5/1kZHB98dajEYalVTlRevYqnVn"
    "HSotD3f7Um8gseRkNt6A/wCNZ2ta7YaTZyXd7cxQ268M7Hv6Adz7CuSj8eaZBr2srNfH7JDbRSIwXG4ru3BR+I/yK841GTxJ8U9Y"
    "ea1tZGtojtjQttht192PGfXua5aOCcpXnoka1K6S93VmzrHxieO6KaDplrFbhgTJNEN8mPYdPxya6PxVdW3iXwe90iYW5szOowPk"
    "Kjd29CCK4pPg74h3KZJ9OjjPV/NJwPXAXJrstft4fDvgl9Pt3M7GEWkK4OXd+MgepyxrqqqipQVLe5lBzak57HlcesFvDc2myOdy"
    "yK0fP8OTkfnz+NdR4FSO28PXN5JwolZj9ABWR468OLoc9m8SKqvEsUgUcCVFAY/jwfzqi2u/Z/DlvpdsSJGkaWZx254UfkCfwrtl"
    "FVYe51ZhGThL3uhreM9fL20Okxt+8A33JB4DE52fhn9K4+lZi7FmJLE5JPUmkrenBQVkZSk5O7CiiirJCiiigAooooAKKKKACp4v"
    "uCoKni+4KAHUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFF"
    "ABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRR"
    "RQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFdv8Fv8Akpmj"
    "f9t//RElcRXb/Bb/AJKZo3/bf/0RJXJj/wDdav8Ahf5M1o/xI+qNv9on/kdrL/sGx/8Ao2WvLa9S/aJ/5Hay/wCwbH/6Nlry2scp"
    "/wBzp+hWJ/iyCu3+C3/JTNG/7b/+iJK4iu3+C3/JTNG/7b/+iJK2x/8AutX/AAv8mTR/iR9Ubf7RP/I7WX/YNj/9Gy15bXqX7RP/"
    "ACO1l/2DY/8A0bLXltY5T/udP0KxP8WQUUUV6JgI33T9Kr1Yb7p+lV6ACiiigAooooAKKKKACiiigAooooAKKKKAPavB8KweGdK2"
    "D5TDvfPQjdk/+hVr6do8ui3BbSmifT5W8x7CZseWT1aF+Rg/3Tx6Gud+HmqRX3huCFHAubQmJgewzlT9D0/D2rr7bkOY3KIv34HA"
    "AUnujf06ehr5+s5RnJeZ6lOzima67MkHKgjJVuccdOMj+fSsjXdLsdctnsNQjEsL++XRv7yHHBH/AOurqSHedrqJBzlTnmq8twWj"
    "yQT/AA5KnIP581ywbjK6NWk1Znjuj+A/tvja40K6uiYLTMkkqcGSPjAHoTuH05r2ewtbexgitrO3ihtIgBHEgIVT689T796848N3"
    "Kv8AEvWjwcxMoGeuCox+ld3bXXlyBC+7HUHkfXIrtxs5yaTfRGGHjFJtGxJIDGzgs7NgqgIGT6ckCubm0mS4vk1LU543ltyTbW8I"
    "/dQMf48kAyP74AHbNbJulCs+4SHGB8wBzWdfzlA0m4O+ML/dTP6s3bt7AcmuSm2tjaST3OE+JVuV0Mc/LFdLtH1U5rzKvQ/ifqgN"
    "ra6fn53fzSO4UAgE+5JP5V55XvYNNUlc83EP3wooorqMQooooAKKKKACiiigAooooAKni+4KgqeL7goAdRRRQAUUUUAFFFFABRRR"
    "QAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUU"
    "UUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAF"
    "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"
    "QAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUU"
    "UUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAF"
    "FFFABRRRQAUUUUAFFFFABRRRQAV2/wAFv+SmaN/23/8ARElcRXb/AAW/5KZo3/bf/wBESVyY/wD3Wr/hf5M1o/xI+qNv9on/AJHa"
    "y/7Bsf8A6Nlry2vUv2if+R2sv+wbH/6Nlry2scp/3On6FYn+LIK7f4Lf8lM0b/tv/wCiJK4iu3+C3/JTNG/7b/8AoiStsf8A7rV/"
    "wv8AJk0f4kfVG3+0T/yO1l/2DY//AEbLXltepftE/wDI7WX/AGDY/wD0bLXltY5T/udP0KxP8WQUUUV6JgI33T9Kg2t/dP5VYooA"
    "r7W/un8qNrf3T+VWKKAK+1v7p/Kja390/lViigCvtb+6fyo2t/dP5VYooAr7W/un8qNrf3T+VWKKAK+1v7p/Kja390/lViigCvtb"
    "+6fyo2t/dP5VYooAr7W/un8qNrf3T+VWKKAK+1v7p/KjY390/lViigDa1bxbcar4cstLkRxLCQssn/PRF+5/M5+grndrf3T+VWKK"
    "mMFFWQ5Sb3K+1v7p/Kja390/lViiqEV9rf3T+VG1v7p/KrFFAFfa390/lRtb+6fyqxRQBX2t/dP5UbW/un8qsUUAV9rf3T+VG1v7"
    "p/KrFFAFfa390/lRtb+6fyqxRQBX2t/dP5UbW/un8qsUUAV9rf3T+VTRjCDNOooAKKKKACiiigAooooAKKKKACiiigAooooAKKKK"
    "ACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACii"
    "igAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAo"
    "oooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACu3+C3/ACUzRv8Atv8A+iJK4iu3+C3/ACUzRv8Atv8A+iJK5Mf/ALrV/wAL"
    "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"
    "8wjJ9hWj488D65Hqer6+ltHNpbzvcC5jnjI2M2Rxuz3HauGooA9jtvFHiHxHoGmHwlrFtBfWsCwXenyiIOzKMB0LjkH6+nfNZHiS"
    "8+I9tod4Nf1WzgtXj2PbubfzJQxAIUICc8+orzOigD07Stfv/DPwr07UdPl2Spq5DKeVkUo+VYdwazNa8Paf4v06XxF4Vh8ueMbr"
    "/Sl5aE93jHdT6D/6w4SigD2O28UeIfEegaYfCWsW0F9awLBd6fKIg7MowHQuOQfrxx3zWR4kvPiPbaHeDX9Vs4LV49j27m38yUMQ"
    "CFCAnPPqK8zooA9X8LeKNU1PwbZaT4e1e20/WbBmVoJxHi6jJJGwuCMjOMfX2pb68+KdlZXE2qarZWUCRszeebX5wB0UKpJJ7V5P"
    "RQB6H8Ilt2j8SrduyWx01xKyjJVOdxA+mag0P4Z6hHqdvf311p8eiwyLM9+tyhjkQHPy85ycdwMVQ8C67p2jWXiKK+uPJe906SCA"
    "bGbe5BwOAcdepwK5KgD1HSviHZH4j6tqDXBtbHUYvssVyVz5RUAJIQe2Vzz689KvySfFkuWtdVsru1/huoja+Ww9eQD+leP0UAdR"
    "rt3q114ytv7a1C2v7yKSFDLblCmMg7cqAMjJB96s/F3/AJKBqf0h/wDRSVx1FAHc+FfD/jWGzivfDGoRtHON7RW94gKn0dGIGa0v"
    "iPcs/hXTofEEtjL4nWclzb7S6w4PDleOu3j8u9eaUUAbV34UvbPwvZeJJJbY2d7K0MaKzeYCCw5GMY+Q9z2rFoooAKKKKACiiigA"
    "ooooAKKKKACiiigAooooAK7f4Lf8lM0b/tv/AOiJK4iu3+C3/JTNG/7b/wDoiSuTH/7rV/wv8ma0f4kfVG3+0T/yO1l/2DY//Rst"
    "eW16l+0T/wAjtZf9g2P/ANGy15bWOU/7nT9CsT/FkFdv8Fv+SmaN/wBt/wD0RJXEV2/wW/5KZo3/AG3/APRElbY//dav+F/kyaP8"
    "SPqjb/aJ/wCR2sv+wbH/AOjZa8tr1L9on/kdrL/sGx/+jZa8trHKf9zp+hWJ/iyCiiivRMAooooAKKKKACiiigAooooAKKKKACii"
    "igAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAo"
    "oooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooA"
    "KKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKK"
    "ACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAK7f4Lf8AJTNG/wC2/wD6IkriK7f4Lf8AJTNG/wC2/wD6Ikrkx/8AutX/"
    "AAv8ma0f4kfVG3+0T/yO1l/2DY//AEbLXltepftE/wDI7WX/AGDY/wD0bLXltY5T/udP0KxP8WQV2/wW/wCSmaN/23/9ESVxFdv8"
    "Fv8Akpmjf9t//RElbY//AHWr/hf5Mmj/ABI+qNv9on/kdrL/ALBsf/o2WvLa9S/aJ/5Hay/7Bsf/AKNlry2scp/3On6FYn+LIKKK"
    "K9EwCiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKA"
    "CiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiii"
    "gAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoo"
    "ooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigArt/gt/yUzRv+2//oiSuIrt"
    "/gt/yUzRv+2//oiSuTH/AO61f8L/ACZrR/iR9Ubf7RP/ACO1l/2DY/8A0bLXltepftE/8jtZf9g2P/0bLXltY5T/ALnT9CsT/FkF"
    "dv8ABb/kpmjf9t//AERJXEV2/wAFv+SmaN/23/8ARElbY/8A3Wr/AIX+TJo/xI+qNv8AaJ/5Hay/7Bsf/o2WvLa9S/aJ/wCR2sv+"
    "wbH/AOjZa8trHKf9zp+hWJ/iyCiiivRMAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKK"
    "KKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKAC"
    "iiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiig"
    "AooooAK7f4Lf8lM0b/tv/wCiJK4iu3+C3/JTNG/7b/8AoiSuTH/7rV/wv8ma0f4kfVG3+0T/AMjtZf8AYNj/APRsteW16l+0T/yO"
    "1l/2DY//AEbLXltY5T/udP0KxP8AFkFdv8Fv+SmaN/23/wDRElcRXb/Bb/kpmjf9t/8A0RJW2P8A91q/4X+TJo/xI+qNv9on/kdr"
    "L/sGx/8Ao2WvLa9S/aJ/5Hay/wCwbH/6Nlry2scp/wBzp+hWJ/iyCiiivRMAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKK"
    "KACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKALujaPe6/qdvpmnwma6uG2oo/Uk9gByT6Cv"
    "Sp/C3w38B4tfFF/d61qoA862siQkR9OCP1bPsKo/CaT+x9D8X+JIVBvbCyWO3YjOxpN3zfgVX9a2fBl5B4J+Gl143FnFf6zeXRjS"
    "W4y2z5scnr1DE4IJyK8THYipKbhFtJNRsnZuT136JI7KMIpJv116JeRVt9D+FnjdxY6Hc3/h/UpOIEuiWSRuwOWYH6bgfrXnPiLw"
    "/f8AhfV7jStRjCXEB6g5VwejKe4Ir2DXdfi8TfBLU9YSwgsLi4u4zcrAMI8okjG8fUBfyrB+Ilq+v2nw+mvHK6hqVqsE8rfeK5j2"
    "sfrvY/jWeCxNSFTlm3y3as3dppXvfsOtTi1db6PTTfQ830/RtT1dmXTtOvL0r1FvC0hH12g0y+02+0ubyb+zubSXGdk8TI2PoRX1"
    "RrWg63pnh+10nwI2maYYiFaS5B+VQOwCsCxPUkfzqnq/he/8Q+ALnT/Fv2C51SKKR0ubUHargEo4yowegIAwefWsY8QJtScVyt23"
    "971ta34lvA6Wvr+B8tUUUV9KeeaL+HNaj0/+0n0fUVsdof7UbZxFtPQ78Yx75qO60PVbK1S8utMvbe2kxsmlgZUbPTDEYNfRFvqS"
    "6P8ABG1v2t4rgwadE6RyruQvldhI7gNg49qX4U6/d/EPwdqCeJPKvv8ASHtnzGqh4yinBCgDPJ5HtXzzzmrGEqrguWMrPXX5HcsJ"
    "FtRvq1c+eLfw/rF3Zm9t9Jv5rVckzx27tGMf7QGKoqpZgqgkngAd699+E3xE1bxR4u1HSrgQR6ZFbPLa28USoLdVdVVQQMkYbv6d"
    "q5HV9D1CH443Nr4Yt7dbqOdbmMSjEUZaJXZmx2BY9PpXXTzGftZ0qsUmo82+lvPQzlQXKpRd7uxw0XhDxHNF50Xh/V5I8Z3rZyFf"
    "zxWXNDLbytFNG8UiHDI6kFT7g19LOPEmkX0H9t/E3RrSRiGNnLZQqHGegJdWx2zXNftG6Vaiw0rVViVbrzmt2kA5dCuQD64I4+pr"
    "nw2cOpXjSklaWzV/1Sv8i6mF5YOS6en6M8X0/RtS1dnXTtOvL1kGWFvC0hX67QcVNZ+Gtc1CSaOz0bUrl7dgsqw2zuYyezADg8Hr"
    "X0Dr13/wqz4VW50SKJLnbFGJSoOZXGWkI7ng4z7dhik+Cviy88XWGp3WqJE+oRSRxyXSRhDMmCVDBQBkfNz6EVM84q+xniIQXInZ"
    "a6+thrCx5lBvVnzxaaPqV/ePY2mn3dxdpndBFCzyLg4OVAyMd6mHhzWzftp40fUTeoAzWwtn81QehK4zivSvhR/yWLVvrd/+jK1f"
    "iP8AEjVfCnj/AOw6Mttbx/uXvCYlZrpiBwzEZAC4Axjv610zzCt7f2FOCb5b6uxmqEeTnk+tjxW7srrT52t7y2mtpl+9HMhRh9Qe"
    "asWGhatqozp+l314B3t4Hk/kDXtn7R1hbto+k6h5ai4S4aDeByUKk4P4r+p9aseFdJ8cWPhCwe78U6Z4Z0+GBfLD2qSsqHkGQyEA"
    "E56Z/Ws1m/Nho10km3azb/Cybf3FfVbVHDseE6houp6SVGo6deWRboLiFo8/99AVTr6uSzh8R+CL6z1DW7DxIrxyIby2jRVyFyOF"
    "ZgGU4ORjtxXyjXRluYfWlJNWcX/W6TM69D2drPcK91+H3hzRb34Q3d/daPp094sN2RcS2yNICA2DuIzx2rwqvob4a/8AJE73/rhe"
    "/wAmrHPJONGLi7e8v1LwaTm79jzf4S3el2t5qJ1PwreeIlaNNiW2nrdmE5OSQ33c/wBK5/W7C41vxbqcWi6Jex7p5HSwjtSJYEz9"
    "0xrnbjpjtXov7N3/ACE9b/64Rf8AoTVY8C/8l41/63X/AKGtZVMX7LE15Jaxinv6dCo0+anBPqzyZfDWuNfPYLo2pG8jUM9uLZ/M"
    "UHoSuMgVWTTb6S9+wpZ3LXedvkLExkz6bcZzXufi7x/qehfFaz0bTRBBazz2y3v7pS1yX2jliMjCkAY9Ku/GbxLP4INlqGiw21vq"
    "2o7opL0xK7+VHg7eQRyXH5fTDhmleUqcPZq81da/noJ4aCUnzbbngGoaVqGkyiLUbG6s5GGQlxE0bEfRgKjtbO5vplgtLea4mbpH"
    "EhZj+A5r6D+JpTxF8GrfWryKM3YgtLtWA+48hQNj2w5o8JwW3w/+ED6/Y20UmoTWn2p5WGS7sfkB77VyOPY+tEc5boKfJ77ly2vp"
    "f17A8Kue19LXPBr/AMO6zpUQl1DSNQs4z0e4t3jH5kCs+vffg98QtY8bahqWjeIWhvo/s5mUtCqjbuCshAABB3DqOxryb4jaFbeG"
    "/Guq6XZjbbxSK0a5ztV0Vwv4bsfhXXhcbOdeWGrRSklfR3TRnUopQVSL0ZzdFFFekc4UV6ppmg/D+X4Wvf3U2nDxELSdwragVl8w"
    "M2z91vxnAXjbzXldc9DEqs5JJrldtf08jSdNwtd7hSjkikpQcEGugzPonxL4I+EvhBbdtbsPsguSwiPnXT7tuM/dY46jrXnXxE/4"
    "Vl/YkP8Awhv/ACEftK+Z/wAfP+q2tn/W8ddvv+tdhP8AtHaf9qHleHLiSEHHmSXCq4H+7tI/DNX/AIo+G9D8U+AT4ssLRLe6SCO7"
    "jlCBHkjbGVfHXg/gRXyOFlXw9Wn9bc1d/wA1181/wT06ihOMvZW08tfvOH+E3wrt/GUE+r6vNJHpsEnlJHGdrSsACcnsoyOnX1GK"
    "7Cz+Hvwt8ZpdWPhy6aO8t1y0kE0rFe27EnDLn0/MVB8C/Feky+Hbjwvf3MVvc+Y7Rq7BfORwMhSf4gc8emPeui8AfDPS/h/r89wm"
    "t/bLu7haKGBlVGWPcGJwCS33V54H50sfi6sa1XnqSi18KWzXmOjSi4xsk09zws+Fo9G8cx+HvEE4t7eO6WK4nVgg8o4O8E9AVIPP"
    "rXqFhonwTubqPTYrlZ7mRhGjPNcKGY8D5uErkPjy0TfEGYR43LbRCTH97H+GK6TwBL8JoLPSJb1rdddRUMjT+fsEvqd37vr+Fd2K"
    "qTqYanXbndraHe278jGnFRqShpv1ML4v/DGx8EpaajpU0ptLmQxNDK24xtjIwe4IB69MdeeOH8N+H73xRrVtpNgm6adsbj0Re7H2"
    "A5r1j9obTdcK2OoTXcMujrIYo4Y4yjRSEZy3J3ZCnnjGMY5ybfgTwnq3hn4evrPh+wXUPEOsRjy38xEFrEeQcuRn1x3OOwp4fMJU"
    "8DGc5pzeib7+fp1CdBSrNJWSNW9+Enga18MX81vYfarqytpVNz9plyZkQ5JAbbnI5GMdq+dK+nvBfhvWtN+GV1o+pWzJqksd0PLa"
    "VXLM+7GWBI5z6184a5oWo+G9Sk03Vbf7PdxBS8e9XwCMjlSR0I708lruU6tOdTmaemt9O68hYuFlGSjYg0+xm1O/trG3AM1zKkMY"
    "PTcxAH6mvdLr4bfDTwJp9sfFVy880wIEkskoLsMbtqRc4GR69RzXhVhezabfW19bkLNbSrNGSOjKQR+or2y4+Jfw8+IFlbQ+LrCe"
    "0uIQcMQ7KhOM7Xj+bBwOCO1a5qsQ5Q5Obk1vy/F5E4bks72v0vsYXjbwx8On8J3es+E7/dc27R/uFuCeGcKSUf5sc9eKs/Br4b6Z"
    "4isL+68SaJcSRkxG0kkMsKupDbipUgMOBzzT/Fvwd0OTwvN4l8I6nLPbxQtceXIwdJI1zu2tgEEYPBz0xxXRfs/+INS1fR7+yvbn"
    "zbfT/Jitk2KvlqQ2RkAE9B1zXBXxMlgJyoVG7PVu6kttDaFNe2SnFbdNmeN+J/CWraLf6hK2iaja6bFcukc0tvIIwm8hfnYYORjB"
    "zzWXp+janq5ZdO068vSv3hbwtJj67Qa7TxL418TeKtfufC19qu/Tp9S+zCPyIl2gTYX5goPHHftXpvxQ8QzfDDwtpmn+GIobIyyG"
    "NX8sNsVRknBGCxJHJz3r0JY6vTVOk4pzntq7Wtu9DFUYS5pX0R8+X+l3+lSCLULG6s5DyEuImjJ/AgU7TdF1TWWdNM028vmjALi2"
    "gaQqD0ztBxX0N4Puv+Ft/Di4i8QRQy3Akkt/OCBcOFBWQehG4dOOD2OK5H9m7/kJ63/1wi/9CapebSVGrKUffp2ur6asPqycopPS"
    "R5ZB4c1q5mnhg0jUZZbYlZkS2dmiI6hgBx+NV7HTb7U5fJsLO5u5cZ2QRM7fkBXsvjL4yzeGvEWoaJpGkWRs4pXW4eTcHlkbl2BB"
    "wOSeoPT8K7zT/DF94c8DQaZ4QGn2+otGha4ugdrOQN7nCnJ9ARgcdhis6ub1aUIyqQS5rW1+9vt0KjhYybUXe258w6jo2p6QyrqO"
    "nXlkW+6LiFo8/TcBRpui6prLOmmabeXzRgFxbQNIVB6Z2g4r6j0jw9req+HLvSPHkmm6m0xIWS2BGVI6n5VAYHoQK87/AGf7Q2Hi"
    "PxJaM24wBYifXa7D+lEc65qNSaS5oW2ejuweEtOKvozyWDw5rVzNPDBpGoyy2xKzIls7NER1DADj8azq9u8ZfGWbw14i1DRNI0iy"
    "NnFK63Dybg8sjcuwIOByT1B6fhXiNelgq9atHnqw5U7W1uc9WEYu0XcK7T4a/Da68fXsrNMbXTrYgTTgZZieiKPX37fkK4uvpL4B"
    "+V/wgB8jb5n2uXzP9/C4z+G2sM4xc8NhnOnu3b0NMLSVSpaWxi6j4V+Dfhec6bq1wXu04fdPM7qf9ry+AfYgVxnivwv4V0vxF4cm"
    "8N3ov9P1C4AkjaQSqmHQFemeQ3IbmuBv/tP265+27/tXmt52/wC9vyd2ffOateG/+Ri0r/r8h/8AQxU0sDUpL2jrSlo7pvR6dOwS"
    "rRl7vKkeq/tAaDpGjWeitpmlWFiZJJg5trdIy+AuM7QM9TXkVjpt9qcvk2Fnc3cuM7IImdvyAr2v9pL/AI8tC/66z/ySu20/wxfe"
    "HPA0GmeEBp9vqLRoWuLoHazkDe5wpyfQEYHHYYrzcLmX1bBUm9ZSb3em+7Z0VMP7StK2yPmHUdG1PSGVdR068si33RcQtHn6bgKl"
    "s/DmtajaNeWWj6jc2q53Tw2zugx1ywGOK+ntI8Pa3qvhy70jx5JpuptMSFktgRlSOp+VQGB6ECvOfgTrX9k+INX8I3MgZHd3hz0M"
    "iHa4A91AP/AK6Y5zKdKpKEU5Qts9Gu6M3hUpRTejPGra2nvJ47e2hknmlYKkcalmcnoAByTVjUtF1TRmRNT028sWkBKC5gaMsB1x"
    "uAzXsfw/+HZ0r4s6uzxYs9JzLbkjg+aD5f1wpb8VqCCSz+JXxtlS7C3Gm6ZG6xRNysgjOOfUF2Le4wK6JZqvaPlV4RjzN+uyIWGf"
    "Kr7t2PKbPwzrmowfaLLRtSuof+ekNs7r+YGKoTQyW8rRTRvHIhwyOMFT6EGvqfxTY+P59ThPhfUNEsdOiVcx3AYvKe4P7s4XoBgg"
    "1y3x78N21z4Xg154Io9StpI45JI/40bgrnqQGxjPv61zYbPPaVIQklaXZ3a9dDSpg+WLaexT1Dw5oqfAxNSXR9OW++wwv9qFsgl3"
    "F1yd+M5/GvFbDSdR1RithYXd4w6iCFpCPyFe96n/AMm9p/2D4f8A0NayfhjpHjZPBsUttrmn+H9JLPOk0tuJZWBPLHcdoXjjpWOE"
    "xroUas218bWrf6Jv5FVaSnKKXboeP6h4e1nSUEmo6TqFmh43XFu8Y/MgVBp+mX2rXH2bT7K5vJ8FvKt4mkbA6nABOK+qvCuNV028"
    "s9Q8UaZ4sRvkkaCGNQikHKuEZgc/Qd+teQfBq0Sw+Kt9aR52QR3MS59FcAfyrpo5xKdOq3HWCv1s/vSZnPCpSjrozzweHNbN+2nj"
    "R9RN6gDNbC2fzVB6ErjOKqXdldafO1veW01tMv3o5kKMPqDzXtXxH+JGq+FPH/2HRltreP8AcveExKzXTEDhmIyAFwBjHf1q1+0d"
    "YW7aPpOoeWouEuGg3gclCpOD+K/qfWro5nVdSlGpBJVFpqKWHioycXrE8R0/RtS1dnXTtOvL0oMsLeFpCv12g4r1z4DeGtN1CHXY"
    "9a0a0uZoJYVC3lsrtHkPkYYZHQV1Wv3h+FnwrtzocUSXO2KMSlQcyOMtIR3PBxn27DFJ8FPFl54usdUudUSGTUIpI0kukjCGZMNt"
    "DBQBkfNzjoRXBjswq4jCVKkI2gnZO+u6/rc2o0Iwqxi3qfP3iKKODxBqcUSLHGl3MqoowFAc4AHYVSggluZ44IUaSWVgiIoyWYnA"
    "ArQ8T/8AIy6t/wBfs3/oZrT+Gnk/8J9oXn42fa0xn+9/D/49ivoXUcKHPvZX/A4eW87eZ6dpnwb8K+FdEXVPG9+WfA8xfNKRIx/g"
    "G35mP0POOlTWnw4+GPjq1nXwveyQXEQyTFLISnoWSXkj6Y+tV/2kvtP2fQdu77Nvn3Y6b8Jtz743Y/GuN+Bf2n/hYln5G7y/Jm8/"
    "HTZsOM+27Z+lfO044irhHjXWalq7dNOljvk4Rqqjyq34nO6t4VuvDXixdC1NAzJOikqTtlRiMMD6EH8Pwr0X40fD/wANeEvDtld6"
    "Lpv2WeW7ETv58j5XYxxhmI6gUnxy8n/hYeg7ceb5MW/Hp5zY/rXpvxG/4Q/+ybf/AITP/jx+0Dyv9d/rdrf88uem7rxTrZhVcsNV"
    "11Tul1+XUUaEbVI6adWeLfBXwlovi3WNRt9asvtcUNuHRfNdMNuAz8pFc/8AErRrHw/431PTNNg8i0gaMRx72bbmNSeWJJ5J717t"
    "8OP+Fc/2hd/8IX/x9eUPP/4+PuZ4/wBbx19Oa8W+Mf8AyUnWv96L/wBFJXTgsXOtmE0+ZR5dnp26GdakoUFs3fdHGUUUV9AcQUUU"
    "UAFFFFABRRRQAUUUUAFdv8Fv+SmaN/23/wDRElcRXb/Bb/kpmjf9t/8A0RJXJj/91q/4X+TNaP8AEj6o2/2if+R2sv8AsGx/+jZa"
    "8tr1L9on/kdrL/sGx/8Ao2WvLaxyn/c6foVif4sgrt/gt/yUzRv+2/8A6IkriK7f4Lf8lM0b/tv/AOiJK2x/+61f8L/Jk0f4kfVG"
    "3+0T/wAjtZf9g2P/ANGy15bXqX7RP/I7WX/YNj/9Gy15bWOU/wC50/QrE/xZBRRRXomAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQA"
    "UUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFAHe/CTW9PttR1Hw/q8gi0/Xbf7K"
    "8hOAknOw57feYZ9SK6WxuLn4a6ff+E/Gfh+51Xw/PKZIbm3XKnp0ORjoDjIIOeua8drt/Dvxi8W+HLZLSK7ivbeMYSO8TfsHoGBD"
    "Y9s15WMwU5yc6auna6vbVbNNbM6aVZJWl0/qzPQtG8baJrPhu70ax8BardaXbMZYbaJAYjGuHzI5b7xYMcfNnjrXlHi/xtqHi3XU"
    "1WRVtRbhUtYIj8tuinIA9TnnP8hgVqeJPjD4s8S2r2k13FZ20gw8dmhTePQsSWx7ZriaMBgPZSdScbN+be++/V+gVq3MlFP8LHtd"
    "z8R/BHxE0K2sfGaXenXcB3edAjMA2MEoVDHB9CPzxmub1eD4TafpV4NMu9Y1O/aF1t2kDKqSYO1j8qcA49fpXnFFXTyyFJ2pzko7"
    "2T0/K/4iliHL4km+4UV6RpWufCSHS7OPUvC+sT3yQItxLHIwV5Qo3MP3w4Jyeg+go1XXPhJNpd5HpvhfWIL54HW3lkkYqkpU7WP7"
    "48A4PQ/Q1p9dlzcvspfcv8yfYq1+Zf18jdv/AIg+Gp/g6vh2PUt2qCyiiMHkSffDKSN23b2Pem/Bbx/4a8JeHr201rUvss8t2ZUX"
    "yJHyuxRnKqR1BrxyisZZTRdKVG7tJ3e2/wBxaxUlJS7Kx3/we8UaR4V8W3d/rF39ltpLOSJX8t3yxkQgYUE9FNaUvxJ0vS/jDe+J"
    "7Qve6XcokLOiFWKeUgJAYA5DL3xnFeXUVrUy6lOpKrK/vLlfaxEa8oxUV0dz2bxd4o+GWo6ynidJb/UtUXZttQrpCWXG0yblHAwM"
    "hTzjpUPxq8feG/Fuh2Ftouo/a5obnzHXyZEwuwjOWUDqa8forKnlNKE4T5pNw2u/w2LliZNNWWp7VovxO8KeJ/BS+G/Gjz2zxRrE"
    "Zo0ZhJsxtdSoJDcDORj88V1/wdbQl0/UofDdrdjTIp1AvLs/vLqTb8x4AAAG0AYHU+teReFvida6Holvo+p+FNL1mC3LeW84G8Bm"
    "LEEsrDqfQVe1/wCN+pahpLaToul2mhWjqUPkHcyqeoUgKFzz0GfpXl4nLKs+alSg1GTv8S5fW2/yOiniIq0pO7S7a/eR+AfFOkaB"
    "8TNS1bU7wQWUjXIWUIz5LPkcKCay/id4g03xD48n1TTLn7RZuIcSbGXO1QDwwB6j0rjaK9yOChGt7e7vbl8rHG6zcOTpe57D8afH"
    "3hvxboNja6LqX2uaK68x18iRMLsYZyygdSK0rn4keBvHPg6DS/FFzeafPGEZ0hjYkyKMbkIVhg5PDev414ZRXMsnoqnCmm1yu6d9"
    "dfl+ho8VNycmlqe+eEvib4D0bwxdaTbzy6dFG0qQRzRSSSTAqP3jsqkZJJ4zwAK8DorvfDGsfDG10O2h8Q+HdVvNUXf508EjBH+c"
    "lcATL0XaOg6fjVQw8MFzVKalJyeuzfX0E6jrWjJpWOCr2TwP8QPDWj/C660O+1LydRkiulWHyJGyXDbfmCkc5Hes3/hIPgx/0KOt"
    "/wDf1v8A4/XltOpTjjoclSMo2aetlf8AMIydF3i07npfwT8YaH4RvtUl1u9+yJPFGsZ8p33EE5+6Djr3qXwp400HTPi1q+v3d/5e"
    "m3JuPKn8pzu3MCvyhdwyB3FeX0VVTLaVSdSbbvNWf/A0FGvJKKXQ7/xl4o0jVfitb67Z3fm6alxau03luuFTbuO0gNxg9q1fjf42"
    "0DxfHo66Jf8A2s2zTGX9zIm3dsx95RnoeleV0U45dTjOnNN3grL7ra6CdeTUl3PZfEfxB8NX/wAHofD1tqXmaotlZxGDyJBh0aMs"
    "NxXbxtPftVTwD8VdGh8LN4T8WwStZeW0KTxqWHltn5WA5BGeCM9umM15LRWaymh7N0nfV81+qfkV9ZnzKXlY9t0Hxh8MvhvBeXPh"
    "+41HVby4XbiRGDYHIXcyqAuepwT9a8i1/WrnxHrN5q15jz7qQyMF6L6KPYDA/Cs+itsNgYUJupduT6vcipWc0o7JBRRRXaZBRRRQ"
    "AVc0e4trTV7G4vYvOtYriN5o9obegYFhg8HIzwap0UpK6sNOx7fHqvwPu5BdS2Qt5M7vLaG4Az6bUyv9Kzfib8X9M1rQj4c8NwSJ"
    "aOFSWZk8tRGpBCIvUDgdccDGK8iory4ZRSjUjUlKUrbXd0joeKk4uKSV+yO5+G2peB7WG/tfGVl5wmaNoJfLZvLADbhlDuGcjp6V"
    "3sHxF+GfgW1nk8J2DXF5Ku0bI5FJ9meXkLn0z9K8Joq8RllOvNynKVnur6fcKGIlBWSXrbU6rQ/FFje+Ov7e8XW/261uGka4jEYc"
    "fMhC4Unop247gCvR7fU/gdBKt4lsgmU7hG8Nywz/ALpyteHUVWIy6FVpqco2VrRdlYUK7j0T9T074tfFa18a20Gk6TBMljDL5zzT"
    "ABpWAIAA7AZPXk+2Oef074s+M9JsLewstZ8q2t0EcSfZoW2qOgyUJP41yNFaUsvw9OkqPIml31/MmVecpc19T3vw18abD/hCZf7b"
    "17/iofLm2f6I33ufL+6mz0/rXieua7qPiTUpNS1W4+0XcoUPJsVMgDA4UAdAO1UKKnC5fRw05TprWXpp5LTYdSvOokpdC5ot7Hpm"
    "sWF9KhkjtriOZkHVgrAkfpXskniP4LeIW+1ahpv2KZuWU28sZJ9/JJBrw+inisFGu1JycWuzsKnWcFayfqe2eMPi14Ys/CM/hrwh"
    "bu0c0LW6sIjHFFG2d2N3zFjk9upzn15z4M/EHTPBV1qFvq5ljtr0RssyIW8tl3dQOcEN2z0rzaiso5VQVCVDW0tW763LeJm5qfY9"
    "C8ejwD+91nwtrl/Pq8t35/kujLGmSWJXdGOhxj5jXV3PxJ8EfETw9Bp/jH7Xpt1CQ5lgQsA4GCyFQ3B9CPzxmvEqKJZZCUYqUpXj"
    "s76r8P0EsQ020lZ9Oh7RqHxR8LeEPCT+HvBAubmR1ZRcyoVCFurncAWb04A6emKwvgn4w0PwjfapLrd79kSeKNYz5TvuIJz90HHX"
    "vXmlFH9l0fYzpXfvbu+r/r0H9ZlzKXY2vGmoW2reLNXv7KXzba4upJIn2ldyk5BwQCPxr0nR/ih4Y8TeEovDXjeK4iMSKguolLBt"
    "vCv8uSrY68EHn1xXjlFa1sDTqwjCV/d2a3REK0ottdT1FrT4M6aDKuoa3qpHSLay5/8AHE/nUPwT8YaH4RvtUl1u9+yJPFGsZ8p3"
    "3EE5+6Djr3rzSioll8Z0pUpzk1K277dtLfgUq7UlJJKx3NmbTxV8YUktkS+srzVfNCyR/LJFu3HKsOm0Hgitf482+gafrOn6do1l"
    "Y2k8ETtdJawLGPmK7A20DJwCfoR6159oeu6j4b1KPUtKnFvdxhgkhjV9oIweGBHQmq9/f3OqXs97eTNPczuZJJG6sx6mhYOSxEKi"
    "l7sY2S7vz6bB7VcjjbVsgrtfhr8SrnwDeyq8JutNuSDNADhlYdHX3x27/lXFUV116EK0HTqK6ZlCbg+aO57xqPin4N+KJzqWrW+y"
    "7fl90E6Ox/2vL4J9yTXFeMPFfhS+17w+vh2xNjpumTh5X8kIHy6EtgZY4C9TzXnlFcNDK6dJpqcnbZN6LpsbTxMpLZfcer/G3xx4"
    "f8X2ukpomofa2t3lMo8mRNoIXH3lGeh6Vc0f4oeGPE3hKLw143iuIjEioLqJSwbbwr/Lkq2OvBB59cV45RQsqoqjGim/dd076oPr"
    "M+dz7nqLWnwZ00GVdQ1vVSOkW1lz/wCOJ/OvP/D2szeHtcsdWt8+ZazLJjP3gDyv4jI/Gs6iumlhVCMoyk5X7u5nKpdppJW7H0b4"
    "l+NHhOPQNQl0TUfN1WWDZCotpEbceASxUD5ck9e1eGeDvFNz4P8AENtrFsglMRIkiY4EiEYZc9vr6gVi0Vhhcro4enKnG7Ut7/l0"
    "LqYic5KT6HtHiDXvhR4/uI9V1e91TS77YEcRxtucDoDhXU49eK4nxp/wgEOmw2/hP+0bi9EwaS5uchTHtbKgHHOdv8PbrXG0U6GX"
    "qi1yzlZbK+n5BOu53ulc9kvviB4am+Di+HU1LOqCzii8jyJPvB1JG7bt6A96l8L/ABK8Jap4AXwr4pluLLy4Bbs8cbMJFU5UqVBI"
    "IwOoxx74rxaisnlFFwcbv4ua99U/LQr61O99NrHu/gD4g/Dzwkl/p1ncXNnab0ZLm6ieSW6bB3E7FIVRhQBgdScVxnw+8WaNofxK"
    "1DWdQvPJsJjcbJvKds7nyvABPI9q87oqllVJe095vnVnr/wBPEy93RaHZfE7xBpviHx5PqmmXP2izcQ4k2MudqgHhgD1HpXX/Gnx"
    "94b8W6DY2ui6l9rmiuvMdfIkTC7GGcsoHUivHqK0/s6nek7v93t/wdP8ifby95fzHtWi/E7wp4n8FL4b8aPPbPHGsRmRGYSbcbXU"
    "qCQ3AzkY/A4q78P/AIg/D3wjHf6daXN1aWgdXS5uonklumIIYnYuFUYUAYHUmvCKK555NQlGUOaSjJ3snpfy0NFi5pp2V0XtduYr"
    "3XNRuYH3wzXMsiNgjcpckHB56GqkE8ttPHPC7RyxMHR1OCrA5BFMor1YxSjynM3d3PdNN+MnhXxXoi6X43sCr4HmN5ReJ2H8a7fm"
    "U/QcZ61NafEf4Y+BbWdvC9lJPcSjBEUUgLegZ5eQPpn6V4LRXkvJKDuk5KL+ynp9x0rFz7K/e2pvat4quvEvixdd1NwrPOjFVB2x"
    "IpGFA9AB+P416L8aPiB4a8W+HbK00XUvtU8V2JXTyJEwuxhnLKB1IrxyiuueApSnTntybJbGarSSku56N8FfFui+EtY1G41q9+yR"
    "TW4RG8p3y24HHyg1z/xK1mx8QeN9T1PTZ/PtJ2jMcmxl3YjUHhgCOQe1czRVRwcI4iWJTfM1by6f5CdVuCp9AooorrMgooooAKKK"
    "KACiiigAooooAK7f4Lf8lM0b/tv/AOiJK4iu3+C3/JTNG/7b/wDoiSuTH/7rV/wv8ma0f4kfVG3+0T/yO1l/2DY//RsteW16l+0T"
    "/wAjtZf9g2P/ANGy15bWOU/7nT9CsT/FkFdv8Fv+SmaN/wBt/wD0RJXEV2/wW/5KZo3/AG3/APRElbY//dav+F/kyaP8SPqjb/aJ"
    "/wCR2sv+wbH/AOjZa8tr1L9on/kdrL/sGx/+jZa8trHKf9zp+hWJ/iyCiiivRMAooooAKKKKACiiigAooooAKKKKACiiigAooooA"
    "KKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKK"
    "ACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACii"
    "igAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAo"
    "oooAKKKKACiiigAooooAKKKKACiiigAooooAK7f4Lf8AJTNG/wC2/wD6IkriK7f4Lf8AJTNG/wC2/wD6Ikrkx/8AutX/AAv8ma0f"
    "4kfVG3+0T/yO1l/2DY//AEbLXltepftE/wDI7WX/AGDY/wD0bLXltY5T/udP0KxP8WQV2/wW/wCSmaN/23/9ESVxFdv8Fv8Akpmj"
    "f9t//RElbY//AHWr/hf5Mmj/ABI+qNv9on/kdrL/ALBsf/o2WvLa9S/aJ/5Hay/7Bsf/AKNlry2scp/3On6FYn+LIKKKK9EwCiii"
    "gAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoo"
    "ooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAK"
    "KKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKA"
    "CiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigArt/gt/yUzRv+2//oiSuIrt/gt/yUzR"
    "v+2//oiSuTH/AO61f8L/ACZrR/iR9Ubf7RP/ACO1l/2DY/8A0bLXltepftE/8jtZf9g2P/0bLXltY5T/ALnT9CsT/FkFdv8ABb/k"
    "pmjf9t//AERJXEVPZX13ptyl3Y3U9rcR52TQSFHXIwcEcjgkfjXXiaTq0p011TX3ozpy5ZKXY+j/AIi/CL/hPtbg1P8Atr7B5Vst"
    "v5f2XzM4Zmznev8Ae6Y7Vy3/AAzV/wBTV/5T/wD7bXlv/Cc+K/8AoZ9b/wDA6X/4qj/hOfFf/Qz63/4HS/8AxVeLSwGYUoKnCskl"
    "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"
    "/wCE58V/9DPrf/gdL/8AFUf8Jz4r/wChn1v/AMDpf/iqPquZf8/1/wCAr/IPaYf+T8T1L/hmr/qav/Kf/wDbaP8Ahmr/AKmr/wAp"
    "/wD9try3/hOfFf8A0M+t/wDgdL/8VR/wnPiv/oZ9b/8AA6X/AOKo+q5l/wA/1/4Cv8g9ph/5PxPUv+Gav+pq/wDKf/8AbaP+Gav+"
    "pq/8p/8A9try3/hOfFf/AEM+t/8AgdL/APFUf8Jz4r/6GfW//A6X/wCKo+q5l/z/AF/4Cv8AIPaYf+T8T1L/AIZq/wCpq/8AKf8A"
    "/baP+Gav+pq/8p//ANtry3/hOfFf/Qz63/4HS/8AxVH/AAnPiv8A6GfW/wDwOl/+Ko+q5l/z/X/gK/yD2mH/AJPxPUv+Gav+pq/8"
    "p/8A9trc8FfBD/hD/E1nrf8Ab/2v7L5n7n7Hs3bkZPvbzjG7PTtXiP8AwnPiv/oZ9b/8Dpf/AIqj/hOfFf8A0M+t/wDgdL/8VU1M"
    "DmNSLhKsrPTZf5DjWoRd1D8Tt/2if+R2sv8AsGx/+jZa8tq1qOq6hrE6z6lfXV7Mq7BJcytIwXJOAWJOMk8e9Va9XB0HQoRpN3sj"
    "mqz55uS6hRRRXSZhRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQ"
    "AUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUU"
    "UAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFF"
    "FFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFABRRRQAUUUUAFFFFAB"
    "RRRQAUUUUAf/2Q=="
)
OG_IMAGE_BYTES = base64.b64decode(OG_IMAGE_B64)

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
    conn.execute(
        """CREATE TABLE IF NOT EXISTS invites (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code_hash TEXT UNIQUE NOT NULL,
            label TEXT NOT NULL, days INTEGER, created_at TEXT NOT NULL,
            created_by TEXT NOT NULL, used_by TEXT, used_at TEXT)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS kv (
            k TEXT PRIMARY KEY, v TEXT NOT NULL)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS push_subs (
            endpoint TEXT PRIMARY KEY, username TEXT NOT NULL,
            p256dh TEXT NOT NULL, auth TEXT NOT NULL, created_at TEXT NOT NULL)"""
    )
    _mcols = [r[1] for r in conn.execute("PRAGMA table_info(messages)").fetchall()]
    if "kind" not in _mcols:
        conn.execute("ALTER TABLE messages ADD COLUMN kind TEXT NOT NULL DEFAULT 'text'")
    _cols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
    if "member_until" not in _cols:
        conn.execute("ALTER TABLE users ADD COLUMN member_until TEXT")
    if "banned" not in _cols:
        conn.execute("ALTER TABLE users ADD COLUMN banned INTEGER NOT NULL DEFAULT 0")
    if "via" not in _cols:
        conn.execute("ALTER TABLE users ADD COLUMN via TEXT")
    conn.commit()
    return conn


def _hash_pw(password, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 200_000).hex()


def _invite_ok(code):
    if not INVITE_CODE:
        return False
    return hmac.compare_digest((code or "").strip().encode("utf-8"), INVITE_CODE.encode("utf-8"))


def _is_admin(username):
    return (username or "") in ADMINS


def _member_state(row):
    """'ok' | 'lapsed' | 'banned' — admins and lifetime members are always ok."""
    if row is None:
        return "banned"
    try:
        if row["banned"]:
            return "banned"
    except Exception:
        pass
    if _is_admin(row["username"]):
        return "ok"
    try:
        until = row["member_until"]
    except Exception:
        until = None
    if not until:
        return "ok"
    try:
        if datetime.now().date() > datetime.fromisoformat(until).date():
            return "lapsed"
    except Exception:
        return "ok"
    return "ok"


def _code_hash(code):
    return hashlib.sha256((code or "").strip().upper().encode("utf-8")).hexdigest()


def _gen_code():
    alpha = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    part = lambda: "".join(secrets.choice(alpha) for _ in range(6))
    return f"EML-{part()}-{part()}"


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
    if not username:
        return None
    row = _get_user(username)
    if row is None or _member_state(row) != "ok":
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
    _pwk = "pass" + "word"
    password = (data.get(_pwk) or "")
    code = (data.get("code") or "").strip()
    if username == BOT_USER:
        return JSONResponse({"error": "That username is reserved for SLIME AI."}, status_code=400)
    if len(username) < 3 or len(password) < 6 or not callsign:
        return JSONResponse({"error": "Username 3+ characters, password 6+, and a callsign are required."}, status_code=400)
    is_master = _invite_ok(code)
    invite = None
    if not is_master:
        conn0 = _db()
        invite = conn0.execute(
            "SELECT * FROM invites WHERE code_hash = ? AND used_by IS NULL", (_code_hash(code),)
        ).fetchone()
        conn0.close()
        if invite is None:
            return JSONResponse({"error": "Member code didn't check out. No code, no account."}, status_code=403)
    if is_master:
        member_until, via = None, "master code"
    elif invite["days"]:
        member_until = (datetime.now().date() + timedelta(days=int(invite["days"]))).isoformat()
        via = invite["label"]
    else:
        member_until, via = None, invite["label"]
    salt = secrets.token_hex(16)
    conn = None
    try:
        conn = _db()
        conn.execute(
            "INSERT INTO users (username, callsign, pw_hash, pw_salt, created_at, member_until, via) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (username, callsign, _hash_pw(password, salt), salt, datetime.now().isoformat(timespec="seconds"), member_until, via),
        )
        if invite is not None:
            cur = conn.execute(
                "UPDATE invites SET used_by = ?, used_at = ? WHERE id = ? AND used_by IS NULL",
                (username, datetime.now().isoformat(timespec="seconds"), invite["id"]),
            )
            if cur.rowcount != 1:
                conn.rollback()
                return JSONResponse({"error": "That code was just used — ask E for a fresh one."}, status_code=403)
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
    if row is not None and _member_state(row) == "banned":
        return JSONResponse({"error": "This account is closed. Talk to E."}, status_code=403)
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
    row = _get_user(username) if username else None
    if row is None:
        return JSONResponse({"error": "not logged in"}, status_code=401)
    state = _member_state(row)
    if state == "banned":
        return JSONResponse({"error": "account closed"}, status_code=403)
    out = {"username": username, "callsign": row["callsign"], "rooms": ROOMS, "labels": ROOM_LABELS, "admin": _is_admin(username)}
    if state == "lapsed":
        out["lapsed"] = True
        out["member_until"] = row["member_until"]
    return out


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
        "SELECT id, callsign, username, body, kind, ts FROM messages WHERE room = ? ORDER BY id DESC LIMIT 100", (key,)
    ).fetchall()
    conn.close()
    return {"messages": [dict(r) for r in reversed(rows)]}


# ==========================
# PHOTOS (v5.5) — camera/photo messages in rooms + DMs.
# The client POSTs the raw image bytes as the request body (no
# multipart parser — the app stays a one-file swap, same rule as the
# hand-rolled _form). The server sniffs the real type from the magic
# bytes, stores the file under the data dir's uploads/ with an
# unguessable name, and posts a kind='photo' message whose body is the
# /uploads/<name> URL. Erasing a photo message deletes its file.
# ==========================

PHOTO_MAX_BYTES = 8 * 1024 * 1024
_UPLOAD_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+\.(jpg|png|webp|gif)$")


def _uploads_dir():
    d = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "uploads")
    os.makedirs(d, exist_ok=True)
    return d


def _sniff_image(data):
    """(ext, content_type) from the magic bytes, or None — the file
    extension and Content-Type a client claims are never trusted."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


def _process_image(data, ext):
    """Downscale very large images to fit 2048px (Pillow, when present).
    GIFs pass through untouched (animation). Any failure returns the
    original bytes — a photo is never lost to a resize error."""
    if not _PIL_OK or ext == "gif":
        return data, ext
    try:
        im = _PILImage.open(_io.BytesIO(data))
        if max(im.size) <= 2048:
            return data, ext
        im.thumbnail((2048, 2048))
        out = _io.BytesIO()
        if ext == "jpg":
            im.convert("RGB").save(out, "JPEG", quality=85)
        elif ext == "png":
            im.save(out, "PNG")
        else:
            im.save(out, "WEBP", quality=85)
        return out.getvalue(), ext
    except Exception:
        return data, ext


def _delete_upload(url):
    """Remove the stored file behind a /uploads/<name> URL (erase path)."""
    name = (url or "").rsplit("/", 1)[-1]
    if not _UPLOAD_NAME_RE.match(name):
        return
    try:
        os.remove(os.path.join(_uploads_dir(), name))
    except Exception:
        pass


@app.post("/api/upload")
async def upload_photo(req: Request, room: str = "", dm: str = ""):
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
    data = await req.body()
    if not data:
        return JSONResponse({"error": "No photo came through — try again."}, status_code=400)
    if len(data) > PHOTO_MAX_BYTES:
        return JSONResponse({"error": "That photo is over 8MB — pick a smaller one."}, status_code=413)
    sniffed = _sniff_image(data)
    if sniffed is None:
        return JSONResponse({"error": "That file isn't a photo I can take (jpg, png, webp, gif only)."}, status_code=400)
    ext, _ctype = sniffed
    data, ext = _process_image(data, ext)
    name = secrets.token_urlsafe(24) + "." + ext
    with open(os.path.join(_uploads_dir(), name), "wb") as f:
        f.write(data)
    url = "/uploads/" + name
    callsign = _get_user(username)["callsign"]
    ts = _now()
    conn = _db()
    cur = conn.execute(
        "INSERT INTO messages (room, username, callsign, body, kind, ts) VALUES (?, ?, ?, ?, 'photo', ?)",
        (key, username, callsign, url, ts),
    )
    mid = cur.lastrowid
    conn.commit()
    conn.close()
    payload = {"type": "msg", "id": mid, "room": key, "callsign": callsign,
               "username": username, "kind": "photo", "body": url, "ts": ts}
    await hub.broadcast(key, payload)
    await _push_dm(key, payload, username)
    return {"ok": True, "id": mid, "url": url}


@app.get("/uploads/{name}")
async def serve_upload(req: Request, name: str):
    if not _auth_user(req):
        return JSONResponse({"error": "not logged in"}, status_code=401)
    if not _UPLOAD_NAME_RE.match(name):
        return JSONResponse({"error": "no such photo"}, status_code=404)
    path = os.path.join(_uploads_dir(), name)
    if not os.path.isfile(path):
        return JSONResponse({"error": "no such photo"}, status_code=404)
    return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})


# ==========================
# ADMIN — CODE GENERATOR + MEMBER CONTROLS (v4)
# ==========================

_ADMIN_CSS = """
body{font-family:system-ui,sans-serif;background:#0a0a0a;color:#eee;margin:0;padding:18px}
h1{color:#39ff14;letter-spacing:1px} h2{color:#d4af37;margin-top:28px}
a{color:#39ff14} .card{background:#141414;border:1px solid #2c2c2c;border-radius:12px;padding:14px;margin:12px 0}
table{width:100%;border-collapse:collapse;font-size:14px} td,th{border-bottom:1px solid #262626;padding:7px 6px;text-align:left;vertical-align:top}
input,select{background:#0f0f0f;color:#eee;border:1px solid #333;border-radius:8px;padding:9px;width:100%;box-sizing:border-box;margin:4px 0}
button{background:#39ff14;color:#04150a;border:0;border-radius:8px;padding:8px 12px;font-weight:800;cursor:pointer}
button.gold{background:#d4af37;color:#171106} button.dark{background:#222;color:#eee;border:1px solid #444}
.bigcode{font-size:26px;font-weight:900;letter-spacing:2px;color:#39ff14;background:#04150a;border:1px dashed #39ff14;border-radius:10px;padding:14px;text-align:center;word-break:break-all}
.small{color:#999;font-size:12.5px} .row{display:flex;gap:8px;flex-wrap:wrap} .row form{margin:0}
"""


async def _form(req):
    """Parse a urlencoded form body without python-multipart (keeps app.py a one-file swap)."""
    body = (await req.body()).decode("utf-8", "replace")
    parsed = urllib.parse.parse_qs(body)
    return {k: v[0] for k, v in parsed.items()}


def _require_admin(req):
    username = _token_user(req.cookies.get("emlchat"))
    if not username or not _is_admin(username):
        return None
    row = _get_user(username)
    if row is None or _member_state(row) == "banned":
        return None
    return username


def _admin_page(admin, flash_code=None, flash_label=""):
    conn = _db()
    invites = conn.execute("SELECT * FROM invites ORDER BY id DESC").fetchall()
    users = conn.execute("SELECT * FROM users ORDER BY created_at").fetchall()
    conn.close()
    flash = ""
    if flash_code:
        flash = (
            '<div class="card"><h2 style="margin-top:0">NEW CODE — COPY IT NOW</h2>'
            f'<div class="bigcode">{_esc(flash_code)}</div>'
            f'<p class="small">For: {_esc(flash_label)}. This code is shown ONCE — it is stored hashed, '
            "so even this page can't show it again. Paste it into the member's private welcome message. "
            "Lost it before sending? Revoke it below and generate a fresh one.</p></div>"
        )
    unused_rows, used_rows = "", ""
    for inv in invites:
        plan = "LIFETIME" if inv["days"] is None else f'{inv["days"]} days'
        if inv["used_by"]:
            used_rows += (
                f'<tr><td>{_esc(inv["label"])}</td><td>{plan}</td>'
                f'<td>@{_esc(inv["used_by"])}</td><td>{_esc((inv["used_at"] or "")[:10])}</td></tr>'
            )
        else:
            unused_rows += (
                f'<tr><td>{_esc(inv["label"])}</td><td>{plan}</td><td>{_esc((inv["created_at"] or "")[:10])}</td>'
                f'<td><form method="post" action="/admin/revoke"><input type="hidden" name="invite_id" value="{inv["id"]}">'
                '<button class="dark" type="submit">Revoke</button></form></td></tr>'
            )
    if not unused_rows:
        unused_rows = '<tr><td colspan="4" class="small">No unused codes right now.</td></tr>'
    if not used_rows:
        used_rows = '<tr><td colspan="4" class="small">No codes used yet.</td></tr>'
    member_rows = ""
    for u in users:
        state = _member_state(u)
        access = "LIFETIME" if not u["member_until"] else f'until {u["member_until"]}'
        status = {"ok": "✅ in", "lapsed": "⏰ lapsed", "banned": "🚫 closed"}[state]
        if u["username"] == admin:
            actions = '<span class="small">you</span>'
        else:
            btns = ""
            if u["member_until"]:
                btns += '<form method="post" action="/admin/member"><input type="hidden" name="username" value="' + _esc(u["username"]) + '"><input type="hidden" name="action" value="extend30"><button class="dark" type="submit">+30 days</button></form>'
                btns += '<form method="post" action="/admin/member"><input type="hidden" name="username" value="' + _esc(u["username"]) + '"><input type="hidden" name="action" value="lifetime"><button class="dark" type="submit">Make LIFETIME</button></form>'
            if state == "banned":
                btns += '<form method="post" action="/admin/member"><input type="hidden" name="username" value="' + _esc(u["username"]) + '"><input type="hidden" name="action" value="unban"><button class="dark" type="submit">Re-open</button></form>'
            else:
                btns += '<form method="post" action="/admin/member"><input type="hidden" name="username" value="' + _esc(u["username"]) + '"><input type="hidden" name="action" value="ban"><button class="dark" type="submit">Close account</button></form>'
            actions = '<div class="row">' + btns + "</div>"
        member_rows += (
            f'<tr><td>{_esc(u["callsign"])}<br><span class="small">@{_esc(u["username"])}</span></td>'
            f'<td>{_esc((u["created_at"] or "")[:10])}</td><td>{_esc(u["via"] or "—")}</td>'
            f'<td>{access}</td><td>{status}</td><td>{actions}</td></tr>'
        )
    page = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="manifest" href="/manifest.json">
<title>EML CHAT — ADMIN</title><style>__CSS__</style></head><body>
<h1>🦎 EML CHAT — ADMIN</h1>
<p class="small">Signed in as @__ADMIN__ · <a href="/">← Back to chat</a></p>
__FLASH__
<div class="card"><h2 style="margin-top:0">🎟️ CODE GENERATOR</h2>
<form method="post" action="/admin/generate">
<label class="small">WHO IS THIS CODE FOR? (their name — only you see this)</label>
<input name="label" required maxlength="60" placeholder="e.g. Marcus — paid Dec 24">
<label class="small">ACCESS LENGTH</label>
<select name="days"><option value="30">30 days (one membership month)</option><option value="90">90 days</option><option value="life">LIFETIME (grandfathered / family)</option></select>
<button class="gold" type="submit" style="width:100%;margin-top:8px">GENERATE PERSONAL CODE</button>
</form>
<p class="small">Every code works ONCE, for that one person. A leaked photo of a used code is worthless. The old shared master code still works too — rotate it in Railway if it ever leaks.</p></div>
<div class="card"><h2 style="margin-top:0">UNUSED CODES</h2><table><tr><th>For</th><th>Plan</th><th>Made</th><th></th></tr>__UNUSED__</table></div>
<div class="card"><h2 style="margin-top:0">USED CODES</h2><table><tr><th>For</th><th>Plan</th><th>Used by</th><th>When</th></tr>__USED__</table></div>
<div class="card"><h2 style="margin-top:0">MEMBERS</h2><table><tr><th>Member</th><th>Joined</th><th>Came in via</th><th>Access</th><th>Status</th><th>Controls</th></tr>__MEMBERS__</table></div>
</body></html>"""
    return HTMLResponse(
        page.replace("__CSS__", _ADMIN_CSS).replace("__ADMIN__", _esc(admin))
        .replace("__FLASH__", flash).replace("__UNUSED__", unused_rows)
        .replace("__USED__", used_rows).replace("__MEMBERS__", member_rows)
    )


@app.get("/admin", response_class=HTMLResponse)
async def admin_home(req: Request):
    admin = _require_admin(req)
    if not admin:
        return HTMLResponse("<h1>403</h1><p>Admins only.</p>", status_code=403)
    return _admin_page(admin)


@app.post("/admin/generate")
async def admin_generate(req: Request):
    admin = _require_admin(req)
    if not admin:
        return HTMLResponse("<h1>403</h1>", status_code=403)
    form = await _form(req)
    label = (form.get("label") or "").strip()[:60] or "member"
    days_raw = (form.get("days") or "30").strip()
    if days_raw == "life":
        days = None
    else:
        try:
            days = int(days_raw)
        except Exception:
            days = 30
    code = _gen_code()
    conn = _db()
    conn.execute(
        "INSERT INTO invites (code_hash, label, days, created_at, created_by) VALUES (?, ?, ?, ?, ?)",
        (_code_hash(code), label, days, datetime.now().isoformat(timespec="seconds"), admin),
    )
    conn.commit()
    conn.close()
    return _admin_page(admin, flash_code=code, flash_label=label)


@app.post("/admin/revoke")
async def admin_revoke(req: Request):
    admin = _require_admin(req)
    if not admin:
        return HTMLResponse("<h1>403</h1>", status_code=403)
    form = await _form(req)
    try:
        iid = int(form.get("invite_id") or 0)
    except Exception:
        iid = 0
    conn = _db()
    conn.execute("DELETE FROM invites WHERE id = ? AND used_by IS NULL", (iid,))
    conn.commit()
    conn.close()
    return _admin_page(admin)


@app.post("/admin/member")
async def admin_member(req: Request):
    admin = _require_admin(req)
    if not admin:
        return HTMLResponse("<h1>403</h1>", status_code=403)
    form = await _form(req)
    target = (form.get("username") or "").strip().lower()
    action = (form.get("action") or "").strip()
    row = _get_user(target)
    if row is not None and target != admin:
        conn = _db()
        today = datetime.now().date()
        if action == "extend30" and row["member_until"]:
            base = today
            try:
                d0 = datetime.fromisoformat(row["member_until"]).date()
                if d0 > base:
                    base = d0
            except Exception:
                pass
            conn.execute("UPDATE users SET member_until = ? WHERE username = ?", ((base + timedelta(days=30)).isoformat(), target))
        elif action == "lifetime":
            conn.execute("UPDATE users SET member_until = NULL WHERE username = ?", (target,))
        elif action == "ban":
            conn.execute("UPDATE users SET banned = 1 WHERE username = ?", (target,))
        elif action == "unban":
            conn.execute("UPDATE users SET banned = 0 WHERE username = ?", (target,))
        conn.commit()
        conn.close()
    return _admin_page(admin)


# ==========================
# WEBSOCKET CHAT
# ==========================

class Hub:
    def __init__(self):
        self.rooms = {}  # room key -> {username: ws}
        self.online = {}  # username -> ws (every connected socket, any room)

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


# ==========================
# VOICE + VIDEO CALLS (v5.4 voice, v5.5 video) — 1-to-1 WebRTC in DMs.
# Signaling state machine (server relays, clients drive):
#   caller call_invite (no SDP yet) -> callee call_accept -> caller
#   builds the RTCPeerConnection and sends call_offer -> callee
#   call_answer -> call_ice both ways -> call_end. call_reject /
#   call_cancel / call_busy / disconnect tear the state down.
# CALLS maps username -> {"partner", "room", "state", "video"}. The
# invite carries "video": true for video calls; the server remembers
# it so missed-call lines read 📹. The server only ever relays a
# signal between the two members of the DM room the signal names —
# group rooms can never carry call signals.
# ==========================
CALLS = {}


def _call_room_partner(room_key, username):
    """The other member of a DM room key, or None if `username` is not
    one of its two members (or it isn't a DM room at all)."""
    if not room_key or not room_key.startswith("dm:"):
        return None
    parts = room_key[3:].split("|")
    if len(parts) != 2 or username not in parts:
        return None
    other = parts[0] if parts[1] == username else parts[1]
    return other or None


def _pop_call(username):
    """Clear call state for `username` and their partner; returns the
    cleared state dict (or None if they weren't in a call)."""
    st = CALLS.pop(username, None)
    if st:
        CALLS.pop(st["partner"], None)
    return st


async def _send_to(username, payload):
    """Send to a user's live socket wherever they are. True if delivered."""
    target = hub.online.get(username)
    if target is not None:
        try:
            await target.send_json(payload)
            return True
        except Exception:
            pass
    return False


async def _record_missed_call(room_key, caller, caller_callsign, video=False):
    """Drop the '📞 Missed call' line into a DM thread (as the caller)
    and deliver it live to the partner if they are around. Video calls
    (v5.5) record '📹 Missed video call' instead."""
    label = "📹 Missed video call" if video else "📞 Missed call"
    ts = _now()
    conn = _db()
    cur = conn.execute(
        "INSERT INTO messages (room, username, callsign, body, ts) VALUES (?, ?, ?, ?, ?)",
        (room_key, caller, caller_callsign, label, ts),
    )
    mid = cur.lastrowid
    conn.commit()
    conn.close()
    payload = {"type": "msg", "id": mid, "room": room_key, "callsign": caller_callsign,
               "username": caller, "body": label, "ts": ts}
    await hub.broadcast(room_key, payload)
    partner = _call_room_partner(room_key, caller)
    if partner and hub.rooms.get(room_key, {}).get(partner) is None:
        await _send_to(partner, payload)


def _vapid_keys():
    """(public_b64url, private_pem). Env wins; otherwise generated once and
    kept in the app's own DB on the volume — never leaves E's platform."""
    pub = (os.getenv("VAPID_PUBLIC_KEY") or "").strip()
    priv = (os.getenv("VAPID_PRIVATE_KEY") or "").strip()
    if pub and priv:
        return pub, priv
    conn = _db()
    row = conn.execute("SELECT v FROM kv WHERE k = 'vapid_public'").fetchone()
    if row is not None:
        pub = row["v"]
        priv = conn.execute("SELECT v FROM kv WHERE k = 'vapid_private'").fetchone()["v"]
        conn.close()
        return pub, priv
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    # raw 32-byte private value, base64url — the format pywebpush/VAPID loads
    priv = base64.urlsafe_b64encode(
        key.private_numbers().private_value.to_bytes(32, "big")
    ).decode().rstrip("=")
    pub_bytes = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    pub = base64.urlsafe_b64encode(pub_bytes).decode().rstrip("=")
    conn.execute("INSERT INTO kv (k, v) VALUES ('vapid_public', ?)", (pub,))
    conn.execute("INSERT INTO kv (k, v) VALUES ('vapid_private', ?)", (priv,))
    conn.commit()
    conn.close()
    return pub, priv


def _send_web_push(username, title, body, tag):
    """Blocking — call via asyncio.to_thread. Prunes dead subscriptions."""
    if not _PUSH_OK:
        return
    try:
        _, priv = _vapid_keys()
    except Exception:
        return
    conn = _db()
    subs = conn.execute("SELECT * FROM push_subs WHERE username = ?", (username,)).fetchall()
    conn.close()
    if not subs:
        return
    payload = json.dumps({"title": title, "body": (body or "")[:120], "tag": tag, "url": "/"})
    dead = []
    for sub in subs:
        try:
            webpush(
                subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                data=payload,
                vapid_private_key=priv,
                vapid_claims={"sub": "mailto:billygold8@gmail.com"},
                timeout=10,
            )
        except WebPushException as e:
            if e.response is not None and e.response.status_code in (404, 410):
                dead.append(sub["endpoint"])
        except Exception:
            pass
    if dead:
        conn = _db()
        for ep in dead:
            conn.execute("DELETE FROM push_subs WHERE endpoint = ?", (ep,))
        conn.commit()
        conn.close()


async def _push_dm(room_key, payload, sender):
    """Deliver a DM payload straight to the other party's socket, even when
    they are looking at a different room — powers DM alerts/badges."""
    if not room_key.startswith("dm:"):
        return
    for other in room_key[3:].split("|"):
        if other == sender or other == BOT_USER:
            continue
        target = hub.online.get(other)
        if target is not None and hub.rooms.get(room_key, {}).get(other) is not target:
            try:
                await target.send_json(payload)
            except Exception:
                pass
        elif target is None:
            await asyncio.to_thread(
                _send_web_push,
                other,
                "🦎 DM from " + (payload.get("callsign") or sender),
                "📷 Photo" if payload.get("kind") == "photo" else (payload.get("body") or ""),
                "eml-dm-" + sender,
            )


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
    if _member_state(row) != "ok":
        await ws.close(code=4403)
        return
    callsign = row["callsign"]
    await ws.accept()
    hub.online[username] = ws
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
                    _cur = conn.execute(
                        "INSERT INTO messages (room, username, callsign, body, ts) VALUES (?, ?, ?, ?, ?)",
                        (room, username, callsign, body, ts),
                    )
                    _mid = _cur.lastrowid
                    conn.commit()
                    conn.close()
                    _payload = {"type": "msg", "id": _mid, "room": room, "callsign": callsign, "username": username, "body": body, "ts": ts}
                    await hub.broadcast(room, _payload)
                    await _push_dm(room, _payload, username)
                    asyncio.create_task(_maybe_bot_reply(room, username, body))
            elif kind == "del":
                try:
                    mid = int(data.get("id") or 0)
                except (TypeError, ValueError):
                    mid = 0
                if mid:
                    conn = _db()
                    mrow = conn.execute("SELECT room, username, kind, body FROM messages WHERE id = ?", (mid,)).fetchone()
                    if mrow and (mrow["username"] == username or _is_admin(username)):
                        conn.execute("DELETE FROM messages WHERE id = ?", (mid,))
                        conn.commit()
                        if mrow["kind"] == "photo":
                            _delete_upload(mrow["body"])
                        await hub.broadcast(mrow["room"], {"type": "deleted", "room": mrow["room"], "id": mid})
                    conn.close()
            elif kind == "clear_dm":
                if room.startswith("dm:"):
                    conn = _db()
                    _prows = conn.execute("SELECT body FROM messages WHERE room = ? AND kind = 'photo'", (room,)).fetchall()
                    conn.execute("DELETE FROM messages WHERE room = ?", (room,))
                    conn.commit()
                    conn.close()
                    for _pr in _prows:
                        _delete_upload(_pr["body"])
                    await hub.broadcast(room, {"type": "dm_cleared", "room": room})
            elif kind and kind.startswith("call_"):
                room_key = (data.get("room") or "")
                partner = _call_room_partner(room_key, username)
                if partner is None or partner == BOT_USER:
                    pass  # not a DM of the sender's — the signal dies here
                elif kind == "call_invite":
                    if username in CALLS:
                        pass  # caller is already in a call — ignore
                    elif partner in CALLS:
                        await _send_to(username, {"type": "call_busy", "room": room_key, "from": partner})
                    elif _get_user(partner) is None:
                        pass
                    elif partner not in hub.online:
                        # Offline callee: missed-call line in the thread,
                        # a call push to their phone, "no answer" for caller.
                        _is_video = bool(data.get("video"))
                        await _record_missed_call(room_key, username, callsign, video=_is_video)
                        await asyncio.to_thread(
                            _send_web_push,
                            partner,
                            "📹 EML Chat video call" if _is_video else "📞 EML Chat call",
                            f"{callsign} is {'video calling' if _is_video else 'calling'} you — open the chat to answer",
                            "eml-call-" + username,
                        )
                        await _send_to(username, {"type": "call_ended", "room": room_key, "from": partner, "reason": "no_answer"})
                    else:
                        CALLS[username] = {"partner": partner, "room": room_key, "state": "ringing", "video": bool(data.get("video"))}
                        CALLS[partner] = {"partner": username, "room": room_key, "state": "ringing", "video": bool(data.get("video"))}
                        await _send_to(partner, {"type": "call_invite", "room": room_key, "from": username, "callsign": callsign, "video": bool(data.get("video"))})
                else:
                    st = CALLS.get(username)
                    if st is None or st["partner"] != partner or st["room"] != room_key:
                        pass  # no live call with that partner — drop it
                    elif kind == "call_accept":
                        if st["state"] == "ringing":
                            CALLS[username]["state"] = "active"
                            CALLS[partner]["state"] = "active"
                            await _send_to(partner, {"type": "call_accept", "room": room_key, "from": username})
                    elif kind == "call_reject":
                        _pop_call(username)
                        await _send_to(partner, {"type": "call_reject", "room": room_key, "from": username})
                    elif kind == "call_cancel":
                        was = st["state"]
                        _pop_call(username)
                        if data.get("reason") == "timeout" and was == "ringing":
                            await _record_missed_call(room_key, username, callsign, video=bool(st.get("video")))
                        await _send_to(partner, {"type": "call_cancel", "room": room_key, "from": username})
                    elif kind == "call_end":
                        _pop_call(username)
                        await _send_to(partner, {"type": "call_end", "room": room_key, "from": username})
                    elif kind in ("call_offer", "call_answer", "call_ice"):
                        fwd = {"type": kind, "room": room_key, "from": username}
                        if kind == "call_ice":
                            fwd["candidate"] = data.get("candidate")
                        else:
                            fwd["sdp"] = data.get("sdp")
                        await _send_to(partner, fwd)
    except WebSocketDisconnect:
        pass
    finally:
        _cst = _pop_call(username)
        if _cst:
            await _send_to(_cst["partner"], {"type": "call_ended", "room": _cst["room"], "from": username, "reason": "disconnect"})
        hub.rooms.get(room, {}).pop(username, None)
        if hub.online.get(username) is ws:
            hub.online.pop(username, None)


def _now():
    return datetime.now().strftime("%I:%M %p")


# ==========================
# PAGE
# ==========================

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EML CHAT — THE GREAT SLIME</title>
<meta name="description" content="EML Chat — E Magna Limo's own members platform. THE SLIME PIT, X7 SENTINEL room, private DMs, and SLIME AI. Members only.">
<meta property="og:type" content="website">
<meta property="og:site_name" content="EML CHAT">
<meta property="og:title" content="🦎 EML CHAT — THE GREAT SLIME">
<meta property="og:description" content="Our own platform. No algorithm. No gatekeepers. THE SLIME PIT · X7 SENTINEL · SLIME AI — members only.">
<meta property="og:url" content="https://eml-chat-production.up.railway.app/">
<meta property="og:image" content="https://eml-chat-production.up.railway.app/og-image.jpg">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="🦎 EML CHAT — THE GREAT SLIME">
<meta name="twitter:description" content="Our own platform. No algorithm. No gatekeepers. Members only.">
<meta name="twitter:image" content="https://eml-chat-production.up.railway.app/og-image.jpg">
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
  .delbtn { background:none; border:none; color:#777; font-size:11px; cursor:pointer; padding:2px 4px; margin-left:8px; letter-spacing:.5px; }
  .delbtn:hover { color:#ff5252; }
  #erase-convo { margin: 6px 0 2px; }
  #members { display:flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 2px; }
  #memberSearch { width:100%; box-sizing:border-box; margin:6px 0 2px; padding:9px 12px; font-size:14px; background:#101010; color:#eee; border:1px solid #333; border-radius:8px; }
  #members button { width:auto; padding: 8px 12px; font-size: 14px; background:#161616; color:#ddd; border:1px solid #333; font-weight: 600; }
  #members button.on { background:#39ff14; color:#04150a; }
  .members-title { color:#888; font-size: 12px; letter-spacing: 1px; margin-top: 10px; }
  #callbar { display:none; align-items:center; gap:8px; margin: 6px 0 2px; }
  #callbar button { width:auto; padding: 9px 14px; font-size: 14px; margin: 0; }
  #call-status { color:#39ff14; font-size: 14px; flex:1; min-height: 18px; }
  #btn-endcall { background:#ff5252; color:#fff; }
  #call-overlay { display:none; position:fixed; left:50%; transform:translateX(-50%); bottom:18px; width:min(92vw, 520px); background:#141414; border:2px solid #d4af37; border-radius:14px; padding:14px; z-index:60; box-shadow:0 8px 30px rgba(0,0,0,.6); }
  #call-overlay .who { font-size:17px; font-weight:800; color:#fff; margin-bottom:10px; }
  #call-overlay .row button { flex:1; width:auto; }
  #btn-answer { background:#39ff14; color:#04150a; }
  #btn-decline { background:#ff5252; color:#fff; }
  .m img.photo { display:block; max-width:100%; border-radius:10px; margin-top:4px; cursor:pointer; }
  #btn-photo { width:52px; flex:none; }
  #videostage { display:none; position:relative; background:#000; border:1px solid #262626; border-radius:12px; overflow:hidden; margin:6px 0; }
  #remote-video { width:100%; max-height:52vh; display:block; background:#000; }
  #local-video { position:absolute; right:8px; bottom:8px; width:27%; max-width:132px; border:2px solid #d4af37; border-radius:10px; background:#111; }
  #photo-view { display:none; position:fixed; inset:0; background:rgba(0,0,0,.93); z-index:90; align-items:center; justify-content:center; }
  #photo-view img { max-width:96vw; max-height:92vh; border-radius:8px; }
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

  <div id="lapsed" style="display:none">
    <p style="color:#ddd;line-height:1.55">🦎 Your membership time ran out, family. Your account and your name stay saved — renew and you're right back in. No new code, no new account.</p>
    <a href="https://payhip.com/b/7VHPN" target="_blank" rel="noopener"><button class="gold">🔁 RENEW — $20/month · tap to pay</button></a>
    <p style="color:#888;font-size:13px;line-height:1.5">Paying cash? Renew at the counter, 5934 Storer Ave, Cleveland — E taps one button and you're back in the same visit.</p>
    <p style="color:#888;font-size:13px;line-height:1.5">Already renewed? Tell E so he flips you back on, then tap Check my access:</p>
    <a href="https://ig.me/m/e_magna_limo" target="_blank" rel="noopener"><button class="ghost">💬 Tell E you renewed (Instagram DM)</button></a>
    <button class="ghost" onclick="location.reload()">✅ I renewed — check my access</button>
    <button class="ghost" id="notif-btn" onclick="enableNotifs()">🔔 Turn on DM notifications</button>
    <button class="ghost" onclick="doLogout()">Log out</button>
  </div>

  <div id="chat">
    <div class="me" id="me-line"></div>
    <a id="admin-link" href="/admin" style="display:none;color:#d4af37;font-size:13px;font-weight:800;letter-spacing:.5px;">⚙️ ADMIN — CODES &amp; MEMBERS</a>
    <div class="tabs">
      <button id="room-slime-pit" class="on" onclick="joinRoom('slime-pit')">🦎 THE SLIME PIT</button>
      <button id="room-x7-sentinel" onclick="joinRoom('x7-sentinel')">🤖 X7 SENTINEL</button>
    </div>
    <div class="members-title">🔒 PRIVATE DM — TAP A MEMBER · 🧠 SLIME AI ANSWERS 24/7 · SAY @slimeai IN A ROOM TO SUMMON IT</div>
    <input id="memberSearch" placeholder="🔍 Search members by name…" maxlength="40" oninput="renderMembers()" autocomplete="off">
    <div id="members"></div>
    <div class="view-label" id="view-label"></div>
    <button id="erase-convo" class="ghost" style="display:none" onclick="eraseConvo()">🧹 Erase this conversation</button>
    <div id="callbar">
      <span id="call-status"></span>
      <button id="btn-call" class="gold" onclick="startCall(false)">📞 Call</button>
      <button id="btn-vcall" class="gold" onclick="startCall(true)">📹 Video</button>
      <button id="btn-cam" class="ghost" style="display:none" onclick="toggleCam()">📷 On</button>
      <button id="btn-endcall" style="display:none" onclick="endCall(true)">✖ End call</button>
    </div>
    <div id="videostage">
      <video id="remote-video" autoplay playsinline></video>
      <video id="local-video" autoplay playsinline muted></video>
    </div>
    <div id="msgs"></div>
    <div class="row">
      <button id="btn-photo" onclick="document.getElementById('photo-in').click()">📷</button>
      <input id="photo-in" type="file" accept="image/*" style="display:none" onchange="sendPhoto(this)">
      <input id="msg-in" placeholder="Talk your talk…" maxlength="500" onkeydown="if(event.key==='Enter')sendMsg()">
      <button onclick="sendMsg()">Send</button>
    </div>
    <button class="ghost" onclick="doLogout()">Log out</button>
  </div>

  <div id="call-overlay">
    <div class="who" id="call-who">📞 Incoming call</div>
    <div class="row">
      <button id="btn-answer" onclick="answerCall()">✅ Answer</button>
      <button id="btn-decline" onclick="declineCall()">✖ Decline</button>
    </div>
  </div>
  <audio id="remote-audio" autoplay></audio>
  <div id="photo-view" onclick="this.style.display='none'"><img id="photo-full" alt="photo"></div>

<script>
let ws = null, view = {kind:'room', id:'slime-pit'}, me = null, memberList = [], unread = {};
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
  if(me.lapsed){
    document.getElementById('auth').style.display = 'none';
    document.getElementById('lapsed').style.display = 'block';
    return;
  }
  if(me.admin){ document.getElementById('admin-link').style.display = 'inline-block'; }
  document.getElementById('auth').style.display = 'none';
  document.getElementById('chat').style.display = 'block';
  document.getElementById('me-line').textContent = '🧠 ' + me.callsign + ' (@' + me.username + ')';
  refreshNotifBtn();
  if('Notification' in window && Notification.permission === 'granted') setupPush();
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
  renderMembers();
}
function renderMembers(){
  const q = (document.getElementById('memberSearch').value || '').trim().toLowerCase();
  const box = document.getElementById('members'); box.innerHTML = '';
  if(!memberList.length){ box.innerHTML = '<span style="color:#666;font-size:13px">No other members yet</span>'; return; }
  const shown = memberList.filter(m => !q || m.username.toLowerCase().includes(q) || (m.callsign || '').toLowerCase().includes(q));
  if(!shown.length){ box.innerHTML = '<span style="color:#666;font-size:13px">No member matches your search</span>'; return; }
  shown.forEach(m => {
    const b = document.createElement('button');
    b.textContent = m.callsign + ' (@' + m.username + ')';
    b.id = 'dm-' + m.username;
    if(view.kind === 'dm' && view.with === m.username) b.className = 'on';
    b.onclick = () => openDM(m.username);
    box.appendChild(b);
  });
  renderBadges();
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
  const ec = document.getElementById('erase-convo');
  if(ec) ec.style.display = (view.kind === 'dm') ? 'inline-block' : 'none';
  const cb = document.getElementById('callbar');
  if(cb) cb.style.display = (view.kind === 'dm') ? 'flex' : 'none';
  callUI();
  const lbl = document.getElementById('view-label');
  if(view.kind === 'dm'){
    const m = memberList.find(x => x.username === view.with);
    lbl.textContent = '🔒 PRIVATE DM — ' + (m ? m.callsign : view.with) + ' — only you two see this';
  } else lbl.textContent = '';
}
let audioCtx = null;
function blip(){
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if(audioCtx.state === 'suspended') audioCtx.resume();
    const t = audioCtx.currentTime;
    [880, 1318].forEach((f, i) => {
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.frequency.value = f; o.type = 'sine';
      g.gain.setValueAtTime(0.0001, t + i * 0.13);
      g.gain.exponentialRampToValueAtTime(0.16, t + i * 0.13 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + i * 0.13 + 0.12);
      o.connect(g); g.connect(audioCtx.destination);
      o.start(t + i * 0.13); o.stop(t + i * 0.13 + 0.13);
    });
  } catch(e){}
}
function updateTitle(){
  const total = Object.values(unread).reduce((a, b) => a + b, 0);
  document.title = total ? '(' + total + ') EML CHAT — THE GREAT SLIME' : 'EML CHAT — THE GREAT SLIME';
}
function renderBadges(){
  memberList.forEach(m => {
    const b = document.getElementById('dm-' + m.username);
    if(!b) return;
    const n = unread[m.username] || 0;
    b.textContent = m.callsign + ' (@' + m.username + ')' + (n ? ' 🔴 ' + n : '');
  });
  updateTitle();
}
function notifyDM(m){
  blip();
  try {
    if('Notification' in window && Notification.permission === 'granted'){
      new Notification('🦎 New DM — ' + (m.callsign || m.username), { body: (m.kind === 'photo' ? '📷 Photo' : (m.body || '').slice(0, 90)), tag: 'eml-dm-' + m.username });
    }
  } catch(e){}
}
function urlB64ToUint8Array(b64){
  const pad = '='.repeat((4 - b64.length % 4) % 4);
  const raw = atob((b64 + pad).replace(/-/g, '+').replace(/_/g, '/'));
  const arr = new Uint8Array(raw.length);
  for(let i = 0; i < raw.length; i++) arr[i] = raw.charCodeAt(i);
  return arr;
}
async function setupPush(){
  try {
    if(!('serviceWorker' in navigator) || !('PushManager' in window)) return false;
    const reg = await navigator.serviceWorker.register('/sw.js');
    const kr = await fetch('/api/push/key');
    if(!kr.ok) return false;
    const kd = await kr.json();
    if(!kd.enabled || !kd.key) return false;
    const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlB64ToUint8Array(kd.key) });
    await fetch('/api/push/subscribe', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(sub) });
    return true;
  } catch(e){ return false; }
}
async function enableNotifs(){
  try {
    if(!('Notification' in window)){ alert('This browser does not support notifications.'); return; }
    const p = await Notification.requestPermission();
    refreshNotifBtn();
    if(p === 'granted'){ await setupPush(); blip(); new Notification('🦎 EML CHAT', { body: 'DM notifications are ON — new DMs reach you even with the chat closed.' }); }
  } catch(e){}
}
function refreshNotifBtn(){
  const b = document.getElementById('notif-btn');
  if(!b) return;
  if(!('Notification' in window)){ b.style.display = 'none'; return; }
  if(Notification.permission === 'granted'){ b.textContent = '🔔 DM notifications ON'; b.disabled = true; }
  else if(Notification.permission === 'denied'){ b.textContent = '🔕 Notifications blocked — allow them in your browser settings'; }
}
function addMsg(m){
  if(m.type === 'msg' && m.room && m.room.indexOf('dm:') === 0 && me && m.username && m.username !== me.username && m.room !== viewKey()){
    unread[m.username] = (unread[m.username] || 0) + 1;
    renderBadges();
    notifyDM(m);
  }
  if(m.room && m.room !== viewKey()) return;
  const box = document.getElementById('msgs');
  if(m.type === 'deleted'){
    const el = box.querySelector('[data-mid="' + m.id + '"]');
    if(el) el.remove();
    return;
  }
  if(m.type === 'dm_cleared'){
    box.innerHTML = '';
    const sd = document.createElement('div'); sd.className = 'sys'; sd.textContent = '🧹 Conversation erased.';
    box.appendChild(sd);
    return;
  }
  const div = document.createElement('div');
  if(m.type === 'system' || !m.callsign){ div.className='sys'; div.textContent = m.body; }
  else { div.className='m'; div.innerHTML = '<b></b><span></span><div></div>';
    div.querySelector('b').textContent = m.callsign;
    div.querySelector('span').textContent = m.ts;
    if(m.kind === 'photo'){
      const img = document.createElement('img');
      img.className = 'photo'; img.src = m.body; img.alt = '📷 Photo'; img.loading = 'lazy';
      img.onclick = () => viewPhoto(m.body);
      div.querySelector('div').appendChild(img);
    } else div.querySelector('div').textContent = m.body;
    if(m.id){ div.dataset.mid = m.id;
      if(me && (me.admin || m.username === me.username)){
        const db = document.createElement('button');
        db.className = 'delbtn'; db.textContent = '✕ erase';
        db.onclick = () => eraseMsg(m.id);
        div.appendChild(db);
      }
    } }
  box.appendChild(div); box.scrollTop = box.scrollHeight;
}
function eraseMsg(id){
  if(!ws || ws.readyState !== 1) return;
  if(confirm('Erase this message for everyone?')) ws.send(JSON.stringify({type:'del', id}));
}
function eraseConvo(){
  if(!ws || ws.readyState !== 1) return;
  if(confirm('Erase this whole conversation for BOTH of you? This cannot be undone.')) ws.send(JSON.stringify({type:'clear_dm'}));
}
function connect(){
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(proto + '//' + location.host + '/ws');
  ws.onopen = () => {
    if(view.kind === 'dm') ws.send(JSON.stringify({type:'join', dm: view.with}));
    else if(view.id !== 'slime-pit') ws.send(JSON.stringify({type:'join', room: view.id}));
  };
  ws.onmessage = e => { const d = JSON.parse(e.data); if(CALL_TYPES.indexOf(d.type) >= 0) handleCall(d); else addMsg(d); };
  ws.onclose = () => setTimeout(() => { if(me) connect(); }, 3000);
}
async function joinRoom(rm){
  if(call.state !== 'idle') endCall(true);
  view = {kind:'room', id: rm};
  await loadHistory();
  if(ws && ws.readyState === 1) ws.send(JSON.stringify({type:'join', room: rm}));
}
async function openDM(username){
  if(call.state !== 'idle' && !(call.partner === username && (call.state === 'connecting' || call.state === 'incall'))) endCall(true);
  unread[username] = 0; renderBadges();
  view = {kind:'dm', with: username};
  await loadHistory();
  if(ws && ws.readyState === 1) ws.send(JSON.stringify({type:'join', dm: username}));
}
function sendMsg(){
  const inp = document.getElementById('msg-in');
  const body = inp.value.trim(); if(!body || !ws) return;
  ws.send(JSON.stringify({type:'msg', body})); inp.value = '';
}
function viewPhoto(url){
  const pv = document.getElementById('photo-view');
  document.getElementById('photo-full').src = url;
  pv.style.display = 'flex';
}
async function sendPhoto(inp){
  const f = inp.files && inp.files[0];
  inp.value = '';
  if(!f) return;
  if(f.size > 8 * 1024 * 1024){ alert('That photo is over 8MB — pick a smaller one.'); return; }
  const q = view.kind === 'dm' ? ('dm=' + encodeURIComponent(view.with)) : ('room=' + view.id);
  try {
    const r = await fetch('/api/upload?' + q, {method:'POST', headers:{'Content-Type': f.type || 'application/octet-stream'}, body: f});
    const d = await r.json().catch(()=>({}));
    if(!r.ok) throw new Error(d.error || 'Upload failed');
    // the server broadcasts the photo message to the room (incl. us)
  } catch(e){ alert(e.message); }
}
// ===== Voice + video calls (v5.4 voice, v5.5 video) — 1-to-1 WebRTC inside DMs =====
// State machine: caller sends call_invite (no SDP yet; "video":true
// for a video call) -> callee taps Answer (call_accept) -> caller
// builds the RTCPeerConnection and sends call_offer -> callee replies
// call_answer -> call_ice flows both ways until either side ends.
// Voice is getUserMedia {audio}; video adds {video} + the PiP stage.
// STUN only for now; a TURN relay can be added to ICE_SERVERS later
// for strict networks.
const CALL_TYPES = ['call_invite','call_accept','call_reject','call_busy','call_cancel','call_end','call_ended','call_offer','call_answer','call_ice'];
const ICE_SERVERS = [{urls: 'stun:stun.l.google.com:19302'}];
let call = { state:'idle', partner:null, room:null, pc:null, stream:null, startedAt:0, timerInt:null, ringInt:null, timeoutInt:null, video:false, camOn:true };
function wsSend(o){ if(ws && ws.readyState === 1) ws.send(JSON.stringify(o)); }
function callName(){ const m = memberList.find(x => x.username === call.partner); return m ? m.callsign : (call.partner || ''); }
function ringStart(){ ringStop(); blip(); call.ringInt = setInterval(blip, 1800); }
function ringStop(){ if(call.ringInt){ clearInterval(call.ringInt); call.ringInt = null; } }
function noteStatus(t){
  const st = document.getElementById('call-status');
  if(st) st.textContent = t;
  setTimeout(() => { if(call.state === 'idle' && st) st.textContent = ''; }, 4500);
}
function callUI(){
  const st = document.getElementById('call-status'), bc = document.getElementById('btn-call'), bv = document.getElementById('btn-vcall'), be = document.getElementById('btn-endcall');
  if(!st || !bc || !be) return;
  const ic = call.video ? '📹' : '📞';
  const inMedia = (call.state === 'connecting' || call.state === 'incall');
  const vs = document.getElementById('videostage');
  if(vs) vs.style.display = (call.video && inMedia) ? 'block' : 'none';
  const bcam = document.getElementById('btn-cam');
  if(bcam) bcam.style.display = (call.video && inMedia) ? '' : 'none';
  if(call.state === 'idle'){
    st.textContent = '';
    const hide = (view.kind === 'dm' && view.with === 'slimeai') ? 'none' : '';
    bc.style.display = hide;
    if(bv) bv.style.display = hide;
    be.style.display = 'none';
  } else if(call.state === 'calling'){ st.textContent = ic + ' Calling ' + callName() + '…'; bc.style.display = 'none'; if(bv) bv.style.display = 'none'; be.style.display = ''; }
  else if(call.state === 'ringing'){ st.textContent = ic + ' ' + callName() + ' is calling…'; bc.style.display = 'none'; if(bv) bv.style.display = 'none'; be.style.display = 'none'; }
  else if(call.state === 'connecting'){ st.textContent = ic + ' Connecting to ' + callName() + '…'; bc.style.display = 'none'; if(bv) bv.style.display = 'none'; be.style.display = ''; }
  else if(call.state === 'incall'){ bc.style.display = 'none'; if(bv) bv.style.display = 'none'; be.style.display = ''; }
}
function resetCall(){
  ringStop();
  if(call.timerInt){ clearInterval(call.timerInt); call.timerInt = null; }
  if(call.timeoutInt){ clearTimeout(call.timeoutInt); call.timeoutInt = null; }
  if(call.pc){ try{ call.pc.close(); }catch(e){} call.pc = null; }
  if(call.stream){ call.stream.getTracks().forEach(t => { try{ t.stop(); }catch(e){} }); call.stream = null; }
  const ra = document.getElementById('remote-audio'); if(ra) ra.srcObject = null;
  const rv = document.getElementById('remote-video'); if(rv) rv.srcObject = null;
  const lv = document.getElementById('local-video'); if(lv) lv.srcObject = null;
  const ov = document.getElementById('call-overlay'); if(ov) ov.style.display = 'none';
  call.state = 'idle'; call.partner = null; call.room = null; call.startedAt = 0; call.video = false; call.camOn = true;
  const cb2 = document.getElementById('btn-cam'); if(cb2) cb2.textContent = '📷 On';
  callUI();
}
function endCall(notify){
  if(call.state === 'idle') return;
  if(notify && call.room){
    if(call.state === 'calling') wsSend({type:'call_cancel', room: call.room});
    else if(call.state === 'ringing') wsSend({type:'call_reject', room: call.room});
    else wsSend({type:'call_end', room: call.room});
  }
  resetCall();
}
async function camStream(){
  call.stream = await navigator.mediaDevices.getUserMedia(call.video ? {audio:true, video:{facingMode:'user'}} : {audio:true});
  if(call.video){
    const lv = document.getElementById('local-video');
    if(lv) lv.srcObject = call.stream;
  }
  return call.stream;
}
function toggleCam(){
  if(!call.stream) return;
  const vt = call.stream.getVideoTracks()[0];
  if(!vt) return;
  call.camOn = !call.camOn;
  vt.enabled = call.camOn;
  const b = document.getElementById('btn-cam');
  if(b) b.textContent = call.camOn ? '📷 On' : '📷 Off';
}
function newPC(){
  const pc = new RTCPeerConnection({iceServers: ICE_SERVERS});
  pc.onicecandidate = e => { if(e.candidate) wsSend({type:'call_ice', room: call.room, candidate: e.candidate}); };
  pc.ontrack = e => {
    if(!e.streams || !e.streams[0]) return;
    if(call.video){ const rv = document.getElementById('remote-video'); if(rv) rv.srcObject = e.streams[0]; }
    else { const ra = document.getElementById('remote-audio'); if(ra) ra.srcObject = e.streams[0]; }
  };
  pc.onconnectionstatechange = () => {
    if(pc.connectionState === 'connected' && call.state !== 'idle'){
      call.state = 'incall'; call.startedAt = Date.now(); startTimer(); callUI();
    }
  };
  if(call.stream) call.stream.getTracks().forEach(t => pc.addTrack(t, call.stream));
  return pc;
}
function startTimer(){
  const st = document.getElementById('call-status');
  if(call.timerInt) clearInterval(call.timerInt);
  const tick = () => {
    const s = Math.floor((Date.now() - call.startedAt) / 1000);
    if(st) st.textContent = (call.video ? '📹' : '📞') + ' On call with ' + callName() + ' · ' + Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  };
  tick();
  call.timerInt = setInterval(tick, 1000);
}
function startCall(video){
  if(call.state !== 'idle' || view.kind !== 'dm' || !me) return;
  call.partner = view.with; call.room = viewKey(); call.state = 'calling'; call.video = !!video; call.camOn = true;
  wsSend({type:'call_invite', room: call.room, video: call.video});
  ringStart();
  call.timeoutInt = setTimeout(() => {
    if(call.state === 'calling'){
      wsSend({type:'call_cancel', room: call.room, reason: 'timeout'});
      resetCall();
      noteStatus('📞 No answer');
    }
  }, 30000);
  callUI();
}
async function answerCall(){
  if(call.state !== 'ringing') return;
  const from = call.partner;
  ringStop();
  if(call.timeoutInt){ clearTimeout(call.timeoutInt); call.timeoutInt = null; }
  const ov = document.getElementById('call-overlay'); if(ov) ov.style.display = 'none';
  call.state = 'connecting';
  callUI();
  if(view.kind !== 'dm' || view.with !== from) await openDM(from);
  try { await camStream(); }
  catch(e){ alert('Camera/mic blocked — allow microphone and camera access to take calls.'); wsSend({type:'call_reject', room: call.room}); resetCall(); return; }
  wsSend({type:'call_accept', room: call.room});
}
function declineCall(){
  if(call.state !== 'ringing') return;
  wsSend({type:'call_reject', room: call.room});
  resetCall();
}
async function handleCall(d){
  if(d.type === 'call_invite'){
    if(call.state !== 'idle'){ wsSend({type:'call_reject', room: d.room}); return; }
    call.partner = d.from; call.room = d.room; call.state = 'ringing'; call.video = !!d.video; call.camOn = true;
    const who = document.getElementById('call-who');
    if(who) who.textContent = (call.video ? '📹 ' : '📞 ') + (d.callsign || d.from) + (call.video ? ' is video calling you…' : ' is calling you…');
    const ov = document.getElementById('call-overlay'); if(ov) ov.style.display = 'block';
    ringStart();
    call.timeoutInt = setTimeout(() => { if(call.state === 'ringing'){ wsSend({type:'call_reject', room: call.room}); resetCall(); } }, 35000);
    callUI();
    return;
  }
  if(!call.partner || d.from !== call.partner) return;
  switch(d.type){
    case 'call_accept': {
      if(call.state !== 'calling') return;
      ringStop();
      if(call.timeoutInt){ clearTimeout(call.timeoutInt); call.timeoutInt = null; }
      call.state = 'connecting'; callUI();
      try { await camStream(); }
      catch(e){ alert('Camera/mic blocked — allow microphone and camera access to make calls.'); endCall(true); return; }
      call.pc = newPC();
      try {
        const offer = await call.pc.createOffer();
        await call.pc.setLocalDescription(offer);
        wsSend({type:'call_offer', room: call.room, sdp: call.pc.localDescription});
      } catch(e){ endCall(true); }
      break;
    }
    case 'call_offer': {
      if(call.state !== 'connecting') return;
      try {
        if(!call.pc) call.pc = newPC();
        await call.pc.setRemoteDescription(new RTCSessionDescription(d.sdp));
        const ans = await call.pc.createAnswer();
        await call.pc.setLocalDescription(ans);
        wsSend({type:'call_answer', room: call.room, sdp: call.pc.localDescription});
      } catch(e){ endCall(true); }
      break;
    }
    case 'call_answer':
      if(call.pc && d.sdp){ try{ await call.pc.setRemoteDescription(new RTCSessionDescription(d.sdp)); }catch(e){} }
      break;
    case 'call_ice':
      if(call.pc && d.candidate){ try{ await call.pc.addIceCandidate(new RTCIceCandidate(d.candidate)); }catch(e){} }
      break;
    case 'call_reject': { const ic = call.video ? '📹' : '📞'; resetCall(); noteStatus(ic + ' Call declined'); break; }
    case 'call_busy': resetCall(); noteStatus('📞 Busy — on another call'); break;
    case 'call_cancel': { const ic = call.video ? '📹' : '📞'; resetCall(); noteStatus(ic + ' Missed call'); break; }
    case 'call_end': { const ic = call.video ? '📹' : '📞'; resetCall(); noteStatus(ic + ' Call ended'); break; }
    case 'call_ended': { const ic = call.video ? '📹' : '📞'; resetCall(); noteStatus(d.reason === 'no_answer' ? ic + ' No answer' : ic + ' Call ended'); break; }
  }
}
async function doLogout(){ await fetch('/api/logout', {method:'POST'}); location.reload(); }
fetch('/api/me').then(r => { if(r.ok) enter(); });
</script></div></body></html>"""



# ==========================
# WEB PUSH — service worker, manifest, subscriptions (v5)
# ==========================

SW_JS = """
self.addEventListener('push', function(event){
  var d = {};
  try { d = event.data.json(); } catch(e) { d = { title: 'EML CHAT', body: event.data ? event.data.text() : '' }; }
  var title = d.title || '🦎 EML CHAT';
  var opts = {
    body: d.body || 'You have a new DM',
    tag: d.tag || 'eml-dm',
    icon: '/og-image.jpg',
    badge: '/og-image.jpg',
    data: { url: d.url || '/' }
  };
  event.waitUntil(self.registration.showNotification(title, opts));
});
self.addEventListener('notificationclick', function(event){
  event.notification.close();
  var url = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil(clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function(list){
    for (var i = 0; i < list.length; i++) {
      if ('focus' in list[i]) return list[i].focus();
    }
    if (clients.openWindow) return clients.openWindow(url);
  }));
});
"""


@app.get("/sw.js")
async def service_worker():
    return Response(SW_JS, media_type="application/javascript", headers={"Service-Worker-Allowed": "/"})


@app.get("/manifest.json")
async def manifest():
    return {
        "name": "EML CHAT — E Magna Limo",
        "short_name": "EML CHAT",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#0a0a0a",
        "theme_color": "#0a0a0a",
        "icons": [{"src": "/og-image.jpg", "sizes": "1200x630", "type": "image/jpeg"}],
    }


@app.get("/api/push/key")
async def push_key(req: Request):
    if not _auth_user(req):
        return JSONResponse({"error": "not logged in"}, status_code=401)
    if not _PUSH_OK:
        return {"enabled": False, "key": ""}
    try:
        pub, _ = _vapid_keys()
    except Exception:
        return {"enabled": False, "key": ""}
    return {"enabled": True, "key": pub}


@app.post("/api/push/subscribe")
async def push_subscribe(req: Request):
    username = _auth_user(req)
    if not username:
        return JSONResponse({"error": "not logged in"}, status_code=401)
    data = await req.json()
    endpoint = (data.get("endpoint") or "").strip()
    keys = data.get("keys") or {}
    p256dh = (keys.get("p256dh") or "").strip()
    auth = (keys.get("auth") or "").strip()
    if not (endpoint and p256dh and auth):
        return JSONResponse({"error": "bad subscription"}, status_code=400)
    conn = _db()
    conn.execute(
        """INSERT INTO push_subs (endpoint, username, p256dh, auth, created_at) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(endpoint) DO UPDATE SET username = excluded.username, p256dh = excluded.p256dh, auth = excluded.auth""",
        (endpoint, username, p256dh, auth, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


@app.post("/api/push/unsubscribe")
async def push_unsubscribe(req: Request):
    username = _auth_user(req)
    if not username:
        return JSONResponse({"error": "not logged in"}, status_code=401)
    data = await req.json()
    endpoint = (data.get("endpoint") or "").strip()
    conn = _db()
    conn.execute("DELETE FROM push_subs WHERE endpoint = ? AND username = ?", (endpoint, username))
    conn.commit()
    conn.close()
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
async def index():
    return PAGE


@app.get("/og-image.jpg")
async def og_image():
    return Response(content=OG_IMAGE_BYTES, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})
