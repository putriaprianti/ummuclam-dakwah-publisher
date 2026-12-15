#!/usr/bin/env python3
"""
YouTube & Instagram Account Performance Monitor, Retention Drop-Off Diagnostician,
Content Expansion Strategist & Growth Tracker for @ummuclam.

What it monitors:
  1. YouTube Data API v3 + YouTube Analytics API:
     - Views, Likes, Comments, Watch Time, Average View Duration (s),
       Average View Percentage (%), Subscribers Gained, Video Duration.
  2. Instagram Graph API Insights (Reels & Feed Posts):
     - Plays/Views, Reach, Avg Watch Time, Likes, Comments, Saves, Shares.
  3. Automated Diagnostics:
     - Identifies Top-Performing videos & visual styles (LumReels / 3D / 2.5D).
     - Diagnoses WHY viewers don't watch longer (hook drop-off, pacing,
       duration mismatch, weak CTA/save ratio, low shareability).
     - Generates concrete Content Expansion Ideas from the top-performing video
       (Part 2 sequel, opposite angle, practical 3-step checklist, visual style double-down).
       Optionally enriches ideas with Gemini API if GEMINI_API_KEY secret is provided.
  4. Longitudinal Growth Tracking:
     - Saves snapshots into analytics/performance_history.json & writes
       analytics/latest_growth_report.md, then sends a crisp Indonesian summary to Telegram.
"""
import argparse
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from notify_telegram import send_telegram_message

ROOT = Path(__file__).resolve().parent.parent
SCHEDULE_PATH = ROOT / "episodes_schedule.json"
ANALYTICS_DIR = ROOT / "analytics"
HISTORY_PATH = ANALYTICS_DIR / "performance_history.json"
REPORT_MD_PATH = ANALYTICS_DIR / "latest_growth_report.md"
NY_TZ = ZoneInfo("America/New_York")
GRAPH_API_BASE = "https://graph.facebook.com/v21.0"


def _get_yt_clients():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
    )
    creds.refresh(Request())
    yt_data = build("youtube", "v3", credentials=creds)
    yt_analytics = build("youtubeAnalytics", "v2", credentials=creds)
    return yt_data, yt_analytics


