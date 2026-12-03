from typing import Optional

import requests


class Researcher:
    """Keyless factual grounding via the Wikipedia API (no API key required)."""

    API = "https://en.wikipedia.org/w/api.php"
    TIMEOUT = 20
    MAX_EXTRACT_CHARS = 3000
    # Wikipedia asks for a descriptive User-Agent.
    HEADERS = {"User-Agent": "MediaEngine/1.0 (story research; contact: local)"}

    def _search_title(self, query: str) -> Optional[str]:
        params = {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": 1,
            "format": "json",
        }
        r = requests.get(self.API, params=params, headers=self.HEADERS, timeout=self.TIMEOUT)
        r.raise_for_status()
        hits = r.json().get("query", {}).get("search", [])
        return hits[0]["title"] if hits else None

    def _extract(self, title: str) -> Optional[dict]:
        params = {
            "action": "query",
            "prop": "extracts|info",
            "explaintext": 1,
            "exsectionformat": "plain",
            "inprop": "url",
            "titles": title,
            "format": "json",
            "redirects": 1,
        }
        r = requests.get(self.API, params=params, headers=self.HEADERS, timeout=self.TIMEOUT)
        r.raise_for_status()
        pages = r.json().get("query", {}).get("pages", {})
        for _, page in pages.items():
            if "missing" in page:
                continue
            text = (page.get("extract") or "").strip()
            if not text:
                continue
            return {
                "title": page.get("title", title),
                "url": page.get("fullurl", ""),
                "extract": text[: self.MAX_EXTRACT_CHARS],
            }
        return None

    def research(self, query: str) -> Optional[dict]:
        """Return {title, url, extract} of factual grounding for `query`, or None."""
        try:
            title = self._search_title(query)
            if not title:
                print(f"[research] No Wikipedia match for '{query}'.")
                return None
            data = self._extract(title)
            if data:
                print(f"[research] Grounded on Wikipedia: '{data['title']}' "
                      f"({len(data['extract'])} chars).")
            return data
        except requests.RequestException as e:
            print(f"[research] Wikipedia lookup failed ({e}); proceeding ungrounded.")
            return None


if __name__ == "__main__":
    r = Researcher()
    result = r.research("Steven Callahan Adrift 76 days at sea")
    if result:
        print("TITLE:", result["title"])
        print("URL  :", result["url"])
        print("EXTRACT (first 400):", result["extract"][:400])
    else:
        print("No result.")
