# Living Room TV Discovery & Control

A local, ad-free TV discovery and control web app built to run 24/7 on an M4 Mac mini and be controlled over home Wi-Fi from an older iPad mini (iOS 9–12 Safari) and iPhone.

## Features
- **Zero-ADB Google TV Control:** Uses `androidtvremote2` with automatic mDNS discovery (`_androidtvremote2._tcp.local.`), persistent async connection + exponential backoff, and HDMI-CEC wake-delay support for Samsung TV + Sonos Arc.
- **Strict Subscription Filtering:** Filters TMDB search & browse results exclusively to your 5 US subscriptions (Netflix, Prime Video, Paramount+, Disney+, Hulu) and hides rent/buy listings.
- **Lazy Deep-Link Resolution:** Resolves exact title links on click via RapidAPI (Movie of the Night) with automatic JustWatch fallback and safe app-home fallback.
- **Old-Safari Compatible UI:** Plain HTML, margin-based responsive CSS (no `gap` or `display: grid`), and strict ES5 JavaScript (`XMLHttpRequest`, no ES6+ syntax).

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your TMDB_API_KEY (and optional RAPIDAPI_KEY)
python pair.py
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

## 24/7 Auto-Start on Boot (`launchd`)

1. Place the project folder outside `~/Desktop` / `~/Documents` (e.g. `~/tv-control`) so macOS `launchd` has permission to read `.venv`.
2. Replace `/path/to/TV` in `com.livingroom.tvcontrol.plist` with your actual folder path.
3. Load the agent:

```bash
cp com.livingroom.tvcontrol.plist ~/Library/LaunchAgents/
launchctl load -w ~/Library/LaunchAgents/com.livingroom.tvcontrol.plist
```

---

### One-Time Setup Checklist

1. **Get a Free TMDB API Key (~2 minutes — required):**
   - Sign up at `https://www.themoviedb.org/signup` and verify your email.
   - Go to **Profile icon → Settings → API → Request an API Key → Developer**.
   - Accept terms and fill in personal details (e.g., App Name: `Living Room TV`, URL: `http://localhost`, Summary: `Personal home TV controller`).
   - Copy **API Key (v3 auth)** and put it in `.env` as `TMDB_API_KEY=...`.

2. **Get a Free RapidAPI Key for Movie of the Night (~2 minutes — recommended for official deep links):**
   - Sign up at `https://rapidapi.com` (free account).
   - Search **"Streaming Availability API"** by *Movie of the Night*.
   - Click **Subscribe to Test** → select the **$0.00/mo Basic** plan (no credit card required).
   - On the **Endpoints** tab, copy the value of **`X-RapidAPI-Key`** from the example code headers and put it in `.env` as `RAPIDAPI_KEY=...`.
   - *(Note: Even if left blank or if quota runs out, the app automatically falls back to JustWatch with zero keys.)*

3. **Pair with Your Google TV Streamer (~15 seconds — no TV settings to change):**
   - Make sure your TV is on and on the same home network as the Mac mini.
   - Copy `.env.example` to `.env`, add your keys, activate the Python venv, and run:
     `python pair.py`
   - It will auto-discover your Google TV Streamer on Wi-Fi (if not found, grab its IP from TV *Settings → Network & Internet → Wi-Fi* and add `GOOGLE_TV_IP=...` to `.env`).
   - Enter the **6-character code** displayed on your Samsung TV screen. Certificates are saved permanently in `data/`.

4. **Start the 24/7 Server & Add to iPad Mini + iPhone:**
   - Start the server (`uvicorn app.main:app --host 0.0.0.0 --port 8080`) or install the included `launchd` `.plist` so it runs automatically every time the Mac mini boots.
   - Note the printed Bonjour URL (e.g., `http://<mac-mini-name>.local:8080`)—no static IP needed!
   - On your **iPad mini** and **iPhone** (on home Wi-Fi), open that URL in **Safari** → tap **Share → Add to Home Screen**.
   - *(Optional on iPad mini: enable **Settings → Accessibility → Guided Access** to keep it locked on the app on your coffee table.)*
   - *(Optional remote access: works over Tailscale too via `http://<mac-mini-tailscale-ip>:8080`.)*
