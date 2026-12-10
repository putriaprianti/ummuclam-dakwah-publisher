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
        scopes=YOUTUBE_SCOPES,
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

    status_block = {
        "selfDeclaredMadeForKids": False,
        "privacyStatus": "private" if publish_at_iso else "public",
    }
    if publish_at_iso:
        status_block["publishAt"] = publish_at_iso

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
            "publishAt": publish_at_iso,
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
            "publishAt": publish_at_iso,
        }

        # Upload custom thumbnail if available
        if thumbnail_url:
            try:
                thumb_path = _download_file(thumbnail_url, tmp / "thumb.png")
                thumb_media = MediaFileUpload(str(thumb_path), mimetype="image/png")
                youtube.thumbnails().set(videoId=video_id, media_body=thumb_media).execute()
                result["thumbnail_uploaded"] = True
            except Exception as exc:
                result["thumbnail_warning"] = str(exc)

        # Optional: post pinned comment prompt as first comment
        pinned_text = yt.get("pinned_comment")
        if pinned_text:
            try:
                youtube.commentThreads().insert(
                    part="snippet",
                    body={
                        "snippet": {
                            "videoId": video_id,
                            "topLevelComment": {"snippet": {"textOriginal": pinned_text}},
                        }
                    },
                ).execute()
                result["first_comment_posted"] = True
            except Exception as exc:
                result["comment_warning"] = str(exc)

        return result
