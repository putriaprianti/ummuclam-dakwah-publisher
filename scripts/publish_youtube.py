#!/usr/bin/env python3
"""
Upload YouTube Shorts video + title + description + tags + thumbnail
for @ummuclam using YouTube Data API v3 (OAuth2 Refresh Token from GitHub Secrets).
"""
import os
import tempfile
from pathlib import Path
from typing import Optional

YOUTUBE_TOKEN_URI = "https://oauth2.googleapis.com/token"
YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


def _download_file(url: str, dest: Path) -> Path:
    import requests
    headers = {}
    gh_token = os.getenv("GITHUB_TOKEN")
    if gh_token and "github.com" in url:
        headers["Authorization"] = f"Bearer {gh_token}"
    with requests.get(url, headers=headers, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 512):
                if chunk:
                    f.write(chunk)
    return dest


def get_youtube_client():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    client_id = os.environ["YT_CLIENT_ID"]
    client_secret = os.environ["YT_CLIENT_SECRET"]
    refresh_token = os.environ["YT_REFRESH_TOKEN"]

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=YOUTUBE_TOKEN_URI,
        client_id=client_id,
        client_secret=client_secret,
    )
    creds.refresh(Request())
    return build("youtube", "v3", credentials=creds)


def publish_youtube_short(
    meta: dict,
    video_url: str,
    thumbnail_url: Optional[str] = None,
    publish_at_iso: Optional[str] = None,
    dry_run: bool = False,
) -> dict:
    yt = meta["youtube_shorts"]
    title = yt["title"][:100]
    description = yt["description"]
    tags = yt.get("tags", [])
    category_id = str(yt.get("category_id", "22"))  # 22 = People & Blogs

    publish_at_utc = None
    if publish_at_iso:
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(publish_at_iso)
        publish_at_utc = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    status_block = {
        "selfDeclaredMadeForKids": False,
        "privacyStatus": "private" if publish_at_utc else "public",
    }
    if publish_at_utc:
        status_block["publishAt"] = publish_at_utc

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": category_id,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": status_block,
    }

    if dry_run:
        return {
            "dry_run": True,
            "platform": "youtube_shorts",
            "title": title,
            "tags_count": len(tags),
            "privacyStatus": status_block["privacyStatus"],
            "publishAt": publish_at_utc,
            "video_url": video_url,
            "thumbnail_url": thumbnail_url,
        }

    from googleapiclient.http import MediaFileUpload

    youtube = get_youtube_client()
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        video_path = _download_file(video_url, tmp / "video.mp4")

        media = MediaFileUpload(
            str(video_path),
            mimetype="video/mp4",
            resumable=True,
            chunksize=8 * 1024 * 1024,
        )
        req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
        resp = None
        while resp is None:
            _, resp = req.next_chunk()

        video_id = resp["id"]
        result = {
            "platform": "youtube_shorts",
            "video_id": video_id,
            "url": f"https://youtube.com/shorts/{video_id}",
            "title": title,
            "publishAt": publish_at_utc,
        }

        # Upload custom thumbnail if available (2MB-safe with auto-JPEG fallback)
        if thumbnail_url:
            try:
                _upload_thumbnail_safe(youtube, video_id, thumbnail_url, tmp)
                result["thumbnail_uploaded"] = True
            except Exception as exc:
                result["thumbnail_warning"] = str(exc)

        # Post pinned comment immediately if public; defer for private scheduled videos until live
        pinned_text = yt.get("pinned_comment")
        if pinned_text:
            if publish_at_utc:
                result["first_comment_posted"] = False
                result["pending_first_comment"] = True
            else:
                try:
                    post_youtube_first_comment(youtube, video_id, pinned_text)
                    result["first_comment_posted"] = True
                except Exception as exc:
                    result["comment_warning"] = str(exc)

        return result


def post_youtube_first_comment(youtube, video_id: str, text: str) -> None:
    youtube.commentThreads().insert(
        part="snippet",
        body={
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {"snippet": {"textOriginal": text}},
            }
        },
    ).execute()


def _upload_thumbnail_safe(youtube, video_id: str, thumbnail_url: str, tmp_dir: Path) -> None:
    from googleapiclient.http import MediaFileUpload

    thumb_path = _download_file(thumbnail_url, tmp_dir / f"thumb_{video_id}.png")
    mime = "image/png"
    head = thumb_path.read_bytes()[:4]
    if head[:2] == b"\xff\xd8":
        mime = "image/jpeg"

    # YouTube thumbnails.set strictly enforces <= 2 MB (2,097,152 bytes)
    if thumb_path.stat().st_size > 1_900_000:
        try:
            from PIL import Image
            jpg_path = tmp_dir / f"thumb_{video_id}.jpg"
            Image.open(thumb_path).convert("RGB").save(jpg_path, format="JPEG", quality=92, optimize=True)
            thumb_path = jpg_path
            mime = "image/jpeg"
        except Exception:
            pass

    thumb_media = MediaFileUpload(str(thumb_path), mimetype=mime)
    youtube.thumbnails().set(videoId=video_id, media_body=thumb_media).execute()


def backfill_missing_thumbnails() -> int:
    import json
    from notify_telegram import send_telegram_message

    root = Path(__file__).resolve().parent.parent
    sched_path = root / "episodes_schedule.json"
    schedule = json.loads(sched_path.read_text(encoding="utf-8"))
    youtube = get_youtube_client()
    updated = []
    errors = []

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        for item in schedule.get("episodes", []):
            slot = item.get("slots", {}).get("youtube_shorts", {})
            if slot.get("status") != "published":
                continue
            pr = slot.get("publish_result") or {}
            vid = pr.get("video_id")
            if not vid or pr.get("thumbnail_uploaded"):
                continue

            meta = json.loads((root / item["metadata_path"]).read_text(encoding="utf-8"))
            thumb_id = (meta.get("drive_files") or {}).get("thumbnail_9x16_id")
            if not thumb_id:
                continue
            thumb_url = f"https://drive.usercontent.google.com/download?id={thumb_id}&export=download&confirm=t"
            try:
                _upload_thumbnail_safe(youtube, vid, thumb_url, tmp)
                pr["thumbnail_uploaded"] = True
                pr.pop("thumbnail_warning", None)
                updated.append(f"• {item['slug']} (<code>{vid}</code>) — https://youtube.com/shorts/{vid}")
                print(f"[YT Thumb Backfill] OK: {item['slug']} ({vid})")
            except Exception as exc:
                errors.append(f"• {item['slug']} ({vid}): {exc}")
                print(f"[YT Thumb Backfill] FAIL: {item['slug']} ({vid}): {exc}")

    if updated:
        sched_path.write_text(json.dumps(schedule, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        msg = (
            "<b>🖼️ CUSTOM THUMBNAIL YOUTUBE BERHASIL DIPASANG (@ummuclam)</b>\n\n"
            + "\n".join(updated)
            + "\n\n<i>Mulai Ep 03 dan seterusnya, custom thumbnail otomatis terpasang saat publish!</i>"
        )
        send_telegram_message(msg)
    if errors:
        raise SystemExit("Thumbnail backfill errors:\n" + "\n".join(errors))
    return len(updated)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill-thumbnails", action="store_true")
    args = parser.parse_args()
    if args.backfill_thumbnails:
        n = backfill_missing_thumbnails()
        print(f"Backfilled {n} YouTube thumbnail(s).")
