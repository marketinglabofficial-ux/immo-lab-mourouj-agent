"""Interactive Telegram Bot webhook server for Immo Lab CRM (Cloud Run Service).

Makes @Immo_Lab_bot behave like a real estate assistant employee:
  - /start, /help   Show menu of commands
  - /status         Live Immo Lab CRM summary (properties, clients, prospects, visits)
  - /call [N]       Show the newest TO_CALL owner prospects with phone & link
  - /run            Run a live El Mourouj sweep (<=30d, direct owners), save new leads
  - /run rent|sale  Run a sweep filtered to RENT or SALE only
  - Free text       Understands simple messages ("status", "call", "search", "mourouj 6")

Zero external dependencies (Python 3.12 stdlib only).
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from mcp_client import ImmoLabMCPClient
from notifier import format_summary_text, send_telegram
from tayara_scraper import fetch_recent_mourouj_candidates, normalize_phone
from main import _extract_existing_keys, to_crm_prospect

MCP_URL = os.environ.get("IMMO_LAB_MCP_URL", "https://immo-lab-crm.ai.studio/mcp")
MCP_TOKEN = os.environ.get("IMMO_LAB_MCP_TOKEN", "").strip()
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
ALLOWED_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
MAX_AGE_DAYS = int(os.environ.get("MAX_AGE_DAYS", "30"))
RESIDENTIAL_ONLY = os.environ.get("RESIDENTIAL_ONLY", "false").lower() == "true"

_run_lock = threading.Lock()


def _reply(chat_id: str, text: str) -> None:
    if not TG_TOKEN:
        print(f"[bot] (no TELEGRAM_BOT_TOKEN) reply to {chat_id}: {text}")
        return
    try:
        send_telegram(text, TG_TOKEN, chat_id)
    except Exception as exc:
        print(f"[bot] send_telegram failed: {exc}")


def _mcp_connect() -> ImmoLabMCPClient:
    if not MCP_TOKEN:
        raise RuntimeError("IMMO_LAB_MCP_TOKEN is not configured.")
    client = ImmoLabMCPClient(MCP_URL, MCP_TOKEN)
    client.connect()
    return client


def _handle_status(chat_id: str) -> None:
    client = _mcp_connect()
    summary = client.call_tool("get_crm_summary", {})
    if not isinstance(summary, dict):
        _reply(chat_id, f"CRM Summary:\n{summary}")
        return
    lines = [
        "📊 Immo Lab CRM — Live Status",
        f"• Prospects total: {summary.get('prospectsTotal', '?')}",
        f"• Properties: {summary.get('propertiesTotal', '?')} "
        f"({summary.get('rentAvailable', 0)} rent avail, {summary.get('saleAvailable', 0)} sale avail)",
        f"• Published on website: {summary.get('publishedOnWebsite', '?')}",
        f"• Clients: {summary.get('clientsTotal', '?')}",
        f"• Visits: {summary.get('visitsTotal', '?')}",
        "",
        "Open CRM: https://immo-lab-crm.ai.studio",
    ]
    _reply(chat_id, "\n".join(lines))


def _handle_call(chat_id: str, arg: str = "") -> None:
    limit = 5
    if arg.strip().isdigit():
        limit = max(1, min(15, int(arg.strip())))
    client = _mcp_connect()
    found: list[dict[str, Any]] = []
    for cat in ("RENT", "SALE"):
        data = client.call_tool("search_prospects", {"category": cat, "status": "TO_CALL", "limit": limit})
        if isinstance(data, dict):
            found.extend(data.get("prospects", []))
    # Keep those with a phone number first
    with_phone = [p for p in found if (p.get("phone") or "").strip()]
    picks = (with_phone or found)[:limit]
    if not picks:
        _reply(chat_id, "No TO_CALL prospects found right now.")
        return
    lines = [f"📞 Next {len(picks)} TO_CALL prospects in Immo Lab CRM:", ""]
    for i, p in enumerate(picks, 1):
        price = f"{p['estimatedPrice']:,} DT" if p.get("estimatedPrice") else "Price to confirm"
        phone = p.get("phone") or "No phone"
        lines.append(f"{i}. [{p.get('category', '')}] {p.get('location', '')} | {price}")
        lines.append(f"   Owner: {p.get('ownerName', 'N/A')} — {phone}")
        if p.get("title"):
            lines.append(f"   {p['title']}")
        if p.get("link"):
            lines.append(f"   {p['link']}")
    _reply(chat_id, "\n".join(lines))


def _handle_run_async(chat_id: str, category_filter: str | None = None, zone_filter: str | None = None) -> None:
    if not _run_lock.acquire(blocking=False):
        _reply(chat_id, "⏳ A search is already running — I'll message you as soon as it finishes.")
        return
    try:
        label = "El Mourouj"
        if zone_filter:
            label = zone_filter
        tx_label = f" ({category_filter})" if category_filter else ""
        _reply(chat_id, f"🔎 Searching {label}{tx_label} for recent direct-owner listings (≤ {MAX_AGE_DAYS}d)...")

        candidates = fetch_recent_mourouj_candidates(
            max_age_days=MAX_AGE_DAYS,
            residential_only=RESIDENTIAL_ONLY,
        )
        if category_filter:
            candidates = [c for c in candidates if c.get("category") == category_filter]
        if zone_filter:
            zf = zone_filter.lower()
            candidates = [c for c in candidates if zf in (c.get("location") or "").lower()]

        client = _mcp_connect()
        existing = client.list_all_prospects()
        existing_phones, existing_links = _extract_existing_keys(existing)

        added: list[dict[str, Any]] = []
        batch_phones: set[str] = set()
        for item in candidates:
            all_ph = item.get("allPhones") or []
            url_clean = item["url"].rstrip("/")
            if url_clean in existing_links or any(p in existing_phones for p in all_ph):
                continue
            if any(p in batch_phones for p in all_ph):
                continue
            prospect = to_crm_prospect(item)
            try:
                client.create_prospect(prospect)
                added.append(prospect)
                batch_phones.update(all_ph)
            except Exception as exc:
                print(f"[bot] create_prospect error: {exc}")
            if len(added) >= 20:
                break

        if added:
            _reply(chat_id, format_summary_text(added))
        else:
            _reply(
                chat_id,
                f"✅ Checked {len(candidates)} recent direct-owner listing(s) in {label}{tx_label} — "
                "all are already in your Immo Lab CRM. Nothing new to add!",
            )
    except Exception as exc:
        _reply(chat_id, f"⚠️ Search error: {exc}")
    finally:
        _run_lock.release()


def _handle_message(chat_id: str, text: str) -> None:
    if ALLOWED_CHAT_ID and str(chat_id) != str(ALLOWED_CHAT_ID):
        _reply(chat_id, "⛔ Unauthorized chat.")
        return

    raw = (text or "").strip()
    low = raw.lower()

    if low in ("/start", "/help", "help", "hi", "hello", "bonjour", "salut"):
        _reply(
            chat_id,
            "👋 Hi! I'm your Immo Lab real estate assistant.\n\n"
            "Commands you can send me anytime:\n"
            "• /run — Search El Mourouj 1–6 (≤30d, owners only) & add new prospects to CRM\n"
            "• /run rent or /run sale — Search only rent or sale\n"
            "• /mourouj6 (or 1–6) — Search a specific zone\n"
            "• /call — Show the next TO_CALL prospects with phone numbers\n"
            "• /status — Live Immo Lab CRM summary",
        )
        return

    if low.startswith("/status") or "status" in low or "summary" in low:
        _handle_status(chat_id)
        return

    if low.startswith("/call") or low.startswith("call"):
        arg = re.sub(r"^/?call\s*", "", low).strip()
        _handle_call(chat_id, arg)
        return

    m_zone = re.search(r"mourouj\s*([1-6])", low)
    if low.startswith("/run") or "search" in low or "find" in low or "cherche" in low or m_zone:
        cat_filter = None
        if "rent" in low or "location" in low or "louer" in low:
            cat_filter = "RENT"
        elif "sale" in low or "vente" in low or "vendre" in low:
            cat_filter = "SALE"
        zone_filter = f"Mourouj {m_zone.group(1)}" if m_zone else None
        t = threading.Thread(
            target=_handle_run_async,
            args=(chat_id, cat_filter, zone_filter),
            daemon=True,
        )
        t.start()
        return

    _reply(
        chat_id,
        "I didn't understand that command yet. Try:\n"
        "• /run — search & add new prospects\n"
        "• /call — next leads to call\n"
        "• /status — live CRM summary\n"
        "• /mourouj6 — search Mourouj 6",
    )


class WebhookHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Immo Lab Telegram Bot OK")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        # Always return 200 quickly so Telegram doesn't retry
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

        try:
            update = json.loads(body.decode("utf-8"))
        except Exception:
            return
        msg = update.get("message") or update.get("edited_message") or {}
        chat_id = str((msg.get("chat") or {}).get("id") or "")
        text = msg.get("text") or ""
        if chat_id and text:
            try:
                _handle_message(chat_id, text)
            except Exception as exc:
                print(f"[bot] error handling message: {exc}")
                _reply(chat_id, f"⚠️ Error: {exc}")

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[http] {fmt % args}")


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), WebhookHandler)
    print(f"[bot] Listening on :{port} (allowed chat: {ALLOWED_CHAT_ID or 'ANY'})")
    server.serve_forever()


if __name__ == "__main__":
    main()
