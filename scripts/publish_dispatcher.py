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
    parser.add_argument(
        "--preschedule-yt-limit",
        type=int,
        default=4,
        help="Hybrid mode: pre-upload & natively schedule up to N future YouTube Shorts via publishAt (safe daily cap=5 total/24h)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate payload & schedule without calling live APIs")
    args = parser.parse_args()

    repo = os.getenv("GITHUB_REPOSITORY", "OWNER/ummuclam-dakwah-publisher")
    schedule = json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))
    now_ny = datetime.now(NY_TZ)
    now_str = now_ny.strftime("%Y-%m-%d %H:%M EST")
    print(f"[Dispatcher] Current USA Eastern Time (America/New_York): {now_str}")
    print(
        f"[Dispatcher] Repo={repo} | Episode={args.episode or 'AUTO_DUE'} | "
        f"Platform={args.platform} | PreScheduleYT={args.preschedule_yt_limit} | DryRun={args.dry_run}"
    )

    IG_MIN_GAP_HOURS = 5.0
    YT_MAX_UPLOADS_24H = 5  # ~1,700 units/upload -> safe under 10,000 units/day YouTube API quota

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

    def _yt_uploads_last_24h(sched: dict) -> int:
        count = 0
        for ep_item in sched.get("episodes", []):
            st = ep_item.get("slots", {}).get("youtube_shorts", {})
            ts = st.get("uploaded_at_ny") or st.get("published_at_ny")
            if st.get("status") in ("published", "scheduled") and ts:
                try:
                    dt = datetime.fromisoformat(ts)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=NY_TZ)
                    if (now_ny - dt.astimezone(NY_TZ)).total_seconds() < 24 * 3600:
                        count += 1
                except Exception:
                    pass
        return count

    last_ig_pub = _latest_ig_publish_time(schedule)
    ig_published_this_run = False
    yt_uploads_24h = _yt_uploads_last_24h(schedule)

    results = []
    failures = []
    changed = False

    # Step 0: Finalize any YouTube Shorts that were natively pre-scheduled and have now gone live!
    if not args.dry_run and all(os.getenv(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
        from publish_youtube import get_youtube_client, post_youtube_first_comment
        yt_client = None
        for item in schedule["episodes"]:
            yslot = item.get("slots", {}).get("youtube_shorts")
            if not yslot or yslot.get("status") != "scheduled":
                continue
            if not is_due(yslot.get("publish_at_ny", ""), now_ny):
                continue
            res = yslot.get("publish_result", {})
            vid = res.get("video_id")
            meta = json.loads((ROOT / item["metadata_path"]).read_text(encoding="utf-8"))
            pinned_text = meta.get("youtube_shorts", {}).get("pinned_comment")
            if vid and pinned_text and not res.get("first_comment_posted"):
                try:
                    if yt_client is None:
                        yt_client = get_youtube_client()
                    post_youtube_first_comment(yt_client, vid, pinned_text)
                    res["first_comment_posted"] = True
                    res.pop("pending_first_comment", None)
                    print(f" -> Finalized live YT scheduled video {item['slug']} ({vid}) + posted first comment.")
                except Exception as exc:
                    print(f" -> Live YT first-comment warning for {item['slug']} ({vid}): {exc}")
            yslot["status"] = "published"
            yslot["published_at_ny"] = now_ny.isoformat()
            changed = True
            notify_publish_success(
                slug=item["slug"],
                platform="youtube_shorts",
                title_or_caption=f"[LIVE TERJADWAL YT] {meta.get('youtube_shorts', {}).get('title', item['slug'])}",
                live_url=res.get("url"),
                ny_time=now_str,
                dry_run=args.dry_run,
            )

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
            if not slot or slot.get("status") in ("published", "scheduled"):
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
            elif plat == "youtube_shorts":
                yt_uploads_24h += 1

            if not args.dry_run:
                slot["status"] = "published"
                slot["published_at_ny"] = now_ny.isoformat()
                slot["uploaded_at_ny"] = now_ny.isoformat()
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

    # Step 2 (HYBRID MODE): Pre-upload & natively schedule upcoming YouTube Shorts directly in YouTube Studio!
    can_preschedule_yt = (
        args.preschedule_yt_limit > 0
        and not args.episode
        and args.platform in ("all", "youtube_shorts")
        and (args.dry_run or all(os.getenv(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")))
    )
    if can_preschedule_yt:
        future_yt = []
        for item in schedule["episodes"]:
            slot = item.get("slots", {}).get("youtube_shorts")
            if not slot or slot.get("status") != "queued":
                continue
            pub_iso = slot.get("publish_at_ny", "")
            if pub_iso and not is_due(pub_iso, now_ny):
                future_yt.append((datetime.fromisoformat(pub_iso), item, slot))
        future_yt.sort(key=lambda x: x[0])

        prescheduled_this_run = 0
        for _, item, slot in future_yt:
            if prescheduled_this_run >= args.preschedule_yt_limit or yt_uploads_24h >= YT_MAX_UPLOADS_24H:
                print(
                    f"[Dispatcher] YT pre-schedule cap reached "
                    f"(this_run={prescheduled_this_run}/{args.preschedule_yt_limit}, last_24h={yt_uploads_24h}/{YT_MAX_UPLOADS_24H})."
                )
                break
            slug = item["slug"]
            meta = json.loads((ROOT / item["metadata_path"]).read_text(encoding="utf-8"))
            tag = item["release_tag"]
            assets = item["assets"]
            df = meta.get("drive_files", {})
            video_url = resolve_asset_url(repo, tag, assets.get("video_9x16"), df.get("video_9x16_id"), args.dry_run)
            thumb_url = resolve_asset_url(repo, tag, assets.get("thumbnail_9x16"), df.get("thumbnail_9x16_id"), args.dry_run)
            pub_iso = slot["publish_at_ny"]

            print(f" -> [HYBRID YT STUDIO] Pre-scheduling {slug} for {pub_iso} ({slot.get('wib_label')})")

            def _do_yt_sched(m=meta, vu=video_url, tu=thumb_url, pa=pub_iso):
                return publish_youtube_short(m, vu, tu, publish_at_iso=pa, dry_run=args.dry_run)

            try:
                res, attempts_used = run_with_retry(_do_yt_sched, max_attempts=2, dry_run=args.dry_run)
                print(f"    Scheduled in YT Studio (attempt {attempts_used}): {json.dumps(res)}")
                results.append({"episode": slug, "platform": "youtube_shorts_scheduled", "result": res})
                prescheduled_this_run += 1
                yt_uploads_24h += 1
                notify_publish_success(
                    slug=slug,
                    platform="youtube_shorts (SCHEDULED)",
                    title_or_caption=f"{meta['youtube_shorts']['title']} [Tayang: {slot.get('wib_label')}]",
                    live_url=res.get("url"),
                    ny_time=now_str,
                    dry_run=args.dry_run,
                )
                if not args.dry_run:
                    slot["status"] = "scheduled"
                    slot["uploaded_at_ny"] = now_ny.isoformat()
                    slot["publish_result"] = res
                    slot.pop("last_error", None)
                    changed = True
            except Exception as exc:
                err_msg = str(exc)
                print(f"    [HYBRID YT STUDIO] Pre-schedule failed for {slug}: {err_msg}")
                if "quotaExceeded" in err_msg or "uploadLimitExceeded" in err_msg:
                    print("    Stopping further YT pre-schedules until tomorrow's quota reset.")
                    break

    if changed and not args.dry_run:
        SCHEDULE_PATH.write_text(json.dumps(schedule, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print("[Dispatcher] Updated episodes_schedule.json.")

    if failures and not args.dry_run:
        raise SystemExit(f"{len(failures)} upload(s) failed after 3 retries (reported to Telegram).")

    if not results:
        print("[Dispatcher] No due episodes to publish at this time.")


if __name__ == "__main__":
    main()
