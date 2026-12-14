#!/usr/bin/env python3
"""
Publish Instagram Reels (9:16 MP4) and Instagram Feed Post (4:5 PNG/JPG)
with full caption & hashtags for @ummuclam using Meta Instagram Graph API v21.0.
Requires:
  - IG_USER_ID (Instagram Business/Creator Account ID)
  - IG_ACCESS_TOKEN (Long-lived Meta Graph API token with instagram_content_publish)
  - Publicly accessible media URL (e.g. GitHub Release Asset direct download URL)
"""
import os
import time

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"


def _poll_container(container_id: str, access_token: str, max_wait_s: int = 240) -> str:
    import requests
    start = time.time()
    while time.time() - start < max_wait_s:
        r = requests.get(
            f"{GRAPH_API_BASE}/{container_id}",
            params={"fields": "status_code,status", "access_token": access_token},
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        code = data.get("status_code", "")
        if code == "FINISHED":
            return code
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"IG container {container_id} failed: {data}")
        time.sleep(6)
    raise TimeoutError(f"IG container {container_id} timed out after {max_wait_s}s")


def _post_ig_first_comment(media_id: str, text: str, access_token: str) -> dict:
    import requests
    r = requests.post(
        f"{GRAPH_API_BASE}/{media_id}/comments",
        data={"message": text, "access_token": access_token},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def _get_promo_first_comment(meta: dict, section: str) -> str:
    sec = meta.get(section, {})
    if sec.get("first_comment"):
        return sec["first_comment"]
    yt_pin = meta.get("youtube_shorts", {}).get("pinned_comment", "")
    if yt_pin:
        return yt_pin
    return (
        "Save this reminder for a heavy day 🤍 Follow @ummuclam for gentle daily resets "
        "& drop a comment below — we reply to every message!"
    )


def _fetch_permalink(media_id: str, access_token: str) -> str | None:
    import requests
    try:
        r = requests.get(
            f"{GRAPH_API_BASE}/{media_id}",
            params={"fields": "permalink", "access_token": access_token},
            timeout=20,
        )
        if r.status_code == 200:
            return r.json().get("permalink")
    except Exception:
        pass
    return None


def publish_instagram_reel(meta: dict, video_url: str, dry_run: bool = False) -> dict:
    caption = meta["instagram_reels"]["caption"]
    first_comment = _get_promo_first_comment(meta, "instagram_reels")
    if dry_run:
        return {
            "dry_run": True,
            "platform": "instagram_reels",
            "caption_preview": caption[:140],
            "first_comment_preview": first_comment[:140],
            "video_url": video_url,
        }

    import requests
    ig_user_id = os.environ["IG_USER_ID"]
    access_token = os.environ["IG_ACCESS_TOKEN"]

    # Step 1: Create REELS container
    create_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media",
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true",
            "access_token": access_token,
        },
        timeout=60,
    )
    create_resp.raise_for_status()
    creation_id = create_resp.json()["id"]

    # Step 2: Wait for Instagram video processing
    _poll_container(creation_id, access_token, max_wait_s=240)

    # Step 3: Publish container
    pub_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
        data={"creation_id": creation_id, "access_token": access_token},
        timeout=60,
    )
    pub_resp.raise_for_status()
    media_id = pub_resp.json()["id"]
    permalink = _fetch_permalink(media_id, access_token)

    result = {
        "platform": "instagram_reels",
        "media_id": media_id,
        "creation_id": creation_id,
        "url": permalink or "https://www.instagram.com/ummuclam/reels/",
    }
    if first_comment:
        try:
            time.sleep(25)
            cm = _post_ig_first_comment(media_id, first_comment, access_token)
            result["first_comment_id"] = cm.get("id")
        except Exception as exc:
            result["first_comment_warning"] = str(exc)
    return result


def publish_instagram_feed_post(meta: dict, image_url: str, dry_run: bool = False) -> dict:
    caption = meta["instagram_post"]["caption"]
    first_comment = _get_promo_first_comment(meta, "instagram_post")
    if dry_run:
        return {
            "dry_run": True,
            "platform": "instagram_post",
            "caption_preview": caption[:140],
            "first_comment_preview": first_comment[:140],
            "image_url": image_url,
        }

    import requests
    ig_user_id = os.environ["IG_USER_ID"]
    access_token = os.environ["IG_ACCESS_TOKEN"]

    create_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media",
        data={
            "image_url": image_url,
            "caption": caption,
            "access_token": access_token,
        },
        timeout=60,
    )
    create_resp.raise_for_status()
    creation_id = create_resp.json()["id"]

    _poll_container(creation_id, access_token, max_wait_s=90)

    pub_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
        data={"creation_id": creation_id, "access_token": access_token},
        timeout=60,
    )
    pub_resp.raise_for_status()
    media_id = pub_resp.json()["id"]
    permalink = _fetch_permalink(media_id, access_token)

    result = {
        "platform": "instagram_post",
        "media_id": media_id,
        "creation_id": creation_id,
        "url": permalink or "https://www.instagram.com/ummuclam/",
    }
    if first_comment:
        try:
            time.sleep(25)
            cm = _post_ig_first_comment(media_id, first_comment, access_token)
            result["first_comment_id"] = cm.get("id")
        except Exception as exc:
            result["first_comment_warning"] = str(exc)
    return result
