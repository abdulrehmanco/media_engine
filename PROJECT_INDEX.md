# PROJECT_INDEX.md — Media Engine Reference

> Internal map of the codebase. Read this before exploring files. Update when structure changes.

## What it is
A profile-driven, fully-automated pipeline that generates and publishes 9:16 vertical short-form videos (YouTube Shorts). Single operator runs one CLI command → an LLM writes a script → visuals are produced → voiceover is synthesized → subtitles are burned in → MP4 is rendered → optionally uploaded to YouTube.

## STORY MODE (current direction — the pipeline is now scene-based)
The active use case is the **`story` profile**: each run randomly picks a domain from `story_domains` and generates ONE real, complete, well-documented true story as **6 scenes**. Data contract now flows as scenes end-to-end:
- **brain** emits `{title, description, hashtags[], visual_style, scenes:[{narration, visual}...]}` (+ derived `voiceover_text`, `pexels_keywords`, `story_domain`). Anti-repeat via `output/story_history.json`.
- **visuals** (`core/visuals.py`) produces one asset per scene from **real Pexels VIDEO footage** (query → short query → generic cinematic fallbacks) → PIL gradient placeholder as last resort. Returns `[{type:'video'|'image', path}]`. **AI images (Pollinations) were removed** — they looked shaky/low-quality; user rejected them. `scene.visual` is now a SHORT 2-5 word stock query, not a long image prompt.
- **compiler.compile_story** is now **ffmpeg-based** (moviepy AND whisper/torch removed): per-scene edge-tts → ffmpeg encodes each scene one at a time (lanczos scale/crop, CRF 20) → concat (stream copy) → mux voiceover + music. Bounded memory (no explosion), 5-10x faster, higher quality. Subtitles burned via generated `.ass` **only when `subtitles` enabled** (default: on for vertical, off for landscape); word timings come from edge-tts SentenceBoundary split proportionally (no whisper). Uses bundled `imageio_ffmpeg` exe.
- **brain** enforces length: retries with a corrective nudge if total narration < `MIN_WORDS` (145); returns the longest draft if none hit target. Fixes the "83-word thin story" failure.
- **publisher** uploads title + description(+hashtags) + YouTube `tags`.
- Daily scheduler (`run_daily.ps1`) points at `$ProfileKey = "story"`; variety comes from the random domain, not from changing the profile.
Legacy keyword/uniform-split path (`step_b_download_assets`, `compile_video`) is replaced in `main.py` but `compile_video` remains in compiler.py for the old smoke test.

## Stack (as actually implemented)
| Concern | Library | Notes |
|---|---|---|
| LLM | `groq` (model `llama-3.3-70b-versatile`) | **Spec says google-genai/Gemini — spec is stale.** |
| TTS | `edge-tts` | Free Microsoft cloud voices (e.g. `en-US-AndrewNeural`) |
| Subtitle alignment | `whisper-timestamped` (model `tiny`, CPU) | Heavyweight; see review for replacement. |
| Stock video | Pexels Video API (`requests`) | Portrait orientation, 1 clip per keyword |
| Compositing | `moviepy` + `imageio_ffmpeg` | 1080×1920 @ 24fps, libx264/aac |
| Publishing | `google-api-python-client` + OAuth installed-app flow | YouTube Data API v3 |

## Entry point: `main.py`
Two modes, mutually exclusive at CLI layer:

1. **Full pipeline** — `python main.py --profile <key> [--publish] [--privacy public|unlisted|private] [--title ...] [--description ...]`
   Runs Step A → B → C → (optional D).
2. **Upload-only** — `python main.py --upload_file path/to/render.mp4 [--title ...] [--description ...] [--privacy ...]`
   Skips A/B/C, runs only Step D.

