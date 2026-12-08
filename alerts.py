"""Notable-move alerts for global markets and macro policy, sent to Telegram.

Run every 30 minutes by GitHub Actions. Each alert is sent once: what has been
sent is remembered in state.json, which the workflow commits back to the repo.

Environment:
  TELEGRAM_BOT_TOKEN  bot token from @BotFather (GitHub secret)
  TELEGRAM_CHAT_ID    your chat id (GitHub secret); if missing, `--test`
                      replies to whoever last messaged the bot with their id
Flags:
  --test     send a test message (and help find the chat id)
  --digest   send the Markdown text in DIGEST_TEXT (titled DIGEST_TITLE) to Telegram
  --dry-run  print what would be sent; do not send or save state
"""

from __future__ import annotations

import html
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import feedparser
import requests

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "config.json").read_text())
STATE_FILE = ROOT / "state.json"
BRISBANE = ZoneInfo("Australia/Brisbane")
NOW = datetime.now(timezone.utc)
TODAY = NOW.astimezone(BRISBANE).date().isoformat()
UA = "Mozilla/5.0 (compatible; econ-alerts/1.0)"


# --------------------------------------------------------------------------- state

def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"sent": {}}


def save_state(state: dict) -> None:
    cutoff = (NOW - timedelta(days=10)).date().isoformat()
    state["sent"] = {k: v for k, v in state["sent"].items() if v >= cutoff}
    STATE_FILE.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")


# --------------------------------------------------------------------------- telegram

def telegram(method: str, **params) -> dict:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", data=params, timeout=20)
        body = r.json()
    except Exception as e:  # never let the token (it is in the URL) reach the logs
        raise RuntimeError(f"Telegram {method} failed: {type(e).__name__}") from None
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method} error: {body.get('description')}")
    return body["result"]


def send(text: str, chat_id: str) -> None:
    # Telegram caps messages at 4096 chars
    for i in range(0, len(text), 4000):
        telegram("sendMessage", chat_id=chat_id, text=text[i:i + 4000],
                 parse_mode="HTML", disable_web_page_preview="true")


# --------------------------------------------------------------------------- markets

def fetch_quotes(symbols: list[str]) -> dict[str, tuple[float, float, str]]:
    """Return {symbol: (previous_close, last_price, session_date)} from Yahoo's live quotes."""
    import yfinance as yf
    from concurrent.futures import ThreadPoolExecutor

    def one(sym):
        try:
            t = yf.Ticker(sym)
            fi = t.fast_info
            md = t.history_metadata
            def first(*vals):  # first real number; Yahoo leaves some fields empty per exchange
                for v in vals:
                    try:
                        if v is not None and not math.isnan(float(v)):
                            return float(v)
                    except (TypeError, ValueError):
                        pass
                return float("nan")
            last = first(fi["last_price"], md.get("regularMarketPrice"))
            prev = first(fi["regular_market_previous_close"], fi["previous_close"], md.get("previousClose"))
            if math.isnan(last) or math.isnan(prev):
                raise ValueError("no price")
            when = md.get("regularMarketTime")
            day = when.date().isoformat() if hasattr(when, "date") else TODAY
            return sym, (prev, last, day)
        except Exception as e:
            print(f"quote failed for {sym}: {type(e).__name__}")
            return sym, None

    with ThreadPoolExecutor(4) as pool:
        return {s: q for s, q in pool.map(one, symbols) if q}


def tier_for(value: float, tiers: list[float]) -> float | None:
    hit = [t for t in tiers if abs(value) >= t]
    return max(hit) if hit else None


def fmt_num(x: float) -> str:
    return f"{x:,.2f}" if abs(x) < 1000 else f"{x:,.0f}"


