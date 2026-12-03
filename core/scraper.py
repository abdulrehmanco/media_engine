import os
import sys
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote_plus

import requests


class MediaScraper:
    """Downloads one vertical stock video clip per keyword from the Pexels API."""

    SEARCH_ENDPOINT = "https://api.pexels.com/v1/videos/search"
    REQUEST_TIMEOUT = 30
    DOWNLOAD_CHUNK = 1024 * 256

    def __init__(self) -> None:
        api_key = os.environ.get("PEXELS_API_KEY")
        if not api_key:
            raise RuntimeError(
                "PEXELS_API_KEY environment variable is not set. "
                "Export it before instantiating MediaScraper."
            )
        self._headers = {"Authorization": api_key}

    def _search(self, keyword: str) -> Optional[dict]:
        url = (
            f"{self.SEARCH_ENDPOINT}?query={quote_plus(keyword)}"
            "&orientation=portrait&per_page=1"
        )
        response = requests.get(
            url, headers=self._headers, timeout=self.REQUEST_TIMEOUT
        )
        response.raise_for_status()
        payload = response.json()
        videos = payload.get("videos") or []
        return videos[0] if videos else None

    def _pick_best_file(self, video: dict) -> Optional[dict]:
        files = video.get("video_files") or []
        if not files:
            return None

        portrait = [
            f for f in files
            if isinstance(f.get("width"), int)
            and isinstance(f.get("height"), int)
            and f["height"] > f["width"]
        ]
        candidates = portrait or files

        def resolution(f: dict) -> int:
            w = f.get("width") or 0
            h = f.get("height") or 0
            return int(w) * int(h)

        candidates.sort(key=resolution, reverse=True)
        return candidates[0]

    def _download_stream(self, url: str, destination: Path) -> None:
        with requests.get(
            url, headers=self._headers, stream=True, timeout=self.REQUEST_TIMEOUT
        ) as response:
            response.raise_for_status()
            with destination.open("wb") as out:
                for chunk in response.iter_content(chunk_size=self.DOWNLOAD_CHUNK):
                    if chunk:
                        out.write(chunk)

    def download_assets(
        self, keywords: list, output_dir: str = "assets/raw_clips"
    ) -> list:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)

        print(f"[scraper] Iterating {len(keywords)} keyword(s) for multi-scene cuts.")
        downloaded: List[str] = []
        for index, keyword in enumerate(keywords):
            label = f"clip_{index}"
            try:
                video = self._search(keyword)
                if video is None:
                    print(f"[scraper] No results for '{keyword}' - skipping {label}.")
                    continue

                best = self._pick_best_file(video)
                if best is None or not best.get("link"):
                    print(f"[scraper] No usable video file for '{keyword}' - skipping {label}.")
                    continue

                target = out_path / f"{label}.mp4"
                print(
                    f"[scraper] {label}: '{keyword}' -> "
                    f"{best.get('width')}x{best.get('height')} "
                    f"({best.get('quality', 'unknown')})"
                )
                self._download_stream(best["link"], target)
                downloaded.append(str(target))
            except requests.RequestException as e:
                print(f"[scraper] HTTP error while handling '{keyword}': {e}")
                continue

        print(f"[scraper] Completed: {len(downloaded)}/{len(keywords)} clips saved.")
        return downloaded


if __name__ == "__main__":
    test_keywords = [
        "trading charts",
        "luxury apartment",
        "counting cash close up",
        "city skyline night",
        "fast sports car",
        "stock market screen",
    ]
    print(f"[scraper] Smoke-testing MediaScraper with {len(test_keywords)} keywords")

    try:
        scraper = MediaScraper()
    except RuntimeError as e:
        sys.exit(f"[ERROR] {e}")

    paths = scraper.download_assets(test_keywords)

    print("=" * 64)
    print(f"[scraper] Downloaded {len(paths)}/{len(test_keywords)} clip(s):")
    for p in paths:
        print(f"  - {p}")
    print("=" * 64)
