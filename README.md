# Media Engine

A profile-driven, automated video pipeline that researches, scripts, narrates, renders, and optionally publishes both **9:16 vertical YouTube Shorts** and **16:9 landscape long-form videos** from a single CLI command.

## How It Works

Each run executes a four-stage pipeline orchestrated by [`main.py`](main.py):

1. **Step A — Brain (`core/brain.py`, `core/research.py`, `core/llm.py`)**
   - Picks a topic/domain from the selected profile in [`config.json`](config.json) (tracking covered topics in `output/story_history.json` to avoid repeats).
   - Grounds facts via the keyless Wikipedia API (`core/research.py`).
   - Generates a structured multi-scene script (`title`, `description`, `hashtags`, `scenes` with `narration` and stock `visual` queries) using **Gemini** (`gemini-flash-latest`) as primary with automatic fallback to **Groq** (`llama-3.3-70b-versatile`).

2. **Step B — Visuals (`core/visuals.py`)**
   - Downloads orientation-matched stock video footage per scene from **Pexels** and **Pixabay** (falling back to generic cinematic queries or generated gradient images if no clip is found).

3. **Step C — Compiler (`core/compiler.py`)**
   - Synthesizes per-scene voiceovers with `edge-tts`.
   - Encodes each scene individually using `ffmpeg` (via `imageio-ffmpeg`), concatenates scenes, mixes background music from [`assets/audio/music/`](assets/audio/music), and optionally burns `.ass` captions (enabled by default for vertical Shorts, disabled for landscape unless configured).
   - Outputs the finished video to `output/<profile>_render.mp4`.

4. **Step D — Publisher (`core/publisher.py`, optional)**
   - Uploads the rendered video to YouTube via the **YouTube Data API v3** using OAuth 2.0 (`client_secrets.json` → `token.json`).

---

## Project Structure

```text
media_engine/
├── main.py                    # CLI orchestrator (full pipeline & upload-only mode)
├── config.json                # Channel profiles, voices, orientations, and story domains
├── requirements.txt           # Python dependencies
├── core/
│   ├── brain.py               # Multi-stage story & scene script generator
│   ├── llm.py                 # Gemini primary + Groq fallback LLM client
│   ├── research.py            # Keyless Wikipedia factual grounding
│   ├── visuals.py             # Pexels / Pixabay per-scene stock video fetcher
│   ├── compiler.py            # edge-tts + ffmpeg scene renderer & subtitle burner
│   └── publisher.py           # YouTube Data API v3 OAuth uploader
├── assets/
│   └── audio/music/           # Royalty-free background music tracks
├── run_daily.ps1              # Daily runner script for Windows Task Scheduler
├── register_scheduler.ps1     # One-time Task Scheduler registration script
├── SCHEDULER_SETUP.md         # Windows Task Scheduler guide
└── COLAB_SETUP.md             # Guide for running renders on Google Colab
```

---

## Prerequisites

- **Python 3.11+**
- **API Keys** (free tiers work):
  - At least one LLM key: **Google Gemini** (`GEMINI_API_KEY` or `GEMINI_KEY`) and/or **Groq** (`GROQ_API_KEY`). Setting both enables automatic fallback if Gemini hits quota limits.
  - Stock video keys: **Pexels** (`PEXELS_API_KEY`) and/or **Pixabay** (`PIXABAY_API_KEY`). *(Optional: without either key, the renderer falls back to gradient placeholder frames.)*
- **YouTube OAuth Credentials** *(only required if using `--publish` or `--upload_file`)*:
  - A Google Cloud project with the **YouTube Data API v3** enabled and an **OAuth 2.0 Desktop App** client downloaded as `client_secrets.json`.

---

## Setup

### 1. Clone the repository

```powershell
git clone git@github.com:abdulrehmanco/media_engine.git
cd media_engine
```

### 2. Create a virtual environment and install dependencies

> **Note:** Keep the folder name as `venv` if you plan to use the Windows Task Scheduler scripts (`run_daily.ps1` expects `venv\Scripts\python.exe`).

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 3. Configure environment variables (`.env`)

Create a `.env` file in the project root (already ignored by `.gitignore`):

