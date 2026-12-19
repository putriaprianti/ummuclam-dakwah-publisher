#!/usr/bin/env python3
"""
Upload YouTube Shorts video + title + description + tags + thumbnail
for @ummuclam using YouTube Data API v3 (OAuth2 Refresh Token from GitHub Secrets).
"""
import os
import re
import tempfile
from pathlib import Path
from typing import Optional

YOUTUBE_TOKEN_URI = "https://oauth2.googleapis.com/token"
YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


def _clean_yt_title(title: str) -> str:
    """Strip inline #hashtags from YouTube Shorts titles (keep hashtags in description)."""
    cleaned = re.sub(r"\s*#\w+", "", title or "").strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned[:100]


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
    title = _clean_yt_title(yt["title"])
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


def replace_scheduled_youtube_video(slug: str) -> None:
    """Delete an existing/blocked YouTube video for `slug` and re-upload cleanly from Drive with its schedule."""
    import json
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from notify_telegram import send_telegram_message

    root = Path(__file__).resolve().parent.parent
    sched_path = root / "episodes_schedule.json"
    schedule = json.loads(sched_path.read_text(encoding="utf-8"))
    ny_tz = ZoneInfo("America/New_York")
    now_ny = datetime.now(ny_tz)

    target = next((e for e in schedule.get("episodes", []) if e.get("slug") == slug), None)
    if not target:
        raise SystemExit(f"Episode slug not found: {slug}")

    slot = target.get("slots", {}).get("youtube_shorts")
    if not slot:
        raise SystemExit(f"No youtube_shorts slot for {slug}")

    youtube = get_youtube_client()
    old_vid = (slot.get("publish_result") or {}).get("video_id")
    if old_vid:
        try:
            youtube.videos().delete(id=old_vid).execute()
            print(f"[YT Replace] Deleted old/blocked YouTube video {old_vid} ({slug}).")
        except Exception as exc:
            print(f"[YT Replace] Warning deleting {old_vid}: {exc}")

    meta = json.loads((root / target["metadata_path"]).read_text(encoding="utf-8"))
    df = meta.get("drive_files") or {}
    vid_id = df.get("video_9x16_id")
    thumb_id = df.get("thumbnail_9x16_id")
    video_url = f"https://drive.usercontent.google.com/download?id={vid_id}&export=download&confirm=t"
    thumb_url = f"https://drive.usercontent.google.com/download?id={thumb_id}&export=download&confirm=t" if thumb_id else None

    pub_iso = slot.get("publish_at_ny")
    pub_dt = datetime.fromisoformat(pub_iso) if pub_iso else None
    is_future = bool(pub_dt and pub_dt.astimezone(ny_tz) > now_ny)

    res = publish_youtube_short(
        meta=meta,
        video_url=video_url,
        thumbnail_url=thumb_url,
        publish_at_iso=pub_iso if is_future else None,
        dry_run=False,
    )
    slot["status"] = "scheduled" if is_future else "published"
    slot["uploaded_at_ny"] = now_ny.isoformat()
    if not is_future:
        slot["published_at_ny"] = now_ny.isoformat()
    slot["publish_result"] = res
    slot.pop("last_error", None)
    sched_path.write_text(json.dumps(schedule, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[YT Replace] Uploaded clean replacement for {slug}: {json.dumps(res)}")

    send_telegram_message(
        f"<b>♻️ RE-UPLOAD YOUTUBE BERSIH (BEBAS HAK CIPTA) — @ummuclam</b>\n"
        f"• <b>Episode:</b> <code>{slug}</code>\n"
        f"• <b>Video lama dihapus:</b> <code>{old_vid or '-'}</code>\n"
        f"• <b>Video baru:</b> {res.get('url')}\n"
        f"• <b>Status:</b> <code>{slot['status']}</code> ({slot.get('wib_label', '')})"
    )


def audit_youtube_videos() -> None:
    """Inspect uploadStatus, privacyStatus, licensedContent & rejectionReason across all uploaded YT videos."""
    import json

    root = Path(__file__).resolve().parent.parent
    schedule = json.loads((root / "episodes_schedule.json").read_text(encoding="utf-8"))
    vids = []
    slug_by_vid = {}
    for ep in schedule.get("episodes", []):
        vid = (ep.get("slots", {}).get("youtube_shorts", {}).get("publish_result") or {}).get("video_id")
        if vid:
            vids.append(vid)
            slug_by_vid[vid] = ep["slug"]
    if not vids:
        print("[YT Audit] No uploaded videos found.")
        return

    youtube = get_youtube_client()
    resp = youtube.videos().list(part="snippet,status,contentDetails", id=",".join(vids)).execute()
    print("=== YOUTUBE VIDEO STATUS & CONTENT-ID AUDIT ===")
    for item in resp.get("items", []):
        vid = item["id"]
        st = item.get("status", {})
        cd = item.get("contentDetails", {})
        print(
            f"  {slug_by_vid.get(vid, vid):30s} | id={vid} | dur={cd.get('duration')} | "
            f"upload={st.get('uploadStatus')} | privacy={st.get('privacyStatus')} | "
            f"publishAt={st.get('publishAt')} | licensed={cd.get('licensedContent')} | "
            f"reject={st.get('rejectionReason')} | fail={st.get('failureReason')}"
        )


def sync_scheduled_titles() -> int:
    """Sync cleaned title/description/tags AND updated publishAt schedule to already-scheduled YT Studio videos."""
    import json
    from datetime import datetime, timezone

    root = Path(__file__).resolve().parent.parent
    sched_path = root / "episodes_schedule.json"
    schedule = json.loads(sched_path.read_text(encoding="utf-8"))
    youtube = get_youtube_client()
    count = 0

    for ep in schedule.get("episodes", []):
        slot = ep.get("slots", {}).get("youtube_shorts", {})
        if slot.get("status") != "scheduled":
            continue
        pr = slot.get("publish_result") or {}
        vid = pr.get("video_id")
        if not vid:
            continue
        meta = json.loads((root / ep["metadata_path"]).read_text(encoding="utf-8"))
        yt = meta["youtube_shorts"]
        new_title = _clean_yt_title(yt["title"])

        pub_iso = slot.get("publish_at_ny")
        publish_at_utc = None
        if pub_iso:
            dt = datetime.fromisoformat(pub_iso)
            publish_at_utc = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        body = {
            "id": vid,
            "snippet": {
                "title": new_title,
                "description": yt["description"],
                "tags": yt.get("tags", []),
                "categoryId": str(yt.get("category_id", "22")),
                "defaultLanguage": "en",
                "defaultAudioLanguage": "en",
            },
        }
        parts = "snippet"
        if publish_at_utc:
            body["status"] = {
                "privacyStatus": "private",
                "publishAt": publish_at_utc,
                "selfDeclaredMadeForKids": False,
            }
            parts = "snippet,status"

        youtube.videos().update(part=parts, body=body).execute()
        pr["title"] = new_title
        if publish_at_utc:
            pr["publishAt"] = publish_at_utc
        count += 1
        print(f"[YT Sync] Updated {ep['slug']} ({vid}) -> {new_title} | publishAt={publish_at_utc}")

    if count:
        sched_path.write_text(json.dumps(schedule, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return count


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill-thumbnails", action="store_true")
    parser.add_argument("--replace-yt-slug", default="")
    parser.add_argument("--audit-yt-status", action="store_true")
    parser.add_argument("--sync-scheduled-titles", action="store_true")
    args = parser.parse_args()
    if args.backfill_thumbnails:
        n = backfill_missing_thumbnails()
        print(f"Backfilled {n} YouTube thumbnail(s).")
    if args.replace_yt_slug:
        replace_scheduled_youtube_video(args.replace_yt_slug)
    if args.sync_scheduled_titles:
        n = sync_scheduled_titles()
        print(f"Synced {n} scheduled YouTube title(s).")
    if args.audit_yt_status:
        audit_youtube_videos()
