#!/usr/bin/env python3
"""
Safe Read-Only Live Connection Tester for @ummuclam (YouTube + Telegram + optional IG).
Does NOT upload any video or modify any channel data.
"""
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from notify_telegram import send_telegram_message

NY_TZ = ZoneInfo("America/New_York")


def test_youtube() -> tuple[bool, str]:
    missing = [k for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN") if not os.getenv(k, "").strip()]
    if missing:
        return False, f"Missing secrets: {', '.join(missing)}"

    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    cid_raw = os.environ["YT_CLIENT_ID"]
    csec_raw = os.environ["YT_CLIENT_SECRET"]
    rtok_raw = os.environ["YT_REFRESH_TOKEN"]

    cid = cid_raw.strip().strip('"').strip("'")
    csec = csec_raw.strip().strip('"').strip("'")
    rtok = rtok_raw.strip().strip('"').strip("'")

    # Safe boolean format diagnostics (prints ZERO secret characters)
    diag = {
        "cid_ends_apps_googleusercontent": cid.endswith(".apps.googleusercontent.com"),
        "cid_has_whitespace_or_json": any(ch in cid for ch in (" ", "\n", "{", "}")),
        "csec_starts_GOCSPX": csec.startswith("GOCSPX-"),
        "csec_has_whitespace_or_json": any(ch in csec for ch in (" ", "\n", "{", "}")),
        "rtok_starts_1_double_slash": rtok.startswith("1//"),
        "rtok_is_access_token_ya29": rtok.startswith("ya29."),
        "rtok_is_auth_code_4_slash": rtok.startswith("4/"),
        "rtok_has_quotes_or_whitespace": (rtok != rtok_raw) or any(ch in rtok for ch in (" ", "\n", "{", "}")),
        "rtok_len_bucket": "short(<30)" if len(rtok) < 30 else ("normal(30-160)" if len(rtok) <= 160 else "long(>160)"),
    }
    print(f"[YouTube Format Check] {diag}")

    creds = Credentials(
        token=None,
        refresh_token=rtok,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=cid,
        client_secret=csec,
    )
    creds.refresh(Request())

    yt = build("youtube", "v3", credentials=creds)
    resp = yt.channels().list(part="snippet,statistics", mine=True).execute()
    items = resp.get("items", [])
    if not items:
        return False, "OAuth token valid, tetapi tidak ada YouTube Channel pada akun Google ini."

    ch = items[0]
    title = ch["snippet"].get("title", "Unknown")
    custom_url = ch["snippet"].get("customUrl", "")
    subs = ch.get("statistics", {}).get("subscriberCount", "0")
    vids = ch.get("statistics", {}).get("videoCount", "0")

    # Quick read-only check for YouTube Analytics API
    analytics_status = "OK"
    try:
        yta = build("youtubeAnalytics", "v2", credentials=creds)
        end_d = datetime.now(NY_TZ).strftime("%Y-%m-%d")
        start_d = (datetime.now(NY_TZ) - timedelta(days=7)).strftime("%Y-%m-%d")
        yta.reports().query(
            ids="channel==MINE",
            startDate=start_d,
            endDate=end_d,
            metrics="views",
        ).execute()
    except Exception as exc:
        analytics_status = f"Warning ({str(exc)[:120]})"

    info = f"{title} ({custom_url}) | Subs: {subs} | Videos: {vids} | Analytics API: {analytics_status}"
    return True, info


def main():
    now_ny = datetime.now(NY_TZ).strftime("%Y-%m-%d %H:%M EST")
    print(f"[Test] Running live read-only connection check at {now_ny}...")

    yt_ok = False
    yt_detail = ""
    try:
        yt_ok, yt_detail = test_youtube()
        print(f"[YouTube] {'OK' if yt_ok else 'FAIL'}: {yt_detail}")
    except Exception as exc:
        yt_detail = str(exc)
        print(f"[YouTube] ERROR: {yt_detail}")

    ig_ready = bool(os.getenv("IG_USER_ID", "").strip() and os.getenv("IG_ACCESS_TOKEN", "").strip())
    ig_status = "✅ Terisi" if ig_ready else "⏳ Belum diisi (akan dilewati otomatis sampai siap)"

    safe_yt = yt_detail.replace("<", "&lt;").replace(">", "&gt;")
    tg_msg = (
        f"<b>🧪 UJI KONEKSI AUTO-PUBLISHER — @ummuclam</b>\n"
        f"<i>{now_ny}</i>\n\n"
        f"• <b>YouTube API:</b> {'✅ TERHUBUNG' if yt_ok else '❌ GAGAL'}\n"
        f"  <code>{safe_yt}</code>\n"
        f"• <b>Telegram Bot:</b> ✅ TERHUBUNG (pesan ini bukti koneksi aktif!)\n"
        f"• <b>Instagram API:</b> {ig_status}\n\n"
        f"Sistem siap jalan untuk <b>YouTube Shorts + Laporan Telegram</b>!"
    )

    tg_ok = False
    try:
        res = send_telegram_message(tg_msg, dry_run=False)
        tg_ok = bool(res.get("sent"))
        print(f"[Telegram] Result: {res}")
    except Exception as exc:
        print(f"[Telegram] ERROR: {exc}")

    if not (yt_ok and tg_ok):
        sys.exit(1)
    print("ALL_YT_TG_CHECKS_PASSED")


if __name__ == "__main__":
    main()