```env
GEMINI_API_KEY=your_gemini_api_key
GROQ_API_KEY=your_groq_api_key
PEXELS_API_KEY=your_pexels_api_key
PIXABAY_API_KEY=your_pixabay_api_key

# Optional: free AI image generation via Cloudflare Workers AI
CLOUDFLARE_ACCOUNT_ID=your_cloudflare_account_id
CLOUDFLARE_API_TOKEN=your_cloudflare_api_token
```

### 4. (Optional) Configure YouTube Publishing

1. In [Google Cloud Console](https://console.cloud.google.com/), create or select a project and enable **YouTube Data API v3**.
2. Configure the **OAuth consent screen** and click **Publish App** (move from *Testing* to *Production* so refresh tokens do not expire every 7 days).
3. Under **Credentials → Create Credentials → OAuth client ID**, choose **Desktop app**, download the JSON file, and save it in the project root as `client_secrets.json`.
4. On your first upload run (`--publish` or `--upload_file`), a browser window will open for OAuth consent and save your cached token to `token.json`.

> **Security:** `.env`, `client_secrets.json`, and `token.json` are listed in `.gitignore` so secrets are never committed.

---

## Usage

### Generate and render locally (no upload)

```powershell
# 9:16 vertical Short (default stock-video story profile)
python main.py --profile story

# 9:16 AI-generated anime Short (auto-generates images via Cloudflare Workers AI)
python main.py --profile anime_shorts

# 9:16 AI-generated cartoon Short using your own pre-made images folder
python main.py --profile cartoon_shorts --images_dir path/to/images

# Generate script + scene image prompts only, then render later with custom images
python main.py --profile anime_shorts --script_only
python main.py --profile anime_shorts --script_file output/anime_shorts_script.json --images_dir path/to/images

# 16:9 landscape long-form video (~4 minutes)
python main.py --profile story_long
```

Rendered videos are saved to `output/<profile>_render.mp4`.

### Generate, render, and upload to YouTube

```powershell
python main.py --profile story --publish --privacy private
```

Supported `--privacy` values: `public` (default), `unlisted`, `private`.

You can also override metadata with `--title "..."` and `--description "..."`.

### Upload an existing MP4 only

```powershell
python main.py --upload_file output/story_render.mp4 --title "My Video Title" --privacy unlisted
```

---

## Profiles (`config.json`)

Profiles in [`config.json`](config.json) control the niche, narration tone, voice, aspect ratio, length, and subtitles. Included profiles:

- `story` — 9:16 Shorts telling real historical/true stories from `story_domains`
- `story_long` — 16:9 landscape documentary stories (`target_minutes: 4`, subtitles disabled)
- `anime_shorts` — 9:16 AI-generated anime stories (`visual_mode: "ai_image"`, Ken Burns motion)
- `cartoon_shorts` — 9:16 AI-generated 2D cartoon stories (`visual_mode: "ai_image"`, Ken Burns motion)
- `finance_reels`, `space_shorts`, `war_history`, `geography_secrets`, `gaza_humanitarian_crisis`

Common profile fields:
- `channel_name`, `niche`, `content_style`, `system_prompt_extension`
- `voice_engine` — any Microsoft Edge TTS voice (e.g. `en-GB-RyanNeural`, `en-US-AndrewNeural`)
- `visual_mode` — `"stock_video"` (default), `"ai_image"`, or `"local_images"`
- `art_style` — style prompt applied to AI image generation (e.g. anime, 2D cartoon)
- `fact_grounded` — `true` (default, Wikipedia-grounded) or `false` (original stories)
- `orientation` — `"portrait"` (1080×1920, default) or `"landscape"` (1920×1080)
- `target_minutes` — target duration for long-form stories (omit for Shorts)
- `subtitles` — `true` or `false` (defaults to `true` for portrait, `false` for landscape)
- `story_domains` — list of domains randomly sampled per run

---

## Automation & Cloud Rendering

- **Daily Autopilot (Windows Task Scheduler):** See [`SCHEDULER_SETUP.md`](SCHEDULER_SETUP.md) for running a daily Short automatically via [`run_daily.ps1`](run_daily.ps1) and [`register_scheduler.ps1`](register_scheduler.ps1).
- **Google Colab (Free Cloud Render):** See [`COLAB_SETUP.md`](COLAB_SETUP.md) to offload CPU-heavy renders to Google Colab.

---

## Module Smoke Tests

Individual modules can be tested directly:

```powershell
python -m core.research
python -m core.brain story
python -m core.visuals
```