def fetch_youtube_metrics(schedule: dict) -> list[dict]:
    if not all(os.getenv(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
        print("[Analytics] Skipping live YouTube fetch: YT credentials not set.")
        return []

    yt_data, yt_analytics = _get_yt_clients()
    video_map = {}
    for ep in schedule.get("episodes", []):
        yslot = ep.get("slots", {}).get("youtube_shorts", {})
        if yslot.get("status") != "published":
            continue
        res = yslot.get("publish_result", {})
        vid = res.get("video_id")
        if vid:
            video_map[vid] = ep

    if not video_map:
        print("[Analytics] No published YouTube video IDs in episodes_schedule.json yet.")
        return []

    ids = list(video_map.keys())
    resp = yt_data.videos().list(part="snippet,statistics,contentDetails", id=",".join(ids)).execute()

    end_date = datetime.now(NY_TZ).strftime("%Y-%m-%d")
    start_date = (datetime.now(NY_TZ) - timedelta(days=90)).strftime("%Y-%m-%d")

    records = []
    for item in resp.get("items", []):
        vid = item["id"]
        ep = video_map[vid]
        stats = item.get("statistics", {})
        views = int(stats.get("viewCount", 0))
        likes = int(stats.get("likeCount", 0))
        comments = int(stats.get("commentCount", 0))

        avg_dur_s = None
        avg_pct = None
        subs_gained = 0
        try:
            ar = (
                yt_analytics.reports()
                .query(
                    ids="channel==MINE",
                    startDate=start_date,
                    endDate=end_date,
                    metrics="views,averageViewDuration,averageViewPercentage,subscribersGained",
                    filters=f"video=={vid}",
                )
                .execute()
            )
            rows = ar.get("rows", [])
            if rows:
                _, avg_dur_s, avg_pct, subs_gained = rows[0]
        except Exception as exc:
            print(f"[Analytics] YT Analytics warning for {vid}: {exc}")

        meta = json.loads((ROOT / ep["metadata_path"]).read_text(encoding="utf-8"))
        records.append(
            {
                "platform": "youtube_shorts",
                "slug": ep["slug"],
                "title": meta["youtube_shorts"]["title"],
                "visual_format": meta.get("visual_format", "unknown"),
                "video_id": vid,
                "url": f"https://youtube.com/shorts/{vid}",
                "views": views,
                "likes": likes,
                "comments": comments,
                "saves": 0,
                "shares": 0,
                "avg_watch_sec": round(float(avg_dur_s), 1) if avg_dur_s is not None else None,
                "retention_pct": round(float(avg_pct), 1) if avg_pct is not None else None,
                "subs_gained": int(subs_gained or 0),
            }
        )
    return records


def fetch_instagram_metrics(schedule: dict) -> list[dict]:
    ig_user = os.getenv("IG_USER_ID", "").strip()
    token = os.getenv("IG_ACCESS_TOKEN", "").strip()
    if not ig_user or not token:
        print("[Analytics] Skipping live Instagram fetch: IG credentials not set.")
        return []

    import requests

    records = []
    for ep in schedule.get("episodes", []):
        res = ep.get("slots", {}).get("instagram_reels", {}).get("publish_result", {})
        media_id = res.get("media_id")
        if not media_id:
            continue

        meta = json.loads((ROOT / ep["metadata_path"]).read_text(encoding="utf-8"))
        m = {}
        for metric_set in (
            "views,reach,likes,comments,saved,shares,ig_reels_avg_watch_time",
            "views,reach,saved,shares",
        ):
            try:
                r = requests.get(
                    f"{GRAPH_API_BASE}/{media_id}/insights",
                    params={"metric": metric_set, "access_token": token},
                    timeout=30,
                )
                if r.status_code == 200:
                    m = {x["name"]: x["values"][0]["value"] for x in r.json().get("data", []) if x.get("values")}
                    break
                else:
                    print(f"[Analytics] IG Insights ({metric_set}) HTTP {r.status_code} for {media_id}: {r.text[:180]}")
            except Exception as exc:
                print(f"[Analytics] IG Insights warning for {media_id}: {exc}")

        if "likes" not in m or "comments" not in m:
            try:
                rn = requests.get(
                    f"{GRAPH_API_BASE}/{media_id}",
                    params={"fields": "like_count,comments_count", "access_token": token},
                    timeout=20,
                )
                if rn.status_code == 200:
                    nd = rn.json()
                    m.setdefault("likes", nd.get("like_count", 0))
                    m.setdefault("comments", nd.get("comments_count", 0))
            except Exception:
                pass

        avg_ms = m.get("ig_reels_avg_watch_time")
        avg_sec = round(float(avg_ms) / 1000.0, 1) if avg_ms else None
        views = int(m.get("views", m.get("plays", m.get("reach", 0))))
        # Estimate retention assuming ~60s baseline if duration unknown
        est_ret = round(min(100.0, (avg_sec / 60.0) * 100.0), 1) if avg_sec else None

        records.append(
            {
                "platform": "instagram_reels",
                "slug": ep["slug"],
                "title": meta["youtube_shorts"]["title"],
                "visual_format": meta.get("visual_format", "unknown"),
                "media_id": media_id,
                "views": views,
                "reach": int(m.get("reach", 0)),
                "likes": int(m.get("likes", 0)),
                "comments": int(m.get("comments", 0)),
                "saves": int(m.get("saved", 0)),
                "shares": int(m.get("shares", 0)),
                "avg_watch_sec": avg_sec,
                "retention_pct": est_ret,
            }
        )
    return records


def build_sample_records() -> list[dict]:
    """Realistic dry-run sample data to verify diagnosis, growth delta & Telegram formatting."""
    return [
        {
            "platform": "youtube_shorts",
            "slug": "ep04_two_minute_reset",
            "title": "Too Tired to Pray? Try This 2-Minute Reset (Surah Al-Baqarah 2:186)",
            "visual_format": "lumreels_044_3d_papercut_popup_book",
            "views": 4820,
            "likes": 412,
            "comments": 68,
            "saves": 0,
            "shares": 94,
            "avg_watch_sec": 49.6,
            "retention_pct": 69.6,
            "subs_gained": 41,
        },
        {
            "platform": "instagram_reels",
            "slug": "ep04_two_minute_reset",
            "title": "Too Tired to Pray? Try This 2-Minute Reset (Surah Al-Baqarah 2:186)",
            "visual_format": "lumreels_044_3d_papercut_popup_book",
            "views": 6350,
            "reach": 5400,
            "likes": 590,
            "comments": 82,
            "saves": 418,
            "shares": 215,
            "avg_watch_sec": 42.8,
            "retention_pct": 60.1,
        },
        {
            "platform": "youtube_shorts",
            "slug": "ep03_prophetic_gentleness",
            "title": "Why Softness Is Actually the Strongest Thing in the Room (Sahih Muslim 2594a)",
            "visual_format": "lumreels_081_3d_kintsugi_gold",
            "views": 1940,
            "likes": 145,
            "comments": 19,
            "saves": 0,
            "shares": 21,
            "avg_watch_sec": 19.2,
            "retention_pct": 40.3,
            "subs_gained": 9,
        },
    ]


def diagnose_retention(rec: dict) -> list[str]:
    """Explain WHY viewers dropped off early and what specific fix to apply."""
    reasons = []
    ret = rec.get("retention_pct")
    avg_s = rec.get("avg_watch_sec")
    views = max(1, rec.get("views", 0))
    save_rate = (rec.get("saves", 0) / views) * 100.0
    comment_rate = (rec.get("comments", 0) / views) * 100.0

    if ret is not None and not (ret == 0.0 and (avg_s is None or avg_s == 0.0)):
        if ret < 45.0:
            reasons.append(
                f"Retensi rendah ({ret}% / rata-rata {avg_s}s): 3 detik pertama belum cukup memancing rasa penasaran (perkuat Open-Loop hook & gerakkan visual 3D sejak detik 0.5)."
            )
        elif ret < 62.0:
            reasons.append(
                f"Penonton mulai turun di tengah ({ret}% / {avg_s}s): tambahkan visual pattern-interrupt (perubahan pose Avatar Opsi B + transisi 3D + foley SFX) tiap 4-6 detik."
            )
        else:
            reasons.append(
                f"Retensi kuat ({ret}% / {avg_s}s): tempo Formula Hybrid pelan-hangat & struktur langkah praktis berhasil menahan penonton sampai akhir!"
            )
    else:
        reasons.append("Data durasi tonton (retention) belum keluar dari YouTube/IG Analytics (normalnya tertunda 24–48 jam setelah upload).")

    if rec["platform"] == "instagram_reels" and save_rate < 2.0 and views >= 200:
        reasons.append(
            f"Rasio Save rendah ({save_rate:.1f}%): tampilkan badge 'SAVE THIS FIRST' di detik ke-3 dan kartu ringkasan 3 langkah praktis."
        )
    if comment_rate < 0.8 and views >= 200:
        reasons.append(
            f"Komentar masih minim ({comment_rate:.1f}%): pakai CTA 1 kata spesifik (contoh: Comment 'PEACE' / 'AAMIIN') untuk memicu algoritma."
        )
    return reasons


def generate_content_expansion(top_rec: dict) -> list[str]:
    """Generate concrete sequel & spin-off content ideas from the highest-performing video."""
    slug = top_rec["slug"]
    fmt = top_rec.get("visual_format", "LumReels 3D")
    title = top_rec["title"]

    ideas = [
        f"1) Sekuel Langsung (Part 2): Angkat masalah lanjutan dari '{title[:52]}...' dengan gaya visual serupa ({fmt}) + Avatar Adaptive-Style 380px.",
        "2) Format '3 Langkah 2-Menit' Versi Situasi Baru: Contoh — 'Too Anxious to Sleep? 2-Minute Night Reset (Ayat Al-Kursi)' atau 'When Your Chest Feels Too Tight (QS Ash-Sharh 94:5-6)'.",
        "3) Sudut Pandang Kebalikan / Myth-Buster: Jawab 1 keberatan terbesar di kolom komentar top video tersebut dengan struktur Formula Hybrid (Hook -> Save -> Ayat -> 3 Langkah -> Keyword CTA).",
    ]

    # Optional AI enrichment via Gemini if GEMINI_API_KEY is configured in GitHub Secrets
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        try:
            import requests

            prompt = (
                f"Channel dakwah bahasa Inggris @ummuclam (target USA, gaya hangat tenang Formula Hybrid). "
                f"Video terlaris kami: '{title}' (format visual: {fmt}, views: {top_rec['views']}, "
                f"retensi: {top_rec.get('retention_pct')}%). "
                f"Berikan 3 ide sekuel konten lanjutan yang singkat (masing-masing 1 kalimat dalam Bahasa Indonesia, "
                f"sebutkan judul Inggris + surat/hadis + alasan kenapa potensial viral)."
            )
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gemini_key}",
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=30,
            )
            if r.ok:
                txt = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                if txt:
                    ideas = [ln.strip() for ln in txt.splitlines() if ln.strip()][:5]
        except Exception as exc:
            print(f"[Analytics] Optional Gemini enrichment skipped: {exc}")
    return ideas


