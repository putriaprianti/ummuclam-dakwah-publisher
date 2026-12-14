#!/usr/bin/env python3
"""
USA Prime Time Auto-Publish Dispatcher for @ummuclam
with 3x Auto-Retry (exponential backoff) & Telegram Success/Failure Reporting.
"""
import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from publish_youtube import publish_youtube_short
from publish_instagram import publish_instagram_reel, publish_instagram_feed_post
from notify_telegram import notify_publish_success, notify_publish_failure

ROOT = Path(__file__).resolve().parent.parent
SCHEDULE_PATH = ROOT / "episodes_schedule.json"
NY_TZ = ZoneInfo("America/New_York")
RETRY_DELAYS_SEC = [30, 90, 180]  # 3 attempts total before alerting Telegram


def release_asset_url(repo: str, tag: str, filename: str) -> str:
    return f"https://github.com/{repo}/releases/download/{tag}/{filename}"


def drive_direct_url(file_id: str) -> str:
    return f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"


def resolve_asset_url(repo: str, tag: str, filename: str | None, drive_id: str | None, dry_run: bool) -> str | None:
    if not filename and not drive_id:
        return None
    gh_url = release_asset_url(repo, tag, filename) if filename else None
    if dry_run or not drive_id:
        return gh_url or (drive_direct_url(drive_id) if drive_id else None)
    if gh_url:
        try:
            import requests
            r = requests.head(gh_url, allow_redirects=True, timeout=15)
            if r.status_code == 200:
                return gh_url
        except Exception:
            pass
    return drive_direct_url(drive_id)


def is_due(iso_str: str, now_ny: datetime) -> bool:
    if not iso_str:
        return False
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=NY_TZ)
    return now_ny >= dt.astimezone(NY_TZ)


def run_with_retry(fn, max_attempts: int = 3, dry_run: bool = False):
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            return fn(), attempt
        except Exception as exc:
            last_exc = exc
            print(f"    [Retry {attempt}/{max_attempts}] Upload gagal: {exc}")
            if attempt < max_attempts and not dry_run:
                wait_s = RETRY_DELAYS_SEC[min(attempt - 1, len(RETRY_DELAYS_SEC) - 1)]
                print(f"    Menunggu {wait_s} detik sebelum mencoba ulang...")
                time.sleep(wait_s)
    raise last_exc


