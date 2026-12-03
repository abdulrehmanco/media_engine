# Running the Media Engine on Google Colab (free)

Colab gives ~12 GB RAM + a stronger CPU (and an optional free GPU), so the render
won't hang your PC. You run the SAME pipeline there and it uploads to YouTube.
checking
---

## ONE-TIME PREP (on your PC)

### 1. Publish your Google OAuth app to Production
Colab is headless (no browser), so uploads rely on the refresh token in
`token.json`. In **Google Cloud Console → APIs & Services → OAuth consent screen →
Publish App**. Without this the token dies after 7 days and cloud uploads fail.

### 2. Make a zip of the project (excludes the huge Windows venv)
Run this in PowerShell (skips the venv AND the heavy downloaded `raw_clips`,
keeping `raw_clips` as an empty folder):
```powershell
$src   = "c:\Users\ARRae\Downloads\media_engine"
$stage = Join-Path $env:TEMP "media_engine_stage"
$out   = "$env:USERPROFILE\Downloads\media_engine.zip"

if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
robocopy $src $stage /E /XD "$src\venv" "$src\output" "$src\assets\raw_clips" __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
New-Item -ItemType Directory -Force (Join-Path $stage "assets\raw_clips") | Out-Null
New-Item -ItemType File -Force (Join-Path $stage "assets\raw_clips\.keep") | Out-Null

if (Test-Path $out) { Remove-Item $out }
Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $out
Remove-Item $stage -Recurse -Force
"{0:N1} MB -> {1}" -f ((Get-Item $out).Length / 1MB), $out
```
This includes your `.env`, `client_secrets.json`, and `token.json` so uploads work,
but leaves out the bulky raw clips.

### 3. Upload the zip to Google Drive
Go to [drive.google.com](https://drive.google.com) → drag **`media_engine.zip`**
into **My Drive** (the root). That's it.

---

## EACH COLAB SESSION

Open a new notebook at [colab.research.google.com](https://colab.research.google.com).
(Optional: Runtime → Change runtime type → **T4 GPU** to speed up transcription.)
Paste these cells and run them in order.

### Cell 1 — mount Drive and unzip the project
```python
from google.colab import drive
drive.mount('/content/drive')
!rm -rf /content/media_engine && mkdir -p /content/media_engine
!unzip -q "/content/drive/MyDrive/media_engine.zip" -d /content/media_engine
%cd /content/media_engine
!ls        # you should see main.py, core/, config.json
```

### Cell 2 — install system fonts (for captions) and Python deps
```python
!apt-get -qq install -y fonts-dejavu-core fonts-liberation > /dev/null
!pip -q install --upgrade edge-tts imageio-ffmpeg groq google-genai python-dotenv requests pillow
print("deps ready")
```
(Note: the renderer is now ffmpeg-based — no moviepy, no whisper/torch — so setup
is much faster than before.)

### Cell 3 — TEST first: generate + render, NO upload
```python
!python main.py --profile story_long
```
Watch for `output/story_long_render.mp4`. This proves it renders without hanging.

### Cell 4 — preview the result in the notebook
```python
from IPython.display import Video
Video("output/story_long_render.mp4", embed=True, width=420)
```
Or download it:
```python
from google.colab import files
files.download("output/story_long_render.mp4")
```

### Cell 5 — when it looks good: generate + render + UPLOAD (private first)
```python
!python main.py --profile story_long --publish --privacy private
```
Change `private` → `public` when you're ready to go live. Check it in YouTube Studio.

---

## Notes & troubleshooting
- **Sessions are temporary.** Deps reinstall each session (~2 min). Your zip stays
  in Drive; the rendered file lives in `/content` and is lost when the session ends
  — download or upload it before closing.
- **Token refresh:** the rotated token during a Colab run isn't saved back to your
  zip, but that's fine — the original refresh token keeps working next time (as long
  as the app is Published, per step 1).
- **If a run still runs out of RAM:** lower `target_minutes` in the `story_long`
  profile (e.g. 3), or tell me and we'll apply the per-scene "hybrid" render.
- **Shorts still work too:** `!python main.py --profile story --publish --privacy private`.
- **To update the code later:** re-zip (step 2) and re-upload to Drive (step 3),
  overwriting the old zip.