def load_history() -> list[dict]:
    if HISTORY_PATH.exists():
        return json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    return []


def compute_growth_delta(history: list[dict], total_views: int, total_saves: int, avg_ret: float) -> str:
    if not history:
        return "Snapshot pertama tercatat — minggu depan otomatis tampil persen kenaikan views, saves & retensi."
    prev = history[-1]
    prev_v = max(1, prev.get("total_views", 0))
    prev_s = max(1, prev.get("total_saves", 0))
    dv = ((total_views - prev_v) / prev_v) * 100.0
    ds = ((total_saves - prev_s) / prev_s) * 100.0
    dr = avg_ret - float(prev.get("avg_retention_pct", avg_ret))
    return (
        f"Dibanding laporan sebelumnya ({prev['date_ny']}): "
        f"Views {dv:+.1f}% | Saves {ds:+.1f}% | Retensi {dr:+.1f} poin%"
    )


def analyze_view_fluctuations(records: list[dict]) -> list[str]:
    """Diagnose why views rise sharply on some episodes and drop on others, with concrete fixes."""
    if len(records) < 2:
        return [
            "Baru ada 1 konten terpantau — setelah 2–3 episode tayang, analisa naik-turun views antar-gaya visual otomatis aktif."
        ]

    by_views = sorted(records, key=lambda r: r.get("views", 0), reverse=True)
    hi = by_views[0]
    lo = by_views[-1]
    hi_v = max(1, hi.get("views", 0))
    lo_v = lo.get("views", 0)
    drop_pct = round((1.0 - lo_v / hi_v) * 100.0, 1)

    notes = [
        f"Gap views tertinggi vs terendah: {hi['slug']} ({hi_v:,} views, {hi.get('visual_format')}) "
        f"vs {lo['slug']} ({lo_v:,} views, {lo.get('visual_format')}) — selisih -{drop_pct}%."
    ]
    lo_ret = lo.get("retention_pct") or 0
    hi_ret = hi.get("retention_pct") or 0
    if hi_ret - lo_ret >= 10:
        notes.append(
            f"Penyebab utama drop: retensi {lo['slug']} ({lo_ret}%) jauh di bawah pemenang ({hi_ret}%). "
            "Solusi: pangkas intro <=0.2s, pakai hook spesifik 2 detik pertama, dan ganti elemen visual tiap 4–6 detik."
        )
    if (lo.get("duration_sec") or 0) > 75:
        notes.append(
            f"Durasi {lo['slug']} ({lo.get('duration_sec')}s) terlalu panjang untuk feed Shorts/Reels. "
            "Solusi: kunci durasi sweet spot 55–68 detik agar completion rate & rewatch naik."
        )
    if hi.get("visual_format") != lo.get("visual_format"):
        notes.append(
            f"Gaya '{hi.get('visual_format')}' mengungguli '{lo.get('visual_format')}'. "
            "Solusi: naikkan porsi gaya pemenang ke 60% pada batch produksi berikutnya."
        )
    if len(notes) == 1:
        notes.append(
            "Performa antar-episode relatif stabil — pertahankan jadwal USA Prime Time dan uji variasi judul hook lebih emosional."
        )
    return notes