def check_markets(state: dict) -> list[str]:
    msgs = []
    cfg_m, cfg_y, cfg_v = CONFIG["markets"], CONFIG["yields"], CONFIG["vix"]
    symbols = [m["symbol"] for m in cfg_m] + [y["symbol"] for y in cfg_y] + [cfg_v["symbol"]]
    quotes = fetch_quotes(symbols)
    stale_before = (NOW - timedelta(days=4)).date().isoformat()

    def last_two(sym):
        q = quotes.get(sym)
        return q if q and q[2] >= stale_before and q[0] else None

    for m in cfg_m:
        lt = last_two(m["symbol"])
        if not lt:
            print(f"no data for {m['symbol']}")
            continue
        prev, last, day = lt
        pct = (last / prev - 1) * 100
        print(f"{m['name']:<16} {pct:+6.2f}%  ({day})")
        tier = tier_for(pct, m["tiers_pct"])
        if tier is None:
            continue
        key = f"mkt:{m['symbol']}:{day}:{'up' if pct > 0 else 'down'}:{tier}"
        if key in state["sent"]:
            continue
        state["sent"][key] = TODAY
        arrow = "🔺" if pct > 0 else "🔻"
        big = " — <b>large move</b>" if tier != m["tiers_pct"][0] else ""
        msgs.append(f"{arrow} <b>{html.escape(m['name'])}</b> ({html.escape(m['region'])}) {pct:+.1f}% to {fmt_num(last)}{big}")

    for y in cfg_y:
        lt = last_two(y["symbol"])
        if not lt:
            continue
        prev, last, day = lt
        bp = (last - prev) * 100
        print(f"{y['name']:<16} {bp:+6.1f} bp ({day})")
        tier = tier_for(bp, y["tiers_bp"])
        if tier is None:
            continue
        key = f"yld:{y['symbol']}:{day}:{'up' if bp > 0 else 'down'}:{tier}"
        if key in state["sent"]:
            continue
        state["sent"][key] = TODAY
        arrow = "🔺" if bp > 0 else "🔻"
        msgs.append(f"{arrow} <b>{html.escape(y['name'])}</b> {bp:+.0f} bp to {last:.2f}%")

    lt = last_two(cfg_v["symbol"])
    if lt:
        prev, last, day = lt
        level = max([l for l in cfg_v["levels"] if last >= l], default=None)
        jump = (last / prev - 1) * 100
        if level is not None and f"vix:{day}:{level}" not in state["sent"]:
            state["sent"][f"vix:{day}:{level}"] = TODAY
            msgs.append(f"😨 <b>VIX</b> (US fear gauge) at {last:.1f}, above {level}")
        elif jump >= cfg_v["jump_pct"] and f"vixjump:{day}" not in state["sent"]:
            state["sent"][f"vixjump:{day}"] = TODAY
            msgs.append(f"😨 <b>VIX</b> (US fear gauge) jumped {jump:+.0f}% to {last:.1f}")
    return msgs


# --------------------------------------------------------------------------- feeds

def published(entry) -> datetime | None:
    t = entry.get("published_parsed") or entry.get("updated_parsed")
    return datetime(*t[:6], tzinfo=timezone.utc) if t else None


def fetch_feed(url: str):
    for attempt in range(2):
        r = requests.get(url, headers={"User-Agent": UA}, timeout=20)
        if r.status_code in (429, 503) and attempt == 0:
            time.sleep(5)
            continue
        r.raise_for_status()
        return feedparser.parse(r.content)


def check_policy(state: dict) -> list[str]:
    msgs = []
    for f in CONFIG["policy_feeds"]:
        try:
            feed = fetch_feed(f["url"])
        except Exception as e:
            print(f"feed failed: {f['name']}: {e}")
            continue
        for e in feed.entries:
            title = e.get("title", "").strip()
            when = published(e)
            if when and when < NOW - timedelta(hours=48):
                continue
            if not re.search(f["include"], title, re.I):
                continue
            if f["exclude"] and re.search(f["exclude"], title, re.I):
                continue
            key = f"pol:{e.get('link') or title}"
            if key in state["sent"]:
                continue
            state["sent"][key] = TODAY
            link = html.escape(e.get("link", ""), quote=True)
            msgs.append(f"🏦 <b>{html.escape(f['name'])}</b>: <a href=\"{link}\">{html.escape(title)}</a>")
    return msgs


