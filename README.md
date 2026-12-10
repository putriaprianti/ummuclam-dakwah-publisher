# Ummuclam Auto-Publisher & Growth Monitor (`@ummuclam` — USA Prime Time)

Pipeline otomatis gratis berbasis **GitHub Releases + GitHub Actions + Telegram Bot** untuk channel dakwah **`@ummuclam`**:

1. **Auto-Publish USA Prime Time + Auto First Comment Promo** (`.github/workflows/publish_usa_prime_time.yml`):
   - **YouTube Shorts:** Otomatis mengisi **Judul**, **Deskripsi + Hashtags**, **Tags**, **Thumbnail 9:16**, dan langsung menulis **komentar pertama promosi/CTA** (`pinned_comment`).
   - **Instagram Reels & Feed Post 4:5:** Otomatis mengisi **Caption + CTA + Hashtags** dari URL publik **GitHub Releases**, sekaligus otomatis menulis **komentar pertama promosi** setelah tayang.
   - **Auto-Retry 3x + Lapor Telegram:** Jika upload gagal sementara, otomatis dicoba ulang 3x (`30s -> 90s -> 180s`). Status sukses atau gagal setelah 3 percobaan langsung dikirim ke **Telegram**.
2. **Auto-Reply Komentar Publik Adaptif** (`.github/workflows/engage_comments.yml`):
   - Berjalan otomatis tiap **3 jam** (atau manual 1 klik).
   - Otomatis mendeteksi **bahasa pengomentar** (Inggris, Indonesia, Arab, Melayu, dll.) dan **gaya bahasanya** (*sopan*, *tongkrongan*, *gaul*, *santai*) lalu membalas secara natural & ramah (diperkaya Gemini 2.5 Flash jika `GEMINI_API_KEY` diisi), menyaring spam/link, menghindari balasan ganda (`analytics/replied_comments.json`), dan mengirim rekap ke **Telegram**.
   - *(Catatan resmi API: YouTube Data API v3 & Instagram Graph API tidak menyediakan endpoint resmi untuk klik tombol Like/Heart komentar via bot, sehingga interaksi resmi difokuskan pada balasan komentar adaptif & komentar pertama promosi — izin IG memerlukan scope `instagram_manage_comments`).*
3. **Pantau Akun YT & IG + Pengembangan Konten** (`.github/workflows/monitor_analytics_telegram.yml`):
   - Berjalan otomatis tiap **Senin & Kamis (09:00 EST / 21:00 WIB)** atau manual 1 klik.
   - Memantau **konten paling banyak ditonton** (`Views`, `Likes`, `Comments`, `Saves`, `Shares`, `Watch Time`, `Retention %`).
   - Mendiagnosis **kenapa penonton tidak lama menonton** (retensi rendah di 3 detik awal, penurunan di tengah video, rasio *Save*/*Comment* rendah) beserta perbaikan spesifik.
   - Memberikan **3 ide pengembangan konten lanjutan** dari video paling laris (otomatis diperkaya oleh Gemini jika `GEMINI_API_KEY` diisi).
   - Mencatat **riwayat pertumbuhan** di `analytics/performance_history.json` & `analytics/latest_growth_report.md` lalu mengirim ringkasannya langsung ke **Telegram**.

---

## Jadwal Distribusi Target Prime Time USA

| Platform | Slot Prime Time USA (`America/New_York`) | Waktu Barat USA (`PST`) | Waktu Indonesia (`WIB`) |
|---|---|---|---|
| **Instagram Reels** | Selasa / Kamis / Sabtu — **18:30 EST** | 15:30 PST | Rabu / Jumat / Minggu **06:30 WIB** |
| **YouTube Shorts** | Jumat *Jumu'ah Special* — **09:30 EST** & Selasa/Kamis **18:30 EST** | 06:30 PST / 15:30 PST | Jumat **21:30 WIB** & **06:30 WIB** |
| **Instagram Feed Post 4:5** | Sabtu / Minggu — **11:00 EST** | 08:00 PST | Sabtu / Minggu **23:00 WIB** |

---

## GitHub Secrets yang Perlu Diisi (Sekali Saja)

Masuk ke repository GitHub -> **Settings -> Secrets and variables -> Actions -> New repository secret**:

| Secret Name | Wajib? | Fungsi |
|---|---|---|
| `YT_CLIENT_ID` | Ya (YT) | OAuth 2.0 Client ID (aktifkan **YouTube Data API v3** & **YouTube Analytics API**) |
| `YT_CLIENT_SECRET` | Ya (YT) | OAuth 2.0 Client Secret |
| `YT_REFRESH_TOKEN` | Ya (YT) | Refresh token akun YouTube `@ummuclam` (scope `youtube.upload`, `youtube.force-ssl`, `yt-analytics.readonly`) |
| `IG_USER_ID` | Ya (IG) | ID akun IG Business/Creator `@ummuclam` (terhubung ke Facebook Page) |
| `IG_ACCESS_TOKEN` | Ya (IG) | Long-lived Meta token (izin `instagram_content_publish` & `instagram_manage_insights`) |
| `TELEGRAM_BOT_TOKEN` | Ya (Notif) | Token bot dari `@BotFather` di Telegram |
| `TELEGRAM_CHAT_ID` | Ya (Notif) | Chat ID Telegram Anda (cek lewat `@userinfobot`) |
| `GEMINI_API_KEY` | Opsional | Jika diisi, ide sekuel konten mingguan diperkaya langsung oleh Gemini 2.5 Flash |