def evaluate_phase2_microloop_readiness(
    schedule: dict,
    records: list[dict],
    avg_ret: float,
    top_rec: dict,
    now_ny: datetime,
) -> tuple[bool, list[str]]:
    """Check if channel met Phase 2 criteria (>=14 days daily cadence + >=10 published eps + >=70% avg retention)
    and warn when queued episode stock is running low."""
    pub_dates: list[datetime] = []
    pub_ep_nums: set[int] = set()
    queued_ep_nums: set[int] = set()

    for ep in schedule.get("episodes", []):
        ep_num = ep.get("episode")
        slots = ep.get("slots", {})
        has_pub_video = False
        has_queued_video = False
        for plat in ("youtube_shorts", "instagram_reels"):
            s = slots.get(plat, {})
            if s.get("status") == "published":
                has_pub_video = True
                ts = s.get("published_at_ny") or s.get("publish_at_ny")
                if ts:
                    try:
                        pub_dates.append(datetime.fromisoformat(ts))
                    except Exception:
                        pass
            elif s.get("status") == "queued":
                has_queued_video = True
        if has_pub_video and ep_num is not None:
            pub_ep_nums.add(ep_num)
        if has_queued_video and ep_num is not None:
            queued_ep_nums.add(ep_num)

    days_live = max(0, (now_ny - min(pub_dates)).days) if pub_dates else 0
    pub_count = len(pub_ep_nums)
    queued_count = len(queued_ep_nums)
    total_views = sum(r.get("views", 0) for r in records)

    # Ready when >=14 days running, >=10 episodes published, and retention >=70% (or strong views if retention API lags)
    ret_ready = (avg_ret >= 70.0) or (avg_ret == 0.0 and total_views >= 3000)
    is_ready = (days_live >= 14) and (pub_count >= 10) and ret_ready

    lines: list[str] = []
    if is_ready:
        lines.append(
            f"🚨 SIAP NAIK FASE 2 — Waktunya aktifkan Batch Micro-Loop (18–25 detik seamless loop, 3–4x/minggu)!"
        )
        lines.append(
            f"Syarat terpenuhi: Hari ke-{days_live} · {pub_count} episode tayang · Avg Retensi {avg_ret}% (target ≥70%)."
        )
        lines.append(
            f"Rekomendasi batch: pakai gaya pemenang '{top_rec.get('visual_format')}' & turunkan 1 ayat + 1 kalimat pendek dari topik '{top_rec.get('slug')}'."
        )
    else:
        need = []
        if days_live < 14:
            need.append(f"Hari ke-{days_live}/14")
        if pub_count < 10:
            need.append(f"{pub_count}/10 episode tayang")
        if not ret_ready:
            need.append(f"Avg Retensi {avg_ret}% (target ≥70%)")
        lines.append(
            f"Belum masuk Fase 2 Micro-Loop ({' · '.join(need)}). Pertahankan ritme 1 video/hari dulu."
        )

    if queued_count <= 3:
        lines.append(
            f"⚠️ Sisa stok antrean tinggal {queued_count} episode — waktunya buka Antigravity untuk produksi batch berikutnya!"
        )
    else:
        lines.append(f"Stok antrean terjadwal masih aman: {queued_count} episode menunggu tayang.")

    return is_ready, lines


