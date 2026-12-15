#!/usr/bin/env python3
"""
Adaptive Public Comment Auto-Reply Engine for @ummuclam (YouTube & Instagram).

Features:
  - Scans recent public comments on published YouTube Shorts and Instagram Reels/Posts.
  - Skips spam/links, channel owner's own comments, and already-replied comment IDs
    (tracked persistently in analytics/replied_comments.json).
  - Detects commenter's LANGUAGE (English, Indonesian, Malay, Arabic, etc.) AND
    TONE/REGISTER:
      * sopan        (polite / formal / respectful)
      * santai       (warm / friendly / casual)
      * tongkrongan  (relaxed hangout buddy vibe)
      * gaul         (slang / Gen-Z / upbeat expressive)
  - Uses Gemini 2.5 Flash (if GEMINI_API_KEY secret is set) for ultra-natural,
    human-like, tone-matched 1-2 sentence replies, with a rich built-in multi-language
    & multi-tone fallback engine if GEMINI_API_KEY is not set.
  - Respects official platform API rules:
      * YouTube Data API v3: posts public comment replies via comments().insert
        (Note: YouTube's official API does not expose a creator "like/heart comment" endpoint).
      * Instagram Graph API v21.0: posts public replies via POST /{comment_id}/replies
        (Note: Meta's official Graph API does not expose a comment-like endpoint for IG).
  - Caps replies per run (default max 15) for anti-spam safety and sends a concise
    activity digest to Telegram when new comments are answered.
"""
import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from notify_telegram import send_telegram_message

ROOT = Path(__file__).resolve().parent.parent
SCHEDULE_PATH = ROOT / "episodes_schedule.json"
STATE_PATH = ROOT / "analytics" / "replied_comments.json"
NY_TZ = ZoneInfo("America/New_York")
GRAPH_API_BASE = "https://graph.facebook.com/v21.0"

SPAM_PATTERNS = [
    r"https?://",
    r"whatsapp\.com",
    r"t\.me/",
    r"crypto|forex|investment|slot\s*gacor|judol",
    r"check\s+my\s+profile|dm\s+me\s+for\s+promo",
]

ID_WORDS = {
    "banget", "bgt", "kak", "kakak", "bray", "gan", "cuy", "wih", "mantap",
    "keren", "parah", "bang", "mas", "mba", "mbak", "terima", "kasih",
    "makasih", "semoga", "sangat", "bermanfaat", "lanjut", "lanjutin", "bagus",
    "suka", "capek", "lelah", "tenang", "adem", "nangis", "butuh", "bangettt",
    "sih", "nih", "dong", "deh", "gue", "gw", "aku", "yg", "gak", "nggak",
    "bisa", "terus", "juga", "buat", "bahan", "santuy", "cocok", "animasinya",
    "pengingatnya", "udah", "mampir",
}

EN_WORDS = {
    "this", "the", "that", "needed", "tonight", "today", "thank", "thanks",
    "love", "really", "beautiful", "reminder", "hit", "hits", "diff", "cap",
    "fr", "for", "you", "your", "my", "is", "are", "was", "so", "very", "heart",
    "peace", "please", "more", "amazing", "video", "allah", "may", "bless",
}

GAUL_ID_MARKERS = {"wih", "parah", "cuy", "bro", "bray", "gw", "gue", "bgt", "gokil", "asli", "mantul", "kece", "vibes", "relate"}
TONGKRONGAN_ID_MARKERS = {"bang", "masbro", "santuy", "ngopi", "nongkrong", "gas", "gaskeun", "lanjutin", "kuy", "brok", "bray"}
SOPAN_ID_MARKERS = {"assalamualaikum", "jazakallah", "jazakumullah", "barakallah", "terima kasih", "sangat bermanfaat", "masyaallah", "ustadzah", "kakak"}

GAUL_EN_MARKERS = {"fr", "no cap", "lowkey", "highkey", "hit diff", "hits different", "fire", "vibe", "bruh", "ngl", "literally", "goated", "bussin"}
SOPAN_EN_MARKERS = {"assalamu", "jazakallah", "barakallah", "may allah", "thank you so much", "truly appreciate", "beautiful reminder", "subhanallah", "mashallah"}

