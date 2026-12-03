import os
import random
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote_plus

import requests
from PIL import Image


class VisualEngine:
    """
    Per-scene visual source using REAL stock video footage, orientation-aware.

    Per scene, tries in order:
      1. Pexels portrait/landscape VIDEO matching the scene query
      2. Pixabay VIDEO (second free source, more variety for long videos)
      3. Pexels/Pixabay for a generic cinematic fallback query
      4. A generated gradient image (last resort so a beat is never blank)

    Output: list of {"type": "video"|"image", "path": str} aligned 1:1 to scenes.
    """

    PEXELS_VIDEO_ENDPOINT = "https://api.pexels.com/videos/search"
    PIXABAY_VIDEO_ENDPOINT = "https://pixabay.com/api/videos/"
    REQUEST_TIMEOUT = 30
    DOWNLOAD_CHUNK = 1024 * 256
    PER_PAGE = 10

    MIN_GOOD_HEIGHT = 700
    MAX_GOOD_HEIGHT = 2200

    GENERIC_FALLBACKS = [
        "cinematic dark atmospheric background",
        "dramatic storm clouds sky",
        "abstract slow motion light",
    ]

    def __init__(self, output_dir: str = "assets/raw_clips", orientation: str = "portrait") -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.orientation = "landscape" if str(orientation).lower() in (
            "landscape", "horizontal", "16:9", "wide"
        ) else "portrait"
        if self.orientation == "landscape":
            self.tw, self.th = 1920, 1080
        else:
            self.tw, self.th = 1080, 1920

        pexels = os.environ.get("PEXELS_API_KEY")
        self._pexels_headers = {"Authorization": pexels} if pexels else None
        self._pixabay_key = os.environ.get("PIXABAY_API_KEY")
        if not self._pexels_headers and not self._pixabay_key:
            print("[visuals] WARN no PEXELS/PIXABAY key - placeholders only.")

    # ------------------------------------------------------------------ Pexels
    def _pexels_search(self, query: str) -> List[dict]:
        if not self._pexels_headers:
            return []
        url = (
            f"{self.PEXELS_VIDEO_ENDPOINT}?query={quote_plus(query)}"
            f"&orientation={self.orientation}&per_page={self.PER_PAGE}"
        )
        r = requests.get(url, headers=self._pexels_headers, timeout=self.REQUEST_TIMEOUT)
        r.raise_for_status()
        return r.json().get("videos") or []

    def _pexels_pick(self, video: dict) -> Optional[str]:
        files = [
            f for f in (video.get("video_files") or [])
            if f.get("link") and isinstance(f.get("width"), int)
            and isinstance(f.get("height"), int)
        ]
        if not files:
            return None
        want_landscape = self.orientation == "landscape"
        oriented = [f for f in files if (f["width"] > f["height"]) == want_landscape]
        candidates = oriented or files

        def score(f: dict):
            h = int(f["height"])
            # Prefer the smallest file that still meets target height (crisp, no
            # upscaling, no needless 4K); otherwise the largest available.
            if h >= self.th:
                return (0, h)
            return (1, -h)

        candidates.sort(key=score)
        return candidates[0]["link"]

    # ------------------------------------------------------------------ Pixabay
    def _pixabay_pick(self, query: str) -> Optional[str]:
        if not self._pixabay_key:
            return None
        params = {
            "key": self._pixabay_key,
            "q": query,
            "per_page": 10,
            "safesearch": "true",
        }
        try:
            r = requests.get(self.PIXABAY_VIDEO_ENDPOINT, params=params,
                             timeout=self.REQUEST_TIMEOUT)
            r.raise_for_status()
        except requests.RequestException as e:
            print(f"[visuals]   pixabay error for '{query}': {e}")
            return None
        want_landscape = self.orientation == "landscape"
        for hit in r.json().get("hits", []):
            vids = hit.get("videos") or {}
            for size in ("large", "medium", "small"):
                v = vids.get(size) or {}
                url = v.get("url")
                w, h = v.get("width") or 0, v.get("height") or 0
                if url and (w == 0 or h == 0 or (w > h) == want_landscape):
                    return url
        return None

    # ------------------------------------------------------------------ download
    def _download(self, url: str, dest: Path, headers: Optional[dict] = None) -> None:
        with requests.get(url, headers=headers, stream=True,
                          timeout=self.REQUEST_TIMEOUT) as resp:
            resp.raise_for_status()
            with dest.open("wb") as out:
                for chunk in resp.iter_content(chunk_size=self.DOWNLOAD_CHUNK):
                    if chunk:
                        out.write(chunk)

    def _fetch_video(self, queries: List[str], dest: Path) -> bool:
        for q in queries:
            q = (q or "").strip()
            if not q:
                continue
            # Pexels
            try:
                for video in self._pexels_search(q):
                    link = self._pexels_pick(video)
                    if link:
                        self._download(link, dest, headers=self._pexels_headers)
                        print(f"[visuals]   -> pexels via '{q}'")
                        return True
            except requests.RequestException as e:
                print(f"[visuals]   pexels error for '{q}': {e}")
            # Pixabay
            link = self._pixabay_pick(q)
            if link:
                try:
                    self._download(link, dest)
                    print(f"[visuals]   -> pixabay via '{q}'")
                    return True
                except requests.RequestException as e:
                    print(f"[visuals]   pixabay download error: {e}")
        return False

    # ------------------------------------------------------------------ placeholder
    def _placeholder(self, dest: Path, seed: int) -> str:
        rng = random.Random(seed)
        top = (rng.randint(10, 55), rng.randint(10, 55), rng.randint(20, 75))
        bottom = (rng.randint(0, 18), rng.randint(0, 18), rng.randint(0, 28))
        img = Image.new("RGB", (self.tw, self.th))
        px = img.load()
        for y in range(self.th):
            t = y / self.th
            r = int(top[0] * (1 - t) + bottom[0] * t)
            g = int(top[1] * (1 - t) + bottom[1] * t)
            b = int(top[2] * (1 - t) + bottom[2] * t)
            for x in range(self.tw):
                px[x, y] = (r, g, b)
        img.save(dest)
        return str(dest)

    # ------------------------------------------------------------------ public
    def generate_assets(self, scenes: List[dict], visual_style: str = "") -> List[dict]:
        assets: List[dict] = []
        total = len(scenes)
        for i, scene in enumerate(scenes):
            query = str(scene.get("visual", "")).strip()
            short = " ".join(query.split()[:4])
            print(f"[visuals] Scene {i + 1}/{total}: '{query[:70]}'")

            dest = self.output_dir / f"scene_{i}.mp4"
            queries = [query, short] + self.GENERIC_FALLBACKS
            if self._fetch_video(queries, dest):
                assets.append({"type": "video", "path": str(dest)})
                continue

            print("[visuals]   -> no stock video; using gradient placeholder.")
            png = self.output_dir / f"scene_{i}.png"
            assets.append({"type": "image", "path": self._placeholder(png, seed=i * 7 + 1)})

        videos = sum(1 for a in assets if a["type"] == "video")
        print(f"[visuals] Produced {len(assets)} asset(s) ({videos} real footage).")
        return assets


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    demo = [{"visual": "vintage world war archival footage"},
            {"visual": "old medieval castle fog"}]
    engine = VisualEngine(output_dir="assets/raw_clips/_smoketest", orientation="landscape")
    for a in engine.generate_assets(demo):
        print(f"  {a['type']:5} -> {a['path']}")
    import shutil
    shutil.rmtree("assets/raw_clips/_smoketest", ignore_errors=True)
