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


def test_instagram() -> tuple[bool, str]:
    uid = os.getenv("IG_USER_ID", "").strip().strip('"').strip("'")
    tok = os.getenv("IG_ACCESS_TOKEN", "").strip().strip('"').strip("'")
    if not uid or not tok:
        return False, "IG_USER_ID or IG_ACCESS_TOKEN not configured"

    import requests

    # Check granted permissions & linked IG Business accounts (safe read-only metadata, never logs token)
    granted = []
    try:
        pr = requests.get(
            "https://graph.facebook.com/v21.0/me/permissions",
            params={"access_token": tok},
            timeout=15,
        )
        if pr.status_code == 200:
            granted = sorted(p["permission"] for p in pr.json().get("data", []) if p.get("status") == "granted")
            print(f"[Instagram Permissions] {granted}")
    except Exception as exc:
        print(f"[Instagram Permissions] check error: {exc}")

    discovered_ig = []
    try:
        ar = requests.get(
            "https://graph.facebook.com/v21.0/me/accounts",
            params={"fields": "id,name,instagram_business_account{id,username}", "access_token": tok},
            timeout=15,
        )
        if ar.status_code == 200:
            pages = ar.json().get("data", [])
            print(f"[Instagram Pages Count] {len(pages)}")
            for pg in pages:
                ig_node = pg.get("instagram_business_account") or {}
                print(
                    f"[Instagram Page] name={pg.get('name')!r} page_id={pg.get('id')} "
                    f"ig_id={ig_node.get('id')} ig_username={ig_node.get('username')}"
                )
                if ig_node.get("id"):
                    discovered_ig.append((ig_node.get("id"), ig_node.get("username"), pg.get("name")))
        else:
            print(f"[Instagram Pages] HTTP {ar.status_code}: {ar.text[:200]}")
    except Exception as exc:
        print(f"[Instagram Pages] check error: {exc}")

    # Verify IG Business/Creator account node & basic fields (read-only)
    r = requests.get(
        f"https://graph.facebook.com/v21.0/{uid}",
        params={
            "fields": "id,username,name,followers_count,media_count",
            "access_token": tok,
        },
        timeout=25,
    )
    if r.status_code != 200:
        try:
            err = r.json().get("error", {}).get("message", r.text[:200])
        except Exception:
            err = r.text[:200]
        hint = ""
        if discovered_ig:
            hint = " | Found linked IG: " + ", ".join(f"@{u} (id={i})" for i, u, _ in discovered_ig)
        return False, f"HTTP {r.status_code}: {err}{hint}"

    data = r.json()
    uname = data.get("username", "unknown")
    name = data.get("name", "")
    foll = data.get("followers_count", 0)
    media = data.get("media_count", 0)

    needed = {"instagram_content_publish", "instagram_manage_insights", "instagram_manage_comments"}
    missing = sorted(needed - set(granted)) if granted else []
    perms_note = " | Scopes: OK" if (granted and not missing) else (f" | Missing scopes: {', '.join(missing)}" if missing else "")

    return True, f"@{uname} ({name}) | Followers: {foll} | Posts: {media}{perms_note}"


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

    ig_configured = bool(os.getenv("IG_USER_ID", "").strip() and os.getenv("IG_ACCESS_TOKEN", "").strip())
    ig_ok = False
    ig_detail = "Belum diisi"
    if ig_configured:
        try:
            ig_ok, ig_detail = test_instagram()
            print(f"[Instagram] {'OK' if ig_ok else 'FAIL'}: {ig_detail}")
        except Exception as exc:
            ig_detail = str(exc)
            print(f"[Instagram] ERROR: {ig_detail}")
    else:
        print("[Instagram] Skipped: secrets not configured yet.")

    safe_yt = yt_detail.replace("<", "&lt;").replace(">", "&gt;")
    safe_ig = ig_detail.replace("<", "&lt;").replace(">", "&gt;")
    ig_line = (
        f"• <b>Instagram API:</b> {'✅ TERHUBUNG' if ig_ok else '❌ GAGAL'}\n  <code>{safe_ig}</code>\n"
        if ig_configured
        else "• <b>Instagram API:</b> ⏳ Belum diisi\n"
    )
    tg_msg = (
        f"<b>🧪 UJI KONEKSI AUTO-PUBLISHER — @ummuclam</b>\n"
        f"<i>{now_ny}</i>\n\n"
        f"• <b>YouTube API:</b> {'✅ TERHUBUNG' if yt_ok else '❌ GAGAL'}\n"
        f"  <code>{safe_yt}</code>\n"
        f"{ig_line}"
        f"• <b>Telegram Bot:</b> ✅ TERHUBUNG\n"
    )

    tg_ok = False
    try:
        res = send_telegram_message(tg_msg, dry_run=False)
        tg_ok = bool(res.get("sent"))
        print(f"[Telegram] Result: {res}")
    except Exception as exc:
        print(f"[Telegram] ERROR: {exc}")

    if not (yt_ok and tg_ok and (not ig_configured or ig_ok)):
        sys.exit(1)
    print("ALL_YT_IG_TG_CHECKS_PASSED")


if __name__ == "__main__":
    main()