def check_headlines(state: dict) -> list[str]:
    patterns = {name: re.compile(p, re.I) for name, p in CONFIG["headline_patterns"].items()}
    ignore = re.compile(CONFIG["headline_ignore"], re.I)
    sources = [s.lower() for s in CONFIG["trusted_sources"]]
    found: dict[str, list[tuple[str, str]]] = {}
    seen_titles = set()
    for q in CONFIG["headline_searches"]:
        url = ("https://news.google.com/rss/search?q=" + quote_plus(f"{q} when:1d")
               + "&hl=en-AU&gl=AU&ceid=AU:en")
        try:
            feed = fetch_feed(url)
        except Exception as e:
            print(f"news search failed: {q}: {e}")
            continue
        finally:
            time.sleep(1)
        for e in feed.entries:
            title = e.get("title", "").strip()
            norm = re.sub(r"\W+", " ", title.lower()).strip()
            when = published(e)
            if norm in seen_titles or (when and when < NOW - timedelta(hours=24)):
                continue
            seen_titles.add(norm)
            # Google News titles end in " - Source"
            headline, _, source = title.rpartition(" - ")
            source = (e.get("source", {}).get("title") or source).lower()
            if not any(source.startswith(s) for s in sources) or ignore.search(headline):
                continue
            for name, pat in patterns.items():
                if pat.search(headline):
                    found.setdefault(name, []).append((title, e.get("link", "")))
                    break

    msgs = []
    for name, items in found.items():
        key = f"hl:{name}:{TODAY}"
        if key in state["sent"]:
            continue
        state["sent"][key] = TODAY
        lines = [f"📰 <b>{html.escape(name)}</b>"]
        for title, link in items[:CONFIG["max_headlines_per_topic"]]:
            lines.append(f"  • <a href=\"{html.escape(link, quote=True)}\">{html.escape(title)}</a>")
        msgs.append("\n".join(lines))
    return msgs


# --------------------------------------------------------------------------- main

def setup_test() -> None:
    if not os.environ.get("TELEGRAM_BOT_TOKEN"):
        sys.exit("TELEGRAM_BOT_TOKEN is not set: add it under Settings → Secrets and variables → Actions.")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if chat_id:
        send("✅ econ-alerts is connected. Notable market and policy moves will arrive here.", chat_id)
        print("Test message sent.")
        return
    bot = telegram("getMe")
    print(f"Token belongs to the bot @{bot['username']}.")
    updates = telegram("getUpdates")
    chats = set()
    for u in updates:
        for kind in ("message", "edited_message", "channel_post", "my_chat_member"):
            if kind in u:
                chats.add(u[kind]["chat"]["id"])
    if not chats:
        sys.exit(f"No messages found for @{bot['username']}. In Telegram, search for @{bot['username']}, "
                 "open the chat, press Start (or send 'hi'), then run this test again within 24 hours.")
    for cid in chats:
        send(f"👋 Your chat id is <code>{cid}</code>\n\nAdd it on GitHub as the secret "
             f"<b>TELEGRAM_CHAT_ID</b>, then run the test again.", str(cid))
    print("Sent the chat id to you in Telegram (not printed here, because these logs can be public).")


def markdown_to_telegram(md: str) -> str:
    """Convert the digest's simple Markdown (bold, bullets, links) to Telegram HTML."""
    text = html.escape(md.strip(), quote=False)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", lambda m: f'<a href="{m[2]}">{m[1]}</a>', text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?m)^#+\s*(.+)$", r"<b>\1</b>", text)
    text = re.sub(r"(?m)^(\s*)[-*] ", r"\1• ", text)
    return text


def send_digest() -> None:
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    body = os.environ.get("DIGEST_TEXT", "").strip()
    if not body:
        sys.exit("DIGEST_TEXT is empty: nothing to send.")
    title = os.environ.get("DIGEST_TITLE", "").strip() or "Economic digest"
    stamp = NOW.astimezone(BRISBANE).strftime("%a %d %b").replace(" 0", " ")
    send(f"📰 <b>{html.escape(title)}</b> · {stamp}\n\n" + markdown_to_telegram(body), chat_id)
    print("Digest sent.")


def main() -> None:
    args = set(sys.argv[1:])
    if "--digest" in args:
        send_digest()
        return
    if "--test" in args:
        setup_test()
        return
    dry = "--dry-run" in args or not os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not dry and not chat_id:
        sys.exit("TELEGRAM_CHAT_ID is not set: run the workflow with 'test' to find it.")

    state = load_state()
    sections = []
    for title, check in [("Markets", check_markets), ("Policy", check_policy), ("Headlines", check_headlines)]:
        try:
            msgs = check(state)
        except Exception as e:
            print(f"{title} check failed: {type(e).__name__}: {e}")
            continue
        if msgs:
            sections.append("\n".join(msgs))

    if not sections:
        print("Nothing new to alert.")
        if not dry:
            save_state(state)
        return

    stamp = NOW.astimezone(BRISBANE).strftime("%a %d %b, %I:%M %p").replace(" 0", " ")
    text = f"⚠️ <b>Economic alert</b> · {stamp} Brisbane\n\n" + "\n\n".join(sections)
    if dry:
        print("[dry run, not sent]\n" + text)
        return
    send(text, chat_id)
    save_state(state)
    print(f"Sent {len(sections)} section(s).")


if __name__ == "__main__":
    main()