def main():
    parser = argparse.ArgumentParser(description="Ummuclam YT & IG Analytics Monitor + Telegram Reporter")
    parser.add_argument("--dry-run", action="store_true", help="Run with realistic sample data & print Telegram report")
    args = parser.parse_args()

    ANALYTICS_DIR.mkdir(parents=True, exist_ok=True)
    schedule = json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))
    now_ny = datetime.now(NY_TZ)

    if args.dry_run:
        records = build_sample_records()
    else:
        records = fetch_youtube_metrics(schedule) + fetch_instagram_metrics(schedule)

    if not records:
        msg = (
            f"<b>📊 LAPORAN PANTAU @ummuclam ({now_ny.strftime('%d %b %Y')})</b>\n"
            "Belum ada video berstatus <code>published</code> dengan ID YouTube/IG di <code>episodes_schedule.json</code>.\n"
            "Laporan retensi & rekomendasi konten akan otomatis aktif setelah episode pertama tayang."
        )
        send_telegram_message(msg, dry_run=args.dry_run)
        return

    sorted_recs = sorted(records, key=lambda r: r.get("views", 0), reverse=True)
    top_rec = sorted_recs[0]
    weak_recs = sorted(
        [r for r in records if (r.get("retention_pct") or 0) > 0],
        key=lambda r: r["retention_pct"],
    )
    lowest_ret_rec = weak_recs[0] if weak_recs else top_rec

    total_views = sum(r.get("views", 0) for r in records)
    total_saves = sum(r.get("saves", 0) for r in records)
    ret_vals = [r["retention_pct"] for r in records if (r.get("retention_pct") or 0) > 0]
    avg_ret = round(sum(ret_vals) / len(ret_vals), 1) if ret_vals else 0.0

    history = load_history()
    growth_line = compute_growth_delta(history, total_views, total_saves, avg_ret)
    weak_diag = diagnose_retention(lowest_ret_rec)
    top_diag = diagnose_retention(top_rec)
    fluct_notes = analyze_view_fluctuations(records)
    expansion_ideas = generate_content_expansion(top_rec)
    phase2_ready, phase2_lines = evaluate_phase2_microloop_readiness(
        schedule, records, avg_ret, top_rec, now_ny
    )

    # Save Markdown growth report into repo
    md_lines = [
        f"# Laporan Pantau & Perkembangan Konten `@ummuclam` ({now_ny.strftime('%Y-%m-%d %H:%M EST')})",
        "",
        f"**Ringkasan Pertumbuhan:** {growth_line}",
        f"- Total Views Terpantau: **{total_views:,}**",
        f"- Total Saves (IG): **{total_saves:,}**",
        f"- Rata-rata Retensi Tonton: **{avg_ret}%**",
        "",
        "## 1. Konten Paling Banyak Ditonton (Top Performer)",
        f"- **{top_rec['title']}** (`{top_rec['platform']}` · `{top_rec['visual_format']}`)",
        f"- Views: **{top_rec['views']:,}** | Likes: **{top_rec['likes']:,}** | Comments: **{top_rec['comments']:,}** | Saves: **{top_rec.get('saves', 0):,}** | Avg Watch: **{top_rec.get('avg_watch_sec')}s ({top_rec.get('retention_pct')}%)**",
        f"- Catatan: {top_diag[0]}",
        "",
        "## 2. Analisa Naik-Turun Views & Solusi",
    ]
    for fn in fluct_notes:
        md_lines.append(f"- {fn}")
    md_lines += [
        "",
        "## 3. Diagnosis Retensi (Kenapa Tidak Lama Menonton?)",
        f"- Video paling perlu diperbaiki: **{lowest_ret_rec['title']}** (`{lowest_ret_rec['platform']}` — retensi **{lowest_ret_rec.get('retention_pct')}%** / **{lowest_ret_rec.get('avg_watch_sec')}s**)",
    ]
    for d in weak_diag:
        md_lines.append(f"  - {d}")
    md_lines += ["", "## 4. Cara Mengembangkan Konten dari Video Terlaris"]
    for idea in expansion_ideas:
        md_lines.append(f"- {idea}")
    md_lines += ["", "## 5. Status Fase 2 (Micro-Loop 18–25s) & Stok Antrean"]
    for p2 in phase2_lines:
        md_lines.append(f"- {p2}")

    if not args.dry_run:
        REPORT_MD_PATH.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        history.append(
            {
                "date_ny": now_ny.strftime("%Y-%m-%d"),
                "total_views": total_views,
                "total_saves": total_saves,
                "avg_retention_pct": avg_ret,
                "top_slug": top_rec["slug"],
                "phase2_microloop_ready": phase2_ready,
                "records": records,
            }
        )
        HISTORY_PATH.write_text(json.dumps(history[-52:], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Send concise structured report to Telegram
    phase2_hdr = "🚨 FASE 2 MICRO-LOOP SIAP!" if phase2_ready else "🧭 Status Fase 2 (Micro-Loop) & Stok:"
    tg_msg = (
        f"<b>📊 LAPORAN PERKEMBANGAN YT & IG — @ummuclam</b>\n"
        f"<i>{now_ny.strftime('%d %b %Y · %H:%M EST')}</i>\n\n"
        f"<b>📈 Pertumbuhan:</b>\n{growth_line}\n"
        f"• Total Views: <b>{total_views:,}</b> | Saves: <b>{total_saves:,}</b> | Avg Retensi: <b>{avg_ret}%</b>\n\n"
        f"<b>🏆 Konten Paling Banyak Ditonton:</b>\n"
        f"• {top_rec['title'][:78]}\n"
        f"• Platform: <code>{top_rec['platform']}</code> | Gaya: <code>{top_rec['visual_format']}</code>\n"
        f"• Views: <b>{top_rec['views']:,}</b> | Avg Watch: <b>{top_rec.get('avg_watch_sec')}s ({top_rec.get('retention_pct')}%)</b> | Saves: <b>{top_rec.get('saves', 0)}</b>\n\n"
        f"<b>📉 Analisa Naik-Turun Views & Solusi:</b>\n"
        + "\n".join(f"• {n}" for n in fluct_notes)
        + f"\n\n<b>🔍 Diagnosis Retensi ({lowest_ret_rec['slug']} — {lowest_ret_rec.get('retention_pct')}%):</b>\n"
        + "\n".join(f"  - {r}" for r in weak_diag)
        + "\n\n<b>🚀 Ide Pengembangan dari Konten Terlaris:</b>\n"
        + "\n".join(f"• {idea}" for idea in expansion_ideas)
        + f"\n\n<b>{phase2_hdr}</b>\n"
        + "\n".join(f"• {p2}" for p2 in phase2_lines)
    )
    send_telegram_message(tg_msg, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