KEYWORDS_CTA = {"peace", "ease", "alhamdulillah", "aamiin", "amin"}


def is_spam(text: str) -> bool:
    low = text.lower().strip()
    if not low:
        return True
    # Allow single-character warm emojis (❤️, 🤲, 🔥, etc.), only reject single ASCII punctuation/letters
    if len(low) < 2 and low.isascii():
        return True
    return any(re.search(pat, low) for pat in SPAM_PATTERNS)


def detect_language_and_tone(text: str) -> tuple[str, str]:
    low = text.lower()
    tokens = set(re.findall(r"[a-z']+", low))

    # Arabic script check
    if re.search(r"[\u0600-\u06FF]", text):
        return "ar", "sopan"

    # Indonesian vs English comparison
    id_hits = len(tokens & ID_WORDS)
    en_hits = len(tokens & EN_WORDS)
    lang = "id" if (id_hits > 0 and id_hits >= en_hits) else "en"

    if lang == "id":
        if any(m in low for m in SOPAN_ID_MARKERS):
            return "id", "sopan"
        if tokens & TONGKRONGAN_ID_MARKERS:
            return "id", "tongkrongan"
        if tokens & GAUL_ID_MARKERS:
            return "id", "gaul"
        return "id", "santai"
    else:
        if any(m in low for m in SOPAN_EN_MARKERS):
            return "en", "sopan"
        if any(m in low for m in GAUL_EN_MARKERS):
            return "en", "gaul"
        if "bro" in tokens or "mate" in tokens or "man" in tokens:
            return "en", "tongkrongan"
        return "en", "santai"


def generate_adaptive_reply(comment_text: str, author: str, ep_title: str, dry_run: bool = False) -> tuple[str, str, str]:
    lang, tone = detect_language_and_tone(comment_text)
    cleaned_single = re.sub(r"[^a-z]", "", comment_text.lower())

    # Optional Gemini 2.5 Flash humanizer (best natural language + tone matching for ANY language)
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key and not dry_run:
        try:
            import requests

            prompt = (
                f"Kamu admin channel dakwah hangat '@ummuclam' (video: '{ep_title}'). "
                f"Balas komentar publik dari '{author}': \"{comment_text}\".\n"
                f"Aturan WAJIB:\n"
                f"1. Gunakan BAHASA YANG SAMA PERSIS dengan komentar (deteksi awal: {lang}).\n"
                f"2. Sesuaikan GAYA BAHASA dengan pengomentar (deteksi awal: {tone} — sopan/tongkrongan/gaul/santai), tetap hangat, ramah, manusiawi, dan elegan (tidak kaku seperti robot).\n"
                f"3. Panjang maksimal 1-2 kalimat singkat (di bawah 180 karakter), boleh pakai 1 emoji hangat.\n"
                f"4. Jika komentar hanya kata kunci CTA seperti 'PEACE' atau 'AAMIIN', berikan doa singkat + pengingat hangat untuk save/subscribe.\n"
                f"5. Tulis HANYA teks balasannya saja tanpa tanda kutip."
            )
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gemini_key}",
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=25,
            )
            if r.ok:
                reply = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip().strip('"')
                if 4 <= len(reply) <= 280:
                    return reply, lang, tone
        except Exception as exc:
            print(f"[Engage] Gemini reply fallback triggered: {exc}")

    # Keyword CTA instant warm responses
    if cleaned_single in KEYWORDS_CTA:
        if lang == "id":
            return (
                "Aamiin 🤍 Simpan pengingat 2 menit ini ya buat malam-malam pas lagi capek — "
                "Bismillah, Astaghfirullah 3x, lalu curhat 1 kalimat jujur ke Allah.",
                lang,
                "santai",
            )
        return (
            "Peace be upon your heart tonight 🤍 Save this 2-minute reset for heavy days — "
            "Bismillah, Astaghfirullah x3, and one honest sentence to Allah.",
            "en",
            "santai",
        )

    # Built-in tone-matched templates (Arabic / Indonesian / English)
    if lang == "ar":
        return "بارك الله فيك وجزاك الله خيراً 🤍 نسأل الله أن يرزق قلبك السكينة والطمأنينة دائماً.", "ar", "sopan"

    if lang == "id":
        if tone == "sopan":
            return (
                "Wa'alaikumussalam, jazakumullahu khair atas doanya 🤍 Semoga pengingat singkat ini "
                "membawa ketenangan di hati hari ini. Jangan lupa save ya kak!"
            ), lang, tone
        if tone == "tongkrongan":
            return (
                "Siap bang, makasih banyak udah mampir! ☕ Emang kadang butuh jeda bentar aja biar kepala adem lagi. "
                "Gas terus, doain channel ini istiqomah ya 🙌"
            ), lang, tone
        if tone == "gaul":
            return (
                "Wih makasih banyak udah relate! 🔥 Pelan-pelan aja yang penting jalan terus — "
                "jangan lupa di-save biar gampang dibuka lagi pas lagi capek 🙌"
            ), lang, tone
        return (
            "Makasih banyak udah nonton sampai habis 🤍 Semoga harimu jadi lebih ringan dan tenang ya, "
            "simpan aja videonya buat jaga-jaga pas lagi butuh jeda!"
        ), lang, tone

    # English tones
    if tone == "sopan":
        return (
            "JazakAllahu khair for your kind words 🤍 May Allah fill your heart with calm and ease today. "
            "So glad this reminder reached you!"
        ), lang, tone
    if tone == "tongkrongan":
        return (
            "Appreciate you dropping by, man 🙌 Sometimes a quiet 2-minute breather is all we need to reset. "
            "Glad this one resonated with you!"
        ), lang, tone
    if tone == "gaul":
        return (
            "Appreciate you fr 🙌 Sometimes the smallest pause hits different when life gets loud — "
            "save this one for the heavy nights!"
        ), lang, tone
    return (
        "So glad this found you at the right moment 🤍 Save it for whenever the day feels heavy, "
        "and welcome to the @ummuclam family!"
    ), lang, tone


