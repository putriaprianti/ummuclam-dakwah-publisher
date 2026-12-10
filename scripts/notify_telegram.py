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
import os
from typing import Optional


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
        resp = requests.post(
            url,
            json={
                "chat_id": chat_id,
                "text": ch,
                "parse_mode": parse_mode,
                "disable_web_page_preview": True,
            },
            timeout=30,
        )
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
    msg = (
        f"<b>✅ UPLOAD SUKSES — @ummuclam</b>\n"
        f"• <b>Episode:</b> <code>{slug}</code>\n"
        f"• <b>Platform:</b> <code>{platform}</code>\n"
        f"• <b>Waktu USA (NY):</b> {ny_time}\n"
        f"• <b>Judul/Caption:</b> {title_or_caption[:120]}\n"
    )
    if live_url:
        msg += f"• <b>Link:</b> {live_url}\n"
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
    safe_err = error_detail.replace("<", "&lt;").replace(">", "&gt;")[:900]
    msg = (
        f"<b>🚨 GAGAL UPLOAD (Setelah {attempts}x Percobaan) — @ummuclam</b>\n"
        f"• <b>Episode:</b> <code>{slug}</code>\n"
        f"• <b>Platform:</b> <code>{platform}</code>\n"
        f"• <b>Waktu USA (NY):</b> {ny_time}\n"
        f"• <b>Error Terakhir:</b>\n<code>{safe_err}</code>\n\n"
        f"👉 <b>Tindakan:</b> Cek token/izin di GitHub Secrets atau jalankan ulang 1 klik di:\n"
        f"{actions_url}"
    )
    return send_telegram_message(msg, dry_run=dry_run)