Pipeline steps (helpers in `main.py`):
- **Step A** [`step_a_generate_script`](main.py#L54) → `core.brain.ScriptEngine`
- **Step B** [`step_b_download_assets`](main.py#L79) → `core.scraper.MediaScraper`
- **Step C** [`step_c_compile_video`](main.py#L97) → `core.compiler.VideoCompiler`
- **Step D** [`step_d_publish_video`](main.py#L112) → `core.publisher.SocialPublisher` (lazy import)

## Modules

### `core/brain.py` — [ScriptEngine](core/brain.py#L11)
- Builds a giant system prompt (lines 19–133) enforcing: 130–150 word voiceover, "negative-statement" hook, loop closure, 6 Pexels-safe keywords, strict single-line JSON output.
- Calls Groq with `response_format={"type": "json_object"}`, temperature 0.8, up to `MAX_ATTEMPTS=3` retries.
- On `BadRequestError` from Groq's pre-validator, attempts to **recover `failed_generation`** from the error body — clever fallback worth preserving.
- Strips `` ```json `` fences if model leaks them ([_strip_code_fences](core/brain.py#L148)).
- Validates required keys: `title`, `voiceover_text`, `pexels_keywords`.
- Needs env var `GROQ_API_KEY`.

### `core/scraper.py` — [MediaScraper](core/scraper.py#L10)
- For each keyword (sequential), GETs `https://api.pexels.com/v1/videos/search?orientation=portrait&per_page=1`.
- Picks highest-resolution portrait file ([_pick_best_file](core/scraper.py#L39)).
- Streams to `assets/raw_clips/clip_<index>.mp4`.
- **Skips silently on no-result / HTTP error** — keyword count → file count is not guaranteed equal.
- Needs env var `PEXELS_API_KEY`.

### `core/compiler.py` — [VideoCompiler](core/compiler.py#L23)
- Synthesizes voiceover via `edge_tts.Communicate` (async, wrapped in `asyncio.run`).
- Loads voiceover, decodes to 16kHz mono PCM via bundled ffmpeg pipe ([_load_audio_for_whisper](core/compiler.py#L124)).
- Transcribes with whisper-timestamped → word-level timings → builds one `TextClip` per word.
- Per-scene split is **uniform**: `segment_duration = audio_duration / len(asset_paths)` — does not align to keyword arc.
- Normalizes each clip to 1080×1920 by scale-max + center-crop.
- Optionally mixes background music from `assets/audio/music/` at volume 0.12 (currently empty).
- Renders to `output/<profile_name>_render.mp4`. Deletes intermediate voiceover MP3 in `finally`.
- Fonts: hardcoded Windows-first candidate list (`impact.ttf`, `arialbd.ttf`, then mac/linux Impact fallbacks). Subtitle style: yellow, black stroke 4, font size 90, label method, centered.

### `core/publisher.py` — [SocialPublisher](core/publisher.py#L13)
- OAuth Installed-App flow → caches token to `token.json`.
- Auto-refreshes expired tokens via refresh_token; falls back to browser consent if refresh fails.
- Uploads with resumable `MediaFileUpload`; reports per-chunk progress.
- Appends `#shorts` to description if not present.
- Category 22 (People & Blogs) by default. `selfDeclaredMadeForKids=False`.
- Title is truncated to 100 chars.

## Configuration: `config.json`
Schema is implicit. Each profile (under `profiles`) should have:
```
channel_name, niche, content_style, system_prompt_extension,
voice_engine, font_color, pexels_search_overrides
```
**Current profiles:** `finance_reels`, `space_shorts`, `gaza_humanitarian_crisis` (incomplete — missing `channel_name`, `content_style`, `font_color`, `pexels_search_overrides`), `war_history`, `geography_secrets`.

**`pexels_search_overrides` is defined but never read by any module.** Dead config.

## Filesystem layout
```
media_engine/
├── main.py                    # orchestrator
├── config.json                # profiles
├── client_secrets.json        # OAuth desktop client (SECRET — in repo root)
├── token.json                 # cached OAuth token (SECRET — in repo root)
├── project_spec.md            # STALE — claims Gemini, code uses Groq
├── core/
│   ├── __init__.py            # empty
│   ├── brain.py               # Groq → script JSON
│   ├── scraper.py             # Pexels → MP4 per keyword
│   ├── compiler.py            # TTS + whisper + moviepy → final MP4
│   └── publisher.py           # OAuth → YouTube Shorts upload
├── assets/
│   ├── raw_clips/             # downloaded Pexels clips, overwritten each run
│   └── audio/music/           # background music bed (currently empty)
└── output/
    ├── *_render.mp4           # final renders
    └── _work/                 # intermediate voiceover mp3 (cleaned each run)
```

## Daily automation (Windows Task Scheduler, $0)
- `run_daily.ps1` — runs `main.py --profile <fixed> --publish` once; edit `$ProfileKey`/`$Privacy` at top; logs to `output/logs/run_<ts>.log`. Calls `venv\Scripts\python.exe` (venv is `venv/`, not `.venv/`).
- `register_scheduler.ps1` — `Register-ScheduledTask` daily at `-At "HH:mm"`; task name `MediaEngine-DailyShort`; runs only when logged on (so OAuth browser can appear), `-StartWhenAvailable`.
- See `SCHEDULER_SETUP.md`. **Gotcha:** if Google OAuth consent screen is in "Testing", the `token.json` refresh token dies after 7 days → must Publish the app to Production.

## Required environment variables
- `GROQ_API_KEY` — for brain
- `PEXELS_API_KEY` — for scraper

## Known divergences / gotchas (verify before acting)
1. `project_spec.md` lists `google-genai` + Gemini; code uses Groq.
2. `pexels_search_overrides` in config is never consumed.
3. `gaza_humanitarian_crisis` profile lacks `channel_name`, `content_style`, `font_color` — relies on `.get(..., '-')` defaults; compiler will fall through `_resolve_profile_name` slug fallback.
4. Compiler timing distributes scenes evenly; if scraper skips a keyword (HTTP error or zero results), all subsequent scene/voiceover alignment slides.
5. `client_secrets.json` + `token.json` sit in repo root with no `.gitignore` (not currently a git repo).
6. No `requirements.txt` / `pyproject.toml` — dependency set must be inferred from imports.

## Smoke tests
Each module has a `if __name__ == "__main__"` block:
- `python -m core.brain [profile_key]` — generate one script, print word/keyword counts.
- `python -m core.scraper` — download 6 fixed test keywords.
- `python -m core.compiler` — render with 6 synthetic color clips (no Pexels).
- `python -m core.publisher <video> <title> <desc> [privacy]` — upload-only.
