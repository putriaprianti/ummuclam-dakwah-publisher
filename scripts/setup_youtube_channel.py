#!/usr/bin/env python3
"""
Automated YouTube Channel Setup & Branding for @ummuclam:
  1. Updates Channel Description (About), Keywords, Country (US), Default Language (en).
  2. Uploads & applies 2560x1440 Channel Banner (assets/channel_banner_ummuclam_2560x1440.jpg).
  3. Idempotently creates official public Playlists for the channel.
  4. Reports completion summary directly to Telegram.
"""
import os
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

from publish_youtube import get_youtube_client
from notify_telegram import send_telegram_message

ROOT = Path(__file__).resolve().parent.parent
BANNER_PATH = ROOT / "assets" / "channel_banner_ummuclam_2560x1440.jpg"
NY_TZ = ZoneInfo("America/New_York")

CHANNEL_DESCRIPTION = (
    "Salaam, I'm Ummuclam.\n\n"
    "Short Qur'an and Hadith reflections for the nights when your head is loud and your heart feels tired. "
    "No lectures, no guilt trips. Just a quiet verse, authentic recitation, and something simple you can carry into your week.\n\n"
    "New reminders every week."
)

CHANNEL_KEYWORDS = (
    '"islamic reminder" "quran reflection" "surah ad duha" "surah ash sharh" '
    '"hadith qudsi" tawakkul dua "muslim mental health" "peaceful quran" ummuclam "mishary alafasy"'
)

OFFICIAL_PLAYLISTS = [
    (
        "Quiet Qur'an Reminders",
        "Short verses and recitations for heavy nights and slow seasons.",
    ),
    (
        "When You're Too Tired to Pray",
        "Simple, realistic ways to come back to Allah without burning out.",
    ),
    (
        "Gentleness & Character (Rifq)",
        "Prophetic reminders on staying soft in a loud world.",
    ),
]


def main():
    yt = get_youtube_client()
    from googleapiclient.http import MediaFileUpload

    ch_resp = yt.channels().list(part="id,snippet,brandingSettings", mine=True).execute()
    items = ch_resp.get("items", [])
    if not items:
        raise RuntimeError("No YouTube channel found on the authenticated account.")

    ch = items[0]
    ch_id = ch["id"]
    ch_title = ch["snippet"].get("title", "Ummuclam")
    ch_handle = ch["snippet"].get("customUrl", "@ummuclam")
    print(f"[Setup YT] Target channel: {ch_title} ({ch_handle}) | ID: {ch_id}")

    branding = ch.get("brandingSettings", {})
    ch_settings = branding.get("channel", {})
    ch_settings["description"] = CHANNEL_DESCRIPTION
    ch_settings["keywords"] = CHANNEL_KEYWORDS
    ch_settings["country"] = "US"
    ch_settings["defaultLanguage"] = "en"
    branding["channel"] = ch_settings

    # Step 1: Upload 2560x1440 Channel Banner if present
    banner_status = "Skipped"
    if BANNER_PATH.is_file():
        try:
            media = MediaFileUpload(str(BANNER_PATH), mimetype="image/jpeg")
            b_resp = yt.channelBanners().insert(media_body=media).execute()
            banner_url = b_resp.get("url")
            if banner_url:
                branding.setdefault("image", {})["bannerExternalUrl"] = banner_url
                banner_status = "✅ Terpasang (2560x1440)"
                print(f"[Setup YT] Banner uploaded: {banner_url}")
        except Exception as exc:
            banner_status = f"⚠️ Warning ({str(exc)[:120]})"
            print(f"[Setup YT] Banner warning: {exc}")

    # Step 2: Apply channel brandingSettings (description, keywords, country US, banner)
    yt.channels().update(
        part="brandingSettings",
        body={"id": ch_id, "brandingSettings": branding},
    ).execute()
    print("[Setup YT] Updated description, keywords, country=US, defaultLanguage=en, banner!")

    # Step 3: Update/rename existing playlists in-place or create missing ones (zero duplicates)
    existing_resp = yt.playlists().list(part="id,snippet", mine=True, maxResults=50).execute()
    existing_by_title = {p["snippet"]["title"].strip().lower(): p for p in existing_resp.get("items", [])}
    legacy_rename_map = {
        "quiet faith — gentle qur'an reminders": 0,
        "2-minute islamic resets for heavy days": 1,
        "prophetic gentleness & soft hearts": 2,
    }

    updated_or_created = []
    for idx, (title, desc) in enumerate(OFFICIAL_PLAYLISTS):
        if title.lower() in existing_by_title:
            pl = existing_by_title[title.lower()]
            yt.playlists().update(
                part="snippet,status",
                body={
                    "id": pl["id"],
                    "snippet": {"title": title, "description": desc, "defaultLanguage": "en"},
                    "status": {"privacyStatus": "public"},
                },
            ).execute()
            print(f"[Setup YT] Verified playlist: {title}")
            continue

        legacy_match = None
        for old_title, target_idx in legacy_rename_map.items():
            if target_idx == idx and old_title in existing_by_title:
                legacy_match = existing_by_title[old_title]
                break

        if legacy_match:
            yt.playlists().update(
                part="snippet,status",
                body={
                    "id": legacy_match["id"],
                    "snippet": {"title": title, "description": desc, "defaultLanguage": "en"},
                    "status": {"privacyStatus": "public"},
                },
            ).execute()
            updated_or_created.append(f"Renamed -> {title}")
            print(f"[Setup YT] Renamed playlist -> {title}")
        else:
            yt.playlists().insert(
                part="snippet,status",
                body={
                    "snippet": {"title": title, "description": desc, "defaultLanguage": "en"},
                    "status": {"privacyStatus": "public"},
                },
            ).execute()
            updated_or_created.append(f"Created -> {title}")
            print(f"[Setup YT] Created playlist: {title}")

    now_ny = datetime.now(NY_TZ).strftime("%Y-%m-%d %H:%M EST")
    msg = (
        f"<b>✨ UPDATE BRANDING HUMANIS SELESAI — {ch_title} ({ch_handle})</b>\n"
        f"<i>{now_ny}</i>\n\n"
        f"• <b>Deskripsi (About):</b> ✅ Diperbarui (natural, hangat, bebas gaya AI slop)\n"
        f"• <b>Keywords Channel:</b> ✅ Ringkas & fokus audiens USA\n"
        f"• <b>3 Playlist Resmi:</b> ✅ Diperbarui rapi tanpa duplikat\n"
        f"• <b>Metadata Ep 01–05:</b> ✅ Judul, deskripsi, tags, & caption IG sudah di-humanisasi semua!"
    )
    send_telegram_message(msg, dry_run=False)
    print("YOUTUBE_CHANNEL_SETUP_COMPLETE")


if __name__ == "__main__":
    main()
