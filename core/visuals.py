import base64
import os
import random
import re
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote_plus

import requests
from PIL import Image


class VisualEngine:
    """
    Per-scene visual source, orientation-aware.

    Supports three modes:
      - 'stock_video': Pexels -> Pixabay stock video -> gradient placeholder.
      - 'ai_image'   : local images_dir (if supplied) -> Cloudflare Workers AI
                       (free tier) -> Pixabay illustration -> gradient placeholder.
      - 'local_images': local images_dir -> Cloudflare Workers AI (if keys set)
                        -> gradient placeholder.

    Output: list of {"type": "video"|"image", "path": str} aligned 1:1 to scenes.
    """

    PEXELS_VIDEO_ENDPOINT = "https://api.pexels.com/videos/search"
    PIXABAY_VIDEO_ENDPOINT = "https://pixabay.com/api/videos/"
    PIXABAY_IMAGE_ENDPOINT = "https://pixabay.com/api/"
    DEFAULT_CF_IMAGE_MODEL = "@cf/leonardo/phoenix-1.0"
    FALLBACK_CF_IMAGE_MODEL = "@cf/black-forest-labs/flux-1-schnell"
    IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
    REQUEST_TIMEOUT = 60
    DOWNLOAD_CHUNK = 1024 * 256
    PER_PAGE = 10

    MIN_GOOD_HEIGHT = 700
    MAX_GOOD_HEIGHT = 2200

    GENERIC_FALLBACKS = [
        "cinematic dark atmospheric background",
        "dramatic storm clouds sky",
        "abstract slow motion light",
    ]

    def __init__(
        self,
        output_dir: str = "assets/raw_clips",
        orientation: str = "portrait",
        visual_mode: str = "stock_video",
        art_style: str = "",
        image_model: str = "",
        images_dir: Optional[str] = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.orientation = "landscape" if str(orientation).lower() in (
            "landscape", "horizontal", "16:9", "wide"
        ) else "portrait"
        if self.orientation == "landscape":
            self.tw, self.th = 1920, 1080
        else:
            self.tw, self.th = 1080, 1920

        self.visual_mode = str(visual_mode or "stock_video").strip().lower()
        if images_dir and self.visual_mode == "stock_video":
            self.visual_mode = "local_images"
        self.art_style = str(art_style or "").strip()
        self.images_dir = Path(images_dir) if images_dir else None

        pexels = os.environ.get("PEXELS_API_KEY")
        self._pexels_headers = {"Authorization": pexels} if pexels else None
        self._pixabay_key = os.environ.get("PIXABAY_API_KEY")
        self._cf_account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        self._cf_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
        self._cf_model = (
            str(image_model or "").strip()
            or os.environ.get("CLOUDFLARE_IMAGE_MODEL", "").strip()
            or self.DEFAULT_CF_IMAGE_MODEL
        )

        if self.visual_mode in ("ai_image", "local_images", "image", "images"):
            if not self._cf_account or not self._cf_token:
                if not self.images_dir:
                    print(
                        "[visuals] WARN no CLOUDFLARE_ACCOUNT_ID/CLOUDFLARE_API_TOKEN "
                        "and no --images_dir; will fall back to Pixabay/placeholders."
                    )
        elif not self._pexels_headers and not self._pixabay_key:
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

    # ------------------------------------------------------------------ local + AI images
    @staticmethod
    def _natural_key(path: Path):
        parts = re.split(r"(\d+)", path.name.lower())
        return [int(p) if p.isdigit() else p for p in parts]

    def _discover_local_images(self) -> List[Path]:
        if not self.images_dir or not self.images_dir.is_dir():
            return []
        files = [
            p for p in self.images_dir.iterdir()
            if p.is_file() and p.suffix.lower() in self.IMAGE_EXTS
        ]
        files.sort(key=self._natural_key)
        return files

    def _pick_local_image(self, index: int, local_files: List[Path]) -> Optional[Path]:
        if self.images_dir and self.images_dir.is_dir():
            for ext in (".png", ".jpg", ".jpeg", ".webp"):
                exact = self.images_dir / f"scene_{index}{ext}"
                if exact.is_file():
                    return exact
        if index < len(local_files):
            return local_files[index]
        return None

    def _build_image_prompt(self, scene_prompt: str, visual_style: str, character_guide: str) -> str:
        # Put the literal scene action/subject FIRST so diffusion models focus on
        # what is actually narrated, followed by art style and optional character tag.
        framing = (
            "vertical portrait 9:16 framing"
            if self.orientation == "portrait"
            else "cinematic widescreen 16:9 framing"
        )
        parts = [
            scene_prompt,
            self.art_style or visual_style,
            character_guide,
            f"{framing}, crisp illustration, clean artwork",
        ]
        joined = ", ".join(p.strip().rstrip(",") for p in parts if p and p.strip())
        return joined[:2000]

    def _cf_payload(self, model: str, prompt: str) -> dict:
        m = model.lower()
        w, h = (720, 1280) if self.orientation == "portrait" else (1280, 720)
        neg = (
            "text, words, letters, watermark, signature, speech bubble, "
            "question mark, split screen, collage, blurry, deformed, ugly, low quality"
        )
        if "phoenix" in m:
            return {
                "prompt": prompt,
                "negative_prompt": neg,
                "width": w,
                "height": h,
                "num_steps": 20,
                "guidance": 5.0,
            }
        if "lucid" in m:
            return {
                "prompt": prompt,
                "width": w,
                "height": h,
                "num_steps": 20,
                "guidance": 4.5,
            }
        if "flux" in m:
            return {"prompt": prompt, "steps": 4}
        return {"prompt": prompt, "negative_prompt": neg}

    _UNSAFE_WORDS = re.compile(
        r"\b(naked|nude|blood|bleeding|gore|corpse|corpses|dead body|dead bodies|"
        r"bodies|injury|injuries|wound|wounds|broken ribs|fracture|fractures|"
        r"skull|kill|killing|murder|suicide|autopsy)\b",
        re.IGNORECASE,
    )
    _CAMERA_PREFIX = re.compile(
        r"^(?:extreme\s+)?(?:close-up|wide shot|wide view|medium shot|medium view|"
        r"overhead view|low-angle|high-angle|over-the-shoulder|dynamic)\s+(?:of\s+)?",
        re.IGNORECASE,
    )

    @classmethod
    def _sanitize_prompt(cls, prompt: str) -> str:
        cleaned = cls._UNSAFE_WORDS.sub("dramatic shadow", prompt)
        return re.sub(r"\s{2,}", " ", cleaned).strip()

    @classmethod
    def _clean_search_query(cls, prompt: str) -> str:
        q = cls._CAMERA_PREFIX.sub("", prompt.strip())
        q = cls._UNSAFE_WORDS.sub("", q)
        words = [w.strip(",.;:") for w in q.split() if len(w.strip(",.;:")) > 2]
        return " ".join(words[:4]) or "cinematic landscape"

    def _generate_cloudflare_image(self, prompt: str, dest_stem: Path) -> Optional[Path]:
        if not self._cf_account or not self._cf_token:
            return None

        models = [self._cf_model]
        if self.FALLBACK_CF_IMAGE_MODEL not in models:
            models.append(self.FALLBACK_CF_IMAGE_MODEL)

        headers = {
            "Authorization": f"Bearer {self._cf_token}",
            "Content-Type": "application/json",
        }
        prompts_to_try = [prompt]
        sanitized = self._sanitize_prompt(prompt)
        if sanitized != prompt:
            prompts_to_try.append(sanitized)

        for cur_prompt in prompts_to_try:
            for model in models:
                url = (
                    f"https://api.cloudflare.com/client/v4/accounts/"
                    f"{self._cf_account}/ai/run/{model}"
                )
                payload = self._cf_payload(model, cur_prompt)
                try:
                    resp = requests.post(
                        url, headers=headers, json=payload, timeout=self.REQUEST_TIMEOUT
                    )
                    resp.raise_for_status()
                except requests.RequestException as e:
                    detail = ""
                    if getattr(e, "response", None) is not None:
                        detail = f" ({e.response.text[:200]})"
                    print(f"[visuals]   cloudflare ({model.split('/')[-1]}) error: {e}{detail}")
                    continue

                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "application/json" in ctype:
                    try:
                        b64 = resp.json().get("result", {}).get("image")
                    except ValueError:
                        b64 = None
                    if not b64:
                        print(f"[visuals]   cloudflare ({model.split('/')[-1]}) missing result.image")
                        continue
                    raw = base64.b64decode(b64)
                else:
                    raw = resp.content

                if not raw:
                    continue
                ext = ".jpg" if raw[:2] == b"\xff\xd8" else ".png"
                out = dest_stem.with_suffix(ext)
                out.write_bytes(raw)
                print(f"[visuals]   -> cloudflare ({model.split('/')[-1]})")
                return out
        return None

    def _pixabay_illustration(self, query: str, dest_stem: Path) -> Optional[Path]:
        if not self._pixabay_key:
            return None
        orientation = "horizontal" if self.orientation == "landscape" else "vertical"
        params = {
            "key": self._pixabay_key,
            "q": query,
            "image_type": "illustration",
            "orientation": orientation,
            "per_page": 5,
            "safesearch": "true",
        }
        try:
            r = requests.get(self.PIXABAY_IMAGE_ENDPOINT, params=params, timeout=self.REQUEST_TIMEOUT)
            r.raise_for_status()
            hits = r.json().get("hits") or []
            if not hits:
                return None
            img_url = hits[0].get("largeImageURL") or hits[0].get("webformatURL")
            if not img_url:
                return None
            ext = ".png" if ".png" in img_url.lower() else ".jpg"
            out = dest_stem.with_suffix(ext)
            self._download(img_url, out)
            print(f"[visuals]   -> pixabay illustration via '{query}'")
            return out
        except requests.RequestException as e:
            print(f"[visuals]   pixabay illustration error: {e}")
            return None

    # ------------------------------------------------------------------ public
    def generate_assets(
        self,
        scenes: List[dict],
        visual_style: str = "",
        character_guide: str = "",
    ) -> List[dict]:
        assets: List[dict] = []
        total = len(scenes)
        image_mode = self.visual_mode in ("ai_image", "local_images", "image", "images")
        local_files = self._discover_local_images() if image_mode else []
        if image_mode and self.images_dir:
            print(f"[visuals] Local image pool ({self.images_dir}): {len(local_files)} file(s)")

        for i, scene in enumerate(scenes):
            query = str(scene.get("visual", "")).strip()
            short = " ".join(query.split()[:4])
            print(f"[visuals] Scene {i + 1}/{total}: '{query[:70]}'")

            if image_mode:
                local = self._pick_local_image(i, local_files)
                if local is not None:
                    print(f"[visuals]   -> local image ({local.name})")
                    assets.append({"type": "image", "path": str(local)})
                    continue

                stem = self.output_dir / f"scene_{i}"
                full_prompt = self._build_image_prompt(query, visual_style, character_guide)
                generated = self._generate_cloudflare_image(full_prompt, stem)
                if generated is not None:
                    assets.append({"type": "image", "path": str(generated)})
                    continue

                illus = self._pixabay_illustration(self._clean_search_query(query), stem)
                if illus is not None:
                    assets.append({"type": "image", "path": str(illus)})
                    continue

                print("[visuals]   -> no AI/local image; using gradient placeholder.")
                png = self.output_dir / f"scene_{i}.png"
                assets.append({"type": "image", "path": self._placeholder(png, seed=i * 7 + 1)})
                continue

            dest = self.output_dir / f"scene_{i}.mp4"
            queries = [query, short] + self.GENERIC_FALLBACKS
            if self._fetch_video(queries, dest):
                assets.append({"type": "video", "path": str(dest)})
                continue

            print("[visuals]   -> no stock video; using gradient placeholder.")
            png = self.output_dir / f"scene_{i}.png"
            assets.append({"type": "image", "path": self._placeholder(png, seed=i * 7 + 1)})

        videos = sum(1 for a in assets if a["type"] == "video")
        images = sum(1 for a in assets if a["type"] == "image")
        print(f"[visuals] Produced {len(assets)} asset(s) ({videos} video, {images} image).")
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
