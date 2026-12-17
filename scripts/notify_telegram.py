#!/usr/bin/env python3
"""
Telegram Bot notifier for @ummuclam automation:
  - Publish success notifications (USA Prime Time)
  - Publish failure alerts (after 3x auto-retry) with exact error & rerun hint
  - Daily/Weekly YouTube & Instagram Analytics, Retention Diagnosis & Growth Report
Requires GitHub Secrets:
  - TELEGRAM_BOT_TOKEN (from @BotFather)
  - TELEGRAM_CHAT_ID   (your personal chat ID or private channel/group ID)
"""
import html
import os
import re
from typing import Optional

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html_for_fallback(text: str) -> str:
    """Convert HTML-formatted Telegram text into safe plain text for fallback delivery."""
    return html.unescape(_HTML_TAG_RE.sub("", text))


def send_telegram_message(text: str, parse_mode: str = "HTML", dry_run: bool = False) -> dict:
    # Telegram message limit is 4096 chars; split cleanly if longer
    chunks = []
    remaining = text.strip()
    while remaining:
        if len(remaining) <= 3900:
            chunks.append(remaining)
            break
        split_at = remaining.rfind("\n", 0, 3900)
        if split_at == -1:
            split_at = 3900
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:].lstrip("\n")

    if dry_run:
        print("=== [TELEGRAM DRY-RUN MESSAGE] ===")
        for idx, ch in enumerate(chunks, 1):
            print(f"--- Part {idx}/{len(chunks)} ({len(ch)} chars) ---")
            print(ch)
        print("=== [END TELEGRAM DRY-RUN] ===")
        return {"dry_run": True, "parts": len(chunks)}

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[Telegram] Skipped: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not configured.")
        return {"skipped": True, "reason": "missing_telegram_secrets"}

    import requests

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    sent_ids = []
    for ch in chunks:
        payload = {
            "chat_id": chat_id,
            "text": ch,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode

        resp = requests.post(url, json=payload, timeout=30)
        if resp.status_code == 400 and parse_mode:
            print(
                f"[Telegram] HTTP 400 with parse_mode={parse_mode!r}: {resp.text[:300]}. "
                "Retrying as plain text..."
            )
            fallback_payload = {
                "chat_id": chat_id,
                "text": _strip_html_for_fallback(ch)[:4096],
                "disable_web_page_preview": True,
            }
            resp = requests.post(url, json=fallback_payload, timeout=30)

        if not resp.ok:
            print(f"[Telegram] HTTP {resp.status_code} error: {resp.text[:300]}")
        resp.raise_for_status()
        sent_ids.append(resp.json().get("result", {}).get("message_id"))
    return {"sent": True, "message_ids": sent_ids}


def notify_publish_success(
    slug: str,
    platform: str,
    title_or_caption: str,
    live_url: Optional[str],
    ny_time: str,
    dry_run: bool = False,
) -> dict:
    safe_slug = html.escape(slug, quote=False)
    safe_platform = html.escape(platform, quote=False)
    safe_ny_time = html.escape(ny_time, quote=False)
    safe_title = html.escape(title_or_caption[:120], quote=False)
    msg = (
        f"<b>✅ UPLOAD SUKSES — @ummuclam</b>\n"
        f"• <b>Episode:</b> <code>{safe_slug}</code>\n"
        f"• <b>Platform:</b> <code>{safe_platform}</code>\n"
        f"• <b>Waktu USA (NY):</b> {safe_ny_time}\n"
        f"• <b>Judul/Caption:</b> {safe_title}\n"
    )
    if live_url:
        safe_url = html.escape(live_url, quote=False)
        msg += f"• <b>Link:</b> {safe_url}\n"
    return send_telegram_message(msg, dry_run=dry_run)


def notify_publish_failure(
    slug: str,
    platform: str,
    attempts: int,
    error_detail: str,
    repo: str,
    ny_time: str,
    dry_run: bool = False,
) -> dict:
    actions_url = f"https://github.com/{repo}/actions"
    safe_slug = html.escape(slug, quote=False)
    safe_platform = html.escape(platform, quote=False)
    safe_ny_time = html.escape(ny_time, quote=False)
    safe_err = html.escape(error_detail[:900], quote=False)
    safe_actions_url = html.escape(actions_url, quote=False)
    msg = (
        f"<b>🚨 GAGAL UPLOAD (Setelah {attempts}x Percobaan) — @ummuclam</b>\n"
        f"• <b>Episode:</b> <code>{safe_slug}</code>\n"
        f"• <b>Platform:</b> <code>{safe_platform}</code>\n"
        f"• <b>Waktu USA (NY):</b> {safe_ny_time}\n"
        f"• <b>Error Terakhir:</b>\n<code>{safe_err}</code>\n\n"
        f"👉 <b>Tindakan:</b> Cek token/izin di GitHub Secrets atau jalankan ulang 1 klik di:\n"
        f"{safe_actions_url}"
    )
    return send_telegram_message(msg, dry_run=dry_run)
