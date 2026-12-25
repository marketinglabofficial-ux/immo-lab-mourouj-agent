"""Optional notifications when new El Mourouj prospects are added to Immo Lab CRM."""

from __future__ import annotations

import json
import os
import smtplib
import urllib.parse
import urllib.request
from email.message import EmailMessage
from typing import Any


def format_summary_text(added: list[dict[str, Any]], crm_url: str = "https://immo-lab-crm.ai.studio") -> str:
    rent_count = sum(1 for p in added if p.get("category") == "RENT")
    sale_count = sum(1 for p in added if p.get("category") == "SALE")
    lines = [
        f"Immo Lab CRM — {len(added)} new El Mourouj prospect(s) added ({rent_count} RENT, {sale_count} SALE)",
        "Please check and call these new direct-owner leads:",
        "",
    ]
    for i, p in enumerate(added[:20], 1):
        price = f"{p['estimatedPrice']:,} DT" if p.get("estimatedPrice") else "Price to confirm"
        phone = p.get("phone") or "No phone"
        comp = f" {p['composition']}" if p.get("composition") else ""
        lines.append(
            f"{i}. [{p['category']}] {p['location']} —{comp} {p.get('type', '')} | {price} | {phone}"
        )
        lines.append(f"   {p.get('title', '')}")
        if p.get("link"):
            lines.append(f"   {p['link']}")
    if len(added) > 20:
        lines.append(f"... and {len(added) - 20} more in CRM.")
    lines.append("")
    lines.append(f"Open CRM: {crm_url}")
    return "\n".join(lines)


def send_telegram(message: str, bot_token: str, chat_id: str) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    data = urllib.parse.urlencode(
        {
            "chat_id": chat_id,
            "text": message[:4000],
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def send_webhook(webhook_url: str, payload: dict[str, Any]) -> None:
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def send_email_smtp(subject: str, body: str) -> None:
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASSWORD"]
    to_addr = os.environ["NOTIFY_EMAIL_TO"]
    from_addr = os.environ.get("NOTIFY_EMAIL_FROM", user)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg.set_content(body)

    with smtplib.SMTP(host, port, timeout=20) as server:
        server.starttls()
        server.login(user, password)
        server.send_message(msg)


def notify_new_prospects(added: list[dict[str, Any]]) -> list[str]:
    """Send notifications on every configured channel. Returns channels used."""
    if not added:
        return []

    text = format_summary_text(added)
    subject = f"Immo Lab: {len(added)} new El Mourouj prospect(s) to check"
    sent_channels: list[str] = []

    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        try:
            send_telegram(text, tg_token, tg_chat)
            sent_channels.append("telegram")
        except Exception as exc:
            print(f"[notify] telegram error: {exc}")

    webhook_url = os.environ.get("WEBHOOK_URL", "").strip()
    if webhook_url:
        try:
            send_webhook(
                webhook_url,
                {"text": text, "count": len(added), "prospects": added},
            )
            sent_channels.append("webhook")
        except Exception as exc:
            print(f"[notify] webhook error: {exc}")

    if all(os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "NOTIFY_EMAIL_TO")):
        try:
            send_email_smtp(subject, text)
            sent_channels.append("email")
        except Exception as exc:
            print(f"[notify] email error: {exc}")

    if not sent_channels:
        print("[notify] No notification channel configured; printing summary to Cloud Logging:\n")
        print(text)
    return sent_channels