def main():
    parser = argparse.ArgumentParser(description="Ummuclam USA Prime Time Auto-Publisher with Retry & Telegram")
    parser.add_argument("--episode", default="", help="Optional episode slug (e.g. ep04_two_minute_reset)")
    parser.add_argument("--platform", default="all", choices=["all", "youtube_shorts", "instagram_reels", "instagram_post"])
    parser.add_argument("--dry-run", action="store_true", help="Validate payload & schedule without calling live APIs")
    args = parser.parse_args()

    repo = os.getenv("GITHUB_REPOSITORY", "OWNER/ummuclam-dakwah-publisher")
    schedule = json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))
    now_ny = datetime.now(NY_TZ)
    now_str = now_ny.strftime("%Y-%m-%d %H:%M EST")
    print(f"[Dispatcher] Current USA Eastern Time (America/New_York): {now_str}")
    print(f"[Dispatcher] Repo={repo} | Episode={args.episode or 'AUTO_DUE'} | Platform={args.platform} | DryRun={args.dry_run}")

    IG_MIN_GAP_HOURS = 5.0

    def _latest_ig_publish_time(sched: dict) -> datetime | None:
        latest = None
        for ep_item in sched.get("episodes", []):
            for p_name in ("instagram_reels", "instagram_post"):
                st = ep_item.get("slots", {}).get(p_name, {})
                if st.get("status") == "published" and st.get("published_at_ny"):
                    try:
                        dt = datetime.fromisoformat(st["published_at_ny"])
                        if latest is None or dt > latest:
                            latest = dt
                    except Exception:
                        pass
        return latest

    last_ig_pub = _latest_ig_publish_time(schedule)
    ig_published_this_run = False

    results = []
    failures = []
    changed = False

    # Build prioritized due queue: Reels & Shorts first, IG Feed Posts second so Feed Posts never starve/throttle Reels!
    plat_priority = {"youtube_shorts": 0, "instagram_reels": 1, "instagram_post": 2}
    tasks = []
    for item in schedule["episodes"]:
        slug = item["slug"]
        if args.episode and slug != args.episode:
            continue
        platforms_to_check = (
            ["youtube_shorts", "instagram_reels", "instagram_post"]
            if args.platform == "all"
            else [args.platform]
        )
        for plat in platforms_to_check:
            slot = item["slots"].get(plat)
            if not slot or slot.get("status") == "published":
                continue
            if not args.episode and not is_due(slot.get("publish_at_ny", ""), now_ny):
                continue
            tasks.append((plat_priority.get(plat, 9), item["episode"], item, plat, slot))

    tasks.sort(key=lambda x: (x[0], x[1]))

    for _, _, item, plat, slot in tasks:
        slug = item["slug"]
        meta_path = ROOT / item["metadata_path"]
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        tag = item["release_tag"]
        assets = item["assets"]
        df = meta.get("drive_files", {})

        video_url = resolve_asset_url(repo, tag, assets.get("video_9x16"), df.get("video_9x16_id"), args.dry_run)
        thumb_url = resolve_asset_url(repo, tag, assets.get("thumbnail_9x16"), df.get("thumbnail_9x16_id"), args.dry_run)
        post_url = resolve_asset_url(repo, tag, assets.get("ig_post_4x5"), df.get("ig_post_4x5_id"), args.dry_run)

        if not args.dry_run:
            if plat == "youtube_shorts" and not all(os.getenv(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
                print(f" -> Skipping {slug} [{plat}]: YT secrets not configured yet.")
                continue
            if plat in ("instagram_reels", "instagram_post") and not all(os.getenv(k) for k in ("IG_USER_ID", "IG_ACCESS_TOKEN")):
                print(f" -> Skipping {slug} [{plat}]: IG secrets not configured yet.")
                continue

        # Anti-burst protection for Instagram: max 1 IG post per run AND >=5h cooldown between IG posts
        if plat in ("instagram_reels", "instagram_post") and not args.episode:
            if ig_published_this_run:
                print(f" -> Deferring {slug} [{plat}]: IG anti-burst guard (max 1 IG publish per run).")
                continue
            if last_ig_pub is not None:
                hours_since = (now_ny - last_ig_pub).total_seconds() / 3600.0
                if hours_since < IG_MIN_GAP_HOURS:
                    print(
                        f" -> Deferring {slug} [{plat}]: IG anti-burst cooldown "
                        f"({hours_since:.1f}h < {IG_MIN_GAP_HOURS:.0f}h since last IG publish)."
                    )
                    continue

        print(f" -> Publishing {slug} [{plat}] (scheduled: {slot.get('publish_at_ny')})")

        def _do_upload(p=plat, m=meta, vu=video_url, tu=thumb_url, pu=post_url):
            if p == "youtube_shorts":
                return publish_youtube_short(m, vu, tu, dry_run=args.dry_run)
            if p == "instagram_reels":
                return publish_instagram_reel(m, vu, dry_run=args.dry_run)
            if p == "instagram_post":
                if not pu:
                    return None
                return publish_instagram_feed_post(m, pu, dry_run=args.dry_run)
            return None

        try:
            res, attempts_used = run_with_retry(_do_upload, max_attempts=3, dry_run=args.dry_run)
            if res is None:
                continue
            print(f"    Success (attempt {attempts_used}): {json.dumps(res)}")
            results.append({"episode": slug, "platform": plat, "result": res})

            label = (
                meta["youtube_shorts"]["title"]
                if plat == "youtube_shorts"
                else meta[plat]["caption"].splitlines()[0]
            )
            notify_publish_success(
                slug=slug,
                platform=plat,
                title_or_caption=label,
                live_url=res.get("url"),
                ny_time=now_str,
                dry_run=args.dry_run,
            )

            if plat in ("instagram_reels", "instagram_post"):
                ig_published_this_run = True
                last_ig_pub = now_ny

            if not args.dry_run:
                slot["status"] = "published"
                slot["published_at_ny"] = now_ny.isoformat()
                slot["publish_result"] = res
                slot.pop("last_error", None)
                changed = True

        except Exception as exc:
            err_msg = str(exc)
            print(f"    FAILED after 3 retries: {err_msg}")
            failures.append({"episode": slug, "platform": plat, "error": err_msg})
            notify_publish_failure(
                slug=slug,
                platform=plat,
                attempts=3,
                error_detail=err_msg,
                repo=repo,
                ny_time=now_str,
                dry_run=args.dry_run,
            )
            if not args.dry_run:
                slot["status"] = "failed_retry_pending"
                slot["last_error"] = err_msg[:500]
                slot["failed_at_ny"] = now_ny.isoformat()
                changed = True

    if changed and not args.dry_run:
        SCHEDULE_PATH.write_text(json.dumps(schedule, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print("[Dispatcher] Updated episodes_schedule.json.")

    if failures and not args.dry_run:
        raise SystemExit(f"{len(failures)} upload(s) failed after 3 retries (reported to Telegram).")

    if not results:
        print("[Dispatcher] No due episodes to publish at this time.")


if __name__ == "__main__":
    main()
