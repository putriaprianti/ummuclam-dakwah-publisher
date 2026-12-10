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
    "Welcome to Ummuclam — a calm corner of the internet for quiet faith, gentle Qur'an reflections, "
    "and warm late-night reminders.\n\n"
    "No shouting. No guilt trips. Just authentic verses, Prophetic gentleness (Rifq), and visual stories "
    "crafted in 3D miniatures, frosted glass, and papercut art to help your heart breathe again.\n\n"
    "New Shorts every week — subscribe and take one small step closer today."
)

CHANNEL_KEYWORDS = (
    '"islamic reminders" "quran reflection" "muslim motivation" "surah ad duha" '
    '"hadith qudsi" "quiet faith" "peaceful islam" ummuclam "muslim mental health" '
    'dua tawakkul "surah ash sharh" "mishary alafasy"'
)

OFFICIAL_PLAYLISTS = [
    (
        "Quiet Faith — Gentle Qur'an Reminders",
        "Calming Qur'an reflections and authentic recitations for heavy nights and quiet seasons (@ummuclam).",
    ),
    (
        "2-Minute Islamic Resets for Heavy Days",
        "Simple, practical 3-step spiritual resets when you feel exhausted, overwhelmed, or too tired to pray.",
    ),
    (
        "Prophetic Gentleness & Soft Hearts",
        "Reflections on Rifq (gentleness), Allah's mercy, and soft everyday character inspired by the Sunnah.",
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

    # Step 3: Idempotently create 3 official playlists
    existing_resp = yt.playlists().list(part="snippet", mine=True, maxResults=50).execute()
    existing_titles = {p["snippet"]["title"].strip().lower() for p in existing_resp.get("items", [])}

    created_playlists = []
    for title, desc in OFFICIAL_PLAYLISTS:
        if title.lower() in existing_titles:
            print(f"[Setup YT] Playlist already exists: {title}")
            continue
        yt.playlists().insert(
            part="snippet,status",
            body={
                "snippet": {
                    "title": title,
                    "description": desc,
                    "defaultLanguage": "en",
                },
                "status": {"privacyStatus": "public"},
            },
        ).execute()
        created_playlists.append(title)
        print(f"[Setup YT] Created playlist: {title}")

    now_ny = datetime.now(NY_TZ).strftime("%Y-%m-%d %H:%M EST")
    msg = (
        f"<b>🎨 SETUP CHANNEL YOUTUBE SELESAI — {ch_title} ({ch_handle})</b>\n"
        f"<i>{now_ny}</i>\n\n"
        f"• <b>Deskripsi (About):</b> ✅ Terisi (SEO English USA)\n"
        f"• <b>Keywords Channel:</b> ✅ Terisi (13 kata kunci dakwah USA)\n"
        f"• <b>Negara & Bahasa:</b> ✅ United States (<code>US</code>) · English\n"
        f"• <b>Channel Banner:</b> {banner_status}\n"
        f"• <b>Playlist Resmi:</b> ✅ {len(OFFICIAL_PLAYLISTS)} playlist aktif ({len(created_playlists)} baru dibuat)\n\n"
        f"Tinggal pasang foto profil 800×800 dari Drive (API YouTube tidak menyediakan ubah avatar) & siap tayang!"
    )
    send_telegram_message(msg, dry_run=False)
    print("YOUTUBE_CHANNEL_SETUP_COMPLETE")


if __name__ == "__main__":
    main()