def load_replied_state() -> dict:
    if STATE_PATH.exists():
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        data.setdefault("youtube", [])
        data.setdefault("instagram", [])
        data.setdefault("facebook", [])
        return data
    return {"youtube": [], "instagram": [], "facebook": []}


def save_replied_state(state: dict):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Keep last 2000 IDs per platform
    state["youtube"] = state.get("youtube", [])[-2000:]
    state["instagram"] = state.get("instagram", [])[-2000:]
    state["facebook"] = state.get("facebook", [])[-2000:]
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def engage_youtube_comments(schedule: dict, state: dict, max_replies: int, dry_run: bool) -> list[dict]:
    if not all(os.getenv(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
        return []

    from publish_youtube import get_youtube_client

    yt = get_youtube_client()
    me = yt.channels().list(part="id", mine=True).execute()
    my_channel_id = me["items"][0]["id"] if me.get("items") else ""

    replied_set = set(state.get("youtube", []))
    actions = []

    # Build video_id -> title map from schedule
    vid_titles: dict[str, str] = {}
    for ep in schedule.get("episodes", []):
        res = ep.get("slots", {}).get("youtube_shorts", {}).get("publish_result", {})
        vid = res.get("video_id")
        if vid:
            meta = json.loads((ROOT / ep["metadata_path"]).read_text(encoding="utf-8"))
            vid_titles[vid] = meta["youtube_shorts"]["title"]

    # Collect threads from BOTH allThreadsRelatedToChannelId (catches EVERY video!) AND per-video list
    all_threads: dict[str, tuple[dict, str]] = {}
    if my_channel_id:
        try:
            ch_threads = yt.commentThreads().list(
                part="snippet,replies",
                allThreadsRelatedToChannelId=my_channel_id,
                maxResults=50,
                order="time",
            ).execute()
            for th in ch_threads.get("items", []):
                vid = th["snippet"].get("videoId", "")
                all_threads[th["id"]] = (th, vid_titles.get(vid, "Ummuclam Islamic Reminder"))
        except Exception as exc:
            print(f"[Engage YT] Channel-wide scan warning: {exc}")

    for vid, title in vid_titles.items():
        try:
            threads = yt.commentThreads().list(
                part="snippet,replies", videoId=vid, maxResults=50, order="time"
            ).execute()
            for th in threads.get("items", []):
                all_threads.setdefault(th["id"], (th, title))
        except Exception as exc:
            print(f"[Engage YT] Skip {vid}: {exc}")

    print(f"[Engage YT] Scanning {len(all_threads)} comment thread(s) across channel {my_channel_id}...")
    inspected_viewer_msgs = 0

    for cid, (th, title) in all_threads.items():
        if len(actions) >= max_replies:
            break
        top = th["snippet"]["topLevelComment"]["snippet"]
        top_author_id = top.get("authorChannelId", {}).get("value", "")
        total_reply_count = int(th["snippet"].get("totalReplyCount", 0))

        # Fetch full replies list if there are replies (avoids YouTube truncating replies at 5)
        existing_replies = th.get("replies", {}).get("comments", [])
        if total_reply_count > len(existing_replies):
            try:
                rl = yt.comments().list(part="snippet", parentId=cid, maxResults=50).execute()
                existing_replies = rl.get("items", existing_replies)
            except Exception:
                pass

        # Case A: Top-level comment is by a VIEWER (not us)
        if top_author_id != my_channel_id:
            inspected_viewer_msgs += 1
            owner_already_replied = any(
                r["snippet"].get("authorChannelId", {}).get("value") == my_channel_id
                for r in existing_replies
            )
            if cid not in replied_set and not owner_already_replied:
                text = top.get("textOriginal", "")
                author = top.get("authorDisplayName", "friend")
                if not is_spam(text):
                    reply_text, lang, tone = generate_adaptive_reply(text, author, title, dry_run=dry_run)
                    if not dry_run:
                        yt.comments().insert(
                            part="snippet",
                            body={"snippet": {"parentId": cid, "textOriginal": reply_text}},
                        ).execute()
                        state["youtube"].append(cid)
                        replied_set.add(cid)
                    actions.append(
                        {
                            "platform": "youtube",
                            "author": author,
                            "comment": text[:100],
                            "lang": lang,
                            "tone": tone,
                            "reply": reply_text,
                        }
                    )
                    continue
            elif owner_already_replied and cid not in replied_set:
                replied_set.add(cid)

        # Case B: Viewer REPLIES inside ANY thread (especially replies under OUR OWN pinned first comment!)
        # Sort chronologically and check if there are viewer replies after our last reply in this thread
        if existing_replies:
            sorted_replies = sorted(existing_replies, key=lambda r: r["snippet"].get("publishedAt", ""))
            last_owner_idx = -1
            for idx, r in enumerate(sorted_replies):
                if r["snippet"].get("authorChannelId", {}).get("value") == my_channel_id:
                    last_owner_idx = idx

            for idx, r in enumerate(sorted_replies):
                if len(actions) >= max_replies:
                    break
                rid = r["id"]
                rs = r["snippet"]
                if rs.get("authorChannelId", {}).get("value") == my_channel_id:
                    continue
                inspected_viewer_msgs += 1
                # If owner already replied AFTER this viewer reply (on non-pinned threads), skip;
                # on our own pinned comment thread, reply to each unique viewer reply once by reply ID!
                if rid in replied_set:
                    continue
                if top_author_id != my_channel_id and idx < last_owner_idx:
                    replied_set.add(rid)
                    continue

                text = rs.get("textOriginal", "")
                author = rs.get("authorDisplayName", "friend")
                if is_spam(text):
                    continue

                reply_text, lang, tone = generate_adaptive_reply(text, author, title, dry_run=dry_run)
                tagged_reply = f"{author} {reply_text}" if author.startswith("@") else reply_text
                if not dry_run:
                    yt.comments().insert(
                        part="snippet",
                        body={"snippet": {"parentId": cid, "textOriginal": tagged_reply}},
                    ).execute()
                    state["youtube"].append(rid)
                    replied_set.add(rid)

                actions.append(
                    {
                        "platform": "youtube_reply",
                        "author": author,
                        "comment": text[:100],
                        "lang": lang,
                        "tone": tone,
                        "reply": tagged_reply,
                    }
                )

    print(f"[Engage YT] Inspected {inspected_viewer_msgs} viewer comment(s)/reply(s); sent {len(actions)} new replies.")
    return actions


def engage_instagram_comments(schedule: dict, state: dict, max_replies: int, dry_run: bool) -> list[dict]:
    ig_user = os.getenv("IG_USER_ID", "").strip()
    token = os.getenv("IG_ACCESS_TOKEN", "").strip()
    if not ig_user or not token:
        return []

    import requests

    replied_set = set(state.get("instagram", []))
    actions = []

    # Collect scheduled media IDs + latest live media directly from IG account (catches manual/older posts too)
    media_targets: list[tuple[str, str, str]] = []
    seen_media: set[str] = set()
    for ep in schedule.get("episodes", []):
        meta = json.loads((ROOT / ep["metadata_path"]).read_text(encoding="utf-8"))
        title = meta["youtube_shorts"]["title"]
        for slot_name in ("instagram_reels", "instagram_post"):
            mid = ep.get("slots", {}).get(slot_name, {}).get("publish_result", {}).get("media_id")
            if mid and mid not in seen_media:
                seen_media.add(mid)
                media_targets.append((mid, slot_name, title))

    try:
        mr = requests.get(
            f"{GRAPH_API_BASE}/{ig_user}/media",
            params={"fields": "id,caption,media_product_type", "limit": 15, "access_token": token},
            timeout=30,
        )
        if mr.ok:
            for m in mr.json().get("data", []):
                mid = m.get("id")
                if mid and mid not in seen_media:
                    seen_media.add(mid)
                    mtype = "instagram_reels" if m.get("media_product_type") == "REELS" else "instagram_post"
                    cap = (m.get("caption") or "Ummuclam reminder").splitlines()[0][:80]
                    media_targets.append((mid, mtype, cap))
    except Exception as exc:
        print(f"[Engage IG] Media list warning: {exc}")

    for media_id, slot_name, title in media_targets:
        if len(actions) >= max_replies:
            break
        try:
            r = requests.get(
                f"{GRAPH_API_BASE}/{media_id}/comments",
                params={"fields": "id,text,username,replies{id,username}", "limit": 25, "access_token": token},
                timeout=30,
            )
            r.raise_for_status()
            comments = r.json().get("data", [])
        except Exception as exc:
            print(f"[Engage IG] Skip {media_id}: {exc}")
            continue

        for cm in comments:
            if len(actions) >= max_replies:
                break
            cid = cm["id"]
            if cid in replied_set:
                continue
            username = cm.get("username", "friend")
            if username.lower() == "ummuclam":
                continue
            existing_replies = cm.get("replies", {}).get("data", [])
            if any(x.get("username", "").lower() == "ummuclam" for x in existing_replies):
                replied_set.add(cid)
                continue

            text = cm.get("text", "")
            if is_spam(text):
                continue

            reply_text, lang, tone = generate_adaptive_reply(text, username, title, dry_run=dry_run)
            if not dry_run:
                pr = requests.post(
                    f"{GRAPH_API_BASE}/{cid}/replies",
                    data={"message": reply_text, "access_token": token},
                    timeout=30,
                )
                pr.raise_for_status()
                state["instagram"].append(cid)
                replied_set.add(cid)

            actions.append(
                {
                    "platform": slot_name,
                    "author": f"@{username}",
                    "comment": text[:100],
                    "lang": lang,
                    "tone": tone,
                    "reply": reply_text,
                }
            )
    return actions


def _discover_facebook_page(ig_user: str, token: str):
    """Discover the linked Facebook Page ID and Page Access Token from IG_ACCESS_TOKEN (or optional FB_PAGE_ID)."""
    import requests

    explicit_pid = os.getenv("FB_PAGE_ID", "").strip()
    explicit_tok = os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip()
    if explicit_pid and explicit_tok:
        return explicit_pid, explicit_tok, "FB Page"

    # Method 1: User token with /me/accounts (matches page linked to IG_USER_ID)
    try:
        r = requests.get(
            f"{GRAPH_API_BASE}/me/accounts",
            params={"fields": "id,name,access_token,instagram_business_account", "limit": 25, "access_token": token},
            timeout=25,
        )
        if r.ok:
            pages = r.json().get("data", [])
            print(f"[Engage FB] /me/accounts found {len(pages)} page(s): {[p.get('name') + ':' + p.get('id', '') for p in pages]}")
            matched = None
            for p in pages:
                if explicit_pid and p.get("id") == explicit_pid:
                    matched = p
                    break
                iba = (p.get("instagram_business_account") or {}).get("id")
                if ig_user and iba == ig_user:
                    matched = p
                    break
            if not matched and len(pages) == 1:
                matched = pages[0]
            if matched and matched.get("id") and matched.get("access_token"):
                return matched["id"], matched["access_token"], matched.get("name", "FB Page")
        else:
            print(f"[Engage FB] /me/accounts returned HTTP {r.status_code}: {r.text[:220]}")
    except Exception as exc:
        print(f"[Engage FB] /me/accounts error: {exc}")

    # Method 2: Token might already be a Facebook Page Access Token (check /me?fields=id,name,instagram_business_account)
    try:
        r2 = requests.get(
            f"{GRAPH_API_BASE}/me",
            params={"fields": "id,name,instagram_business_account", "access_token": token},
            timeout=25,
        )
        if r2.ok:
            me = r2.json()
            if me.get("instagram_business_account") or explicit_pid:
                return me["id"], token, me.get("name", "FB Page")
    except Exception as exc:
        print(f"[Engage FB] /me check error: {exc}")

    return None, None, None


def engage_facebook_comments(state: dict, max_replies: int, dry_run: bool) -> list[dict]:
    ig_user = os.getenv("IG_USER_ID", "").strip()
    token = os.getenv("IG_ACCESS_TOKEN", "").strip()
    if not token:
        return []

    import requests

    page_id, page_token, page_name = _discover_facebook_page(ig_user, token)
    if not page_id or not page_token:
        print("[Engage FB] No accessible Facebook Page found via current token (check pages_show_list / pages_read_engagement / pages_manage_engagement).")
        return []

    print(f"[Engage FB] Scanning Facebook Page '{page_name}' (ID: {page_id}) for Reels, Videos, Posts & Feed comments...")
    replied_set = set(state.get("facebook", []))
    actions = []

    # Collect recent Facebook Page objects: Reels (cross-posted from IG!), Videos, Feed, and Published Posts
    objects: list[tuple[str, str, str]] = []
    seen_objs: set[str] = set()
    endpoints = [
        ("facebook_reels", f"{GRAPH_API_BASE}/{page_id}/video_reels", {"fields": "id,description", "limit": 15}),
        ("facebook_video", f"{GRAPH_API_BASE}/{page_id}/videos", {"fields": "id,description,title", "limit": 15}),
        ("facebook_feed", f"{GRAPH_API_BASE}/{page_id}/feed", {"fields": "id,message,story", "limit": 15}),
        ("facebook_post", f"{GRAPH_API_BASE}/{page_id}/published_posts", {"fields": "id,message", "limit": 15}),
    ]
    for label, url, params in endpoints:
        try:
            r = requests.get(url, params={**params, "access_token": page_token}, timeout=25)
            if not r.ok:
                print(f"[Engage FB] {label} list HTTP {r.status_code}: {r.text[:180]}")
                continue
            for item in r.json().get("data", []):
                oid = item.get("id")
                if oid and oid not in seen_objs:
                    seen_objs.add(oid)
                    title = (item.get("title") or item.get("description") or item.get("message") or item.get("story") or "Ummuclam reminder").splitlines()[0][:80]
                    objects.append((oid, label, title))
        except Exception as exc:
            print(f"[Engage FB] {label} list error: {exc}")

    print(f"[Engage FB] Found {len(objects)} recent FB objects to inspect.")
    total_seen = 0
    for oid, label, title in objects:
        if len(actions) >= max_replies:
            break
        try:
            cr = requests.get(
                f"{GRAPH_API_BASE}/{oid}/comments",
                params={"fields": "id,message,from,comments{id,from}", "limit": 25, "access_token": page_token},
                timeout=25,
            )
            if not cr.ok:
                print(f"[Engage FB] Skip comments on {oid} ({label}) HTTP {cr.status_code}: {cr.text[:180]}")
                continue
            comments = cr.json().get("data", [])
            total_seen += len(comments)
        except Exception as exc:
            print(f"[Engage FB] Skip {oid}: {exc}")
            continue

        for cm in comments:
            if len(actions) >= max_replies:
                break
            cid = cm.get("id")
            if not cid or cid in replied_set:
                continue
            author_obj = cm.get("from") or {}
            if author_obj.get("id") == page_id:
                continue
            existing_replies = (cm.get("comments") or {}).get("data", [])
            if any((x.get("from") or {}).get("id") == page_id for x in existing_replies):
                replied_set.add(cid)
                continue

            text = (cm.get("message") or "").strip()
            author = author_obj.get("name") or "friend"
            if is_spam(text):
                continue

            reply_text, lang, tone = generate_adaptive_reply(text, author, title, dry_run=dry_run)
            if not dry_run:
                pr = requests.post(
                    f"{GRAPH_API_BASE}/{cid}/comments",
                    data={"message": reply_text, "access_token": page_token},
                    timeout=30,
                )
                if not pr.ok:
                    print(f"[Engage FB] Reply failed on {cid} HTTP {pr.status_code}: {pr.text[:220]}")
                    continue
                state["facebook"].append(cid)
                replied_set.add(cid)

            actions.append(
                {
                    "platform": label,
                    "author": author,
                    "comment": text[:100],
                    "lang": lang,
                    "tone": tone,
                    "reply": reply_text,
                }
            )
    print(f"[Engage FB] Inspected {total_seen} FB comments total; sent {len(actions)} new replies.")
    return actions


def run_dry_run_showcase() -> list[dict]:
    samples = [
        ("instagram_reels", "@fajar_ngopi", "Wih relate parah cuy! Keren bgt animasinya 🔥"),
        ("youtube", "Budi Santoso", "Assalamualaikum kak, masyaallah sangat bermanfaat pengingatnya, jazakallah khair"),
        ("instagram_reels", "@rafi_santuy", "Lanjutin bang, cocok nih buat bahan renungan sambil santuy"),
        ("youtube", "Jordan K.", "bro this hit diff fr no cap, needed this tonight"),
        ("facebook_reels", "Amina R.", "SubhanAllah needed this reminder today"),
    ]
    out = []
    for plat, author, text in samples:
        reply, lang, tone = generate_adaptive_reply(
            text, author, "Too Tired to Pray? Try This 2-Minute Reset", dry_run=True
        )
        out.append(
            {
                "platform": plat,
                "author": author,
                "comment": text,
                "lang": lang,
                "tone": tone,
                "reply": reply,
            }
        )
    return out


def main():
    parser = argparse.ArgumentParser(description="Ummuclam Adaptive Public Comment Auto-Reply")
    parser.add_argument("--max-replies", type=int, default=15, help="Max total replies per run (anti-spam)")
    parser.add_argument("--dry-run", action="store_true", help="Test adaptive multi-language/tone replies on sample comments")
    args = parser.parse_args()

    now_ny = datetime.now(NY_TZ)
    if args.dry_run:
        actions = run_dry_run_showcase()
    else:
        schedule = json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))
        state = load_replied_state()
        yt_acts = engage_youtube_comments(schedule, state, args.max_replies, dry_run=False)
        rem = max(0, args.max_replies - len(yt_acts))
        ig_acts = engage_instagram_comments(schedule, state, rem, dry_run=False) if rem > 0 else []
        rem = max(0, rem - len(ig_acts))
        fb_acts = engage_facebook_comments(state, rem, dry_run=False) if rem > 0 else []
        actions = yt_acts + ig_acts + fb_acts
        if actions:
            save_replied_state(state)

    if not actions:
        print("[Engage] No new public comments to reply to.")
        return

    lines = [
        f"<b>💬 AUTO-REPLY KOMENTAR PUBLIK — @ummuclam</b>",
        f"<i>{now_ny.strftime('%d %b %Y · %H:%M EST')} ({len(actions)} balasan terkirim)</i>",
        "",
    ]
    for a in actions[:8]:
        lines.append(
            f"• <b>{a['author']}</b> (<code>{a['platform']}</code> | {a['lang']}/{a['tone']})\n"
            f"  <i>\"{a['comment']}\"</i>\n"
            f"  ↳ {a['reply']}"
        )
    send_telegram_message("\n".join(lines), dry_run=args.dry_run)


if __name__ == "__main__":
    main()
