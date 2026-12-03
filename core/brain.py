import json
import os
import random
import re
import sys
from pathlib import Path
from typing import List, Optional

from core.llm import LLMClient
from core.research import Researcher


class ScriptEngine:
    """Multi-stage, fact-grounded story engine. Scales from Shorts to long-form."""

    WORDS_PER_MIN = 150
    WORDS_PER_SCENE = 30
    MAX_ATTEMPTS = 4

    # Shorts defaults (used when a profile has no target_minutes).
    SHORT_WORDS = 160
    SHORT_SCENES = 8

    HISTORY_PATH = Path("output/story_history.json")
    HISTORY_REMEMBER = 60

    def __init__(self) -> None:
        self.llm = LLMClient()
        self.researcher = Researcher()

    # ------------------------------------------------------------------ history
    @classmethod
    def _load_recent_titles(cls) -> List[str]:
        try:
            if cls.HISTORY_PATH.is_file():
                data = json.loads(cls.HISTORY_PATH.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return [str(e.get("title", "")) for e in data if isinstance(e, dict)]
        except (json.JSONDecodeError, OSError):
            pass
        return []

    @classmethod
    def record_story(cls, title: str, domain: str) -> None:
        history: List[dict] = []
        try:
            if cls.HISTORY_PATH.is_file():
                loaded = json.loads(cls.HISTORY_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    history = loaded
        except (json.JSONDecodeError, OSError):
            history = []
        history.append({"title": title, "domain": domain})
        history = history[-cls.HISTORY_REMEMBER:]
        try:
            cls.HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            cls.HISTORY_PATH.write_text(
                json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError as e:
            print(f"[brain] WARN could not write story history: {e}")

    # ------------------------------------------------------------------ scaling
    def _plan(self, profile_config: dict) -> dict:
        target_minutes = profile_config.get("target_minutes")
        if target_minutes:
            words = int(float(target_minutes) * self.WORDS_PER_MIN)
            scenes = max(8, min(40, round(words / self.WORDS_PER_SCENE)))
        else:
            words, scenes = self.SHORT_WORDS, self.SHORT_SCENES
        return {
            "words_target": words,
            "num_scenes": scenes,
            "min_words": int(words * 0.85),
            "max_words": int(words * 1.25),
        }

    def _pick_domain(self, profile_config: dict) -> str:
        domains = profile_config.get("story_domains") or []
        if isinstance(domains, list) and domains:
            return str(random.choice(domains))
        return profile_config.get("niche", "an interesting true story").strip()

    # ------------------------------------------------------------------ parsing
    _PUNCT_MAP = {
        "‘": "'", "’": "'", "“": '"', "”": '"',
        "–": "-", "—": "-", "…": "...", " ": " ",
        "‑": "-", "′": "'", "″": '"',
    }

    @classmethod
    def _clean_text(cls, s: str) -> str:
        for k, v in cls._PUNCT_MAP.items():
            s = s.replace(k, v)
        return s.strip()

    @staticmethod
    def _strip_code_fences(text: str) -> str:
        t = (text or "").strip()
        if t.startswith("```"):
            t = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", t)
            t = re.sub(r"\n?```\s*$", "", t)
        return t.strip()

    def _parse_json(self, text: str) -> Optional[dict]:
        try:
            return json.loads(self._strip_code_fences(text))
        except json.JSONDecodeError:
            return None

    # ------------------------------------------------------------------ stage 1
    def _pick_subject(self, domain: str, avoid: List[str]) -> dict:
        avoid_block = ""
        if avoid:
            avoid_block = "Avoid these already-covered stories: " + "; ".join(avoid[-25:])
        system = (
            "You are a documentary researcher. Choose ONE specific, real, "
            "well-documented story with genuine drama that would make a gripping "
            "video. Prefer famous-enough stories that have solid public records."
        )
        user = (
            f"Domain: {domain}\n{avoid_block}\n\n"
            "Pick ONE specific real story (a real person or a real event). "
            "Respond as JSON only: "
            '{"subject": "<short story label>", "wiki_query": "<best Wikipedia '
            'search phrase to find the facts>"}'
        )
        raw = self.llm.complete(system, user, json_mode=True, temperature=0.9)
        data = self._parse_json(raw) or {}
        subject = str(data.get("subject", "")).strip() or domain
        wiki_query = str(data.get("wiki_query", "")).strip() or subject
        return {"subject": subject, "wiki_query": wiki_query}

    # ------------------------------------------------------------------ stage 3
    def _story_system_prompt(self, profile_config: dict, domain: str, plan: dict) -> str:
        style = profile_config.get("content_style", "").strip()
        extension = profile_config.get("system_prompt_extension", "").strip()
        n = plan["num_scenes"]
        return (
            "You are a world-class documentary STORYTELLER and voiceover writer. You "
            "write narration that makes a scrolling stranger STOP and watch to the "
            "very last second. Think gripping Netflix/BBC documentary - vivid, tense, "
            "cinematic - NEVER an encyclopedia entry or a Wikipedia-style summary.\n\n"
            f"NARRATIVE STYLE: {style}\n"
            f"PROFILE DIRECTIVE: {extension}\n"
            f"DOMAIN: {domain}\n\n"
            "=== TRUTH ===\n"
            "Tell the TRUE story faithfully using the provided facts - real names, "
            "places, dates. Never invent facts; if a detail is missing, stay general "
            "rather than fabricate.\n\n"
            "=== THE HOOK (scene 1) - critical ===\n"
            "Open with a pattern-interrupt within 2 seconds. Use ONE of:\n"
            "- Drop mid-action into the most dramatic moment ('The rope snapped at "
            "three in the morning...').\n"
            "- A shocking, specific number or fact.\n"
            "- Stakes / last-words framing ('These were the last words he ever "
            "spoke...').\n"
            "NO throat-clearing. Never open with 'This is the story of', 'Let me tell "
            "you', or 'Imagine'.\n\n"
            "=== STORYTELLING CRAFT (this is what makes it elite) ===\n"
            "1. SHOW, DON'T TELL: concrete sensory detail and specific names, "
            "numbers, and places. BAN vague filler ('was important', 'changed "
            "history', 'played a key role'). Put the viewer in the room.\n"
            "2. OPEN LOOPS: end most scenes on a micro-cliffhanger or unanswered "
            "question that pulls into the next scene. BAN flat 'and then' / 'after "
            "that' transitions.\n"
            "3. RISING TENSION: escalate stakes toward a clear turning point, then "
            "pay it off. Name exactly what a specific person stands to lose.\n"
            "4. RE-HOOK: partway through, and again near the final third, introduce "
            "a fresh twist, reversal, or new question to re-grip anyone about to "
            "leave.\n"
            "5. RHYTHM: vary sentence length - mix punchy 3-5 word lines for impact "
            "with longer flowing ones. Never make every sentence the same length.\n"
            "6. ENDING: land one powerful final line that resonates or reframes the "
            "whole story. No 'in conclusion', no 'subscribe', no recap.\n\n"
            "=== BANNED PHRASES (instant AI-tells - never use) ===\n"
            "'little did they know', 'testament to', 'in the annals of history', "
            "'delve', 'in conclusion', 'the rest is history', 'stood the test of "
            "time', 'unsung hero', 'left an indelible mark', 'from humble "
            "beginnings', and empty rhetorical-question padding.\n\n"
            "=== LENGTH ===\n"
            f"Write EXACTLY {n} scenes. Each scene 'narration' is ~25-35 words (1-3 "
            "sentences, varied rhythm - never a bare fragment). TOTAL narration about "
            f"{plan['words_target']} words, NEVER below {plan['min_words']}. A thin, "
            "short script is an automatic FAILURE.\n\n"
            "=== PER-SCENE VISUAL ===\n"
            "For each scene write 'visual': a SHORT 2-5 word stock-footage search "
            "query (concrete, filmable, PG). Examples: 'vintage war archival "
            "footage', 'stormy ocean night', 'old newspaper press', 'candle flame "
            "darkness', 'ancient desert ruins'. NEVER graphic/violent terms (no "
            "blood, corpse, killing, gore) - stock sites return nothing; use "
            "symbolic, atmospheric footage.\n\n"
            "=== METADATA ===\n"
            "- 'title': punchy, curiosity-driven, 55-90 chars, no quotes, no "
            "clickbait lies.\n"
            "- 'description': 2-3 gripping sentences.\n"
            "- 'hashtags': 6-10 specific topical lowercase hashtags (array, each "
            "starts '#'). Do NOT include #shorts - platform tags are added later.\n"
            "- 'visual_style': short era/mood look phrase (e.g. 'gritty desaturated "
            "archival').\n\n"
            "=== STRICT JSON ===\n"
            "Respond with ONE JSON object, no backticks, no prose. First char '{', "
            "last char '}'. Single-line strings, escape inner quotes as \\\".\n"
            'SHAPE: {"title":"...","description":"...","hashtags":["#history","#..."],'
            '"visual_style":"...","scenes":[{"narration":"...","visual":"..."},'
            f'... continue for all {n} scenes ...]}}'
        )

    def _story_user_prompt(self, subject: str, grounding: Optional[dict], plan: dict, correction: str = "") -> str:
        facts = ""
        if grounding and grounding.get("extract"):
            facts = (
                f"FACTUAL SOURCE (Wikipedia: {grounding.get('title')}):\n"
                f"{grounding['extract']}\n\n"
            )
        return (
            f"Write the story of: {subject}.\n\n{facts}"
            f"Produce EXACTLY {plan['num_scenes']} scenes (each ~25-35 words, varied "
            f"rhythm), TOTAL about {plan['words_target']} words (never below "
            f"{plan['min_words']}). Explosive in-media-res hook, real facts only, an "
            f"open loop ending most scenes, no cliches or AI-tells, a short 2-5 word "
            f"stock query per scene, plus title/description/hashtags/visual_style. "
            f"JSON object only.{(' ' + correction) if correction else ''}"
        )

    # ------------------------------------------------------------------ stage 4
    def _polish(self, draft: dict, subject: str, plan: dict) -> Optional[dict]:
        system = (
            "You are a ruthless documentary story editor. Rewrite the narration to be "
            "more gripping WITHOUT changing any facts: sharpen the cold-open hook into "
            "a pattern-interrupt, add concrete sensory detail and specific "
            "names/numbers, end scenes on open loops, vary sentence rhythm (mix short "
            "punchy lines with longer ones), and DELETE every cliche and AI-tell "
            "('little did they know', 'testament to', 'in conclusion', 'the rest is "
            "history', 'left an indelible mark', etc.). Keep the SAME number of scenes "
            "and the SAME JSON shape. Keep total length about the same as the original "
            f"(target ~{plan['words_target']} words) - do NOT balloon or shorten it."
        )
        user = (
            f"Story subject: {subject}. Rewrite the narration of this draft to be "
            f"more cinematic and tense while keeping {plan['num_scenes']} scenes and "
            "all facts. Return the SAME JSON shape (title, description, hashtags, "
            "visual_style, scenes[narration,visual]).\n\nDRAFT:\n"
            + json.dumps({"scenes": draft["scenes"], "title": draft["title"]})
        )
        try:
            raw = self.llm.complete(system, user, json_mode=True, temperature=0.7)
        except Exception as e:
            print(f"[brain] Polish call failed ({e}); keeping draft.")
            return None
        data = self._parse_json(raw)
        if not data:
            return None
        try:
            polished = self._normalize_payload({**draft, **data})
        except ValueError:
            return None
        pw = len(polished["voiceover_text"].split())
        dw = len(draft["voiceover_text"].split())
        if pw < dw:
            print("[brain] Polish came back shorter; keeping original draft.")
            return None
        if pw > plan["max_words"] and dw <= plan["max_words"]:
            print(f"[brain] Polish ballooned to {pw}w (>{plan['max_words']}); keeping draft.")
            return None
        return polished

    # ------------------------------------------------------------------ normalize
    def _normalize_payload(self, data: dict) -> dict:
        if "scenes" not in data or not isinstance(data["scenes"], list) or not data["scenes"]:
            raise ValueError("missing non-empty 'scenes' array.")
        scenes = []
        for i, sc in enumerate(data["scenes"]):
            if not isinstance(sc, dict):
                raise ValueError(f"scene {i} not an object.")
            narration = self._clean_text(str(sc.get("narration", "")))
            visual = self._clean_text(str(sc.get("visual", ""))) or "cinematic atmospheric background"
            if not narration:
                raise ValueError(f"scene {i} empty narration.")
            scenes.append({"narration": narration, "visual": visual})

        title = self._clean_text(str(data.get("title", "")))
        if not title:
            raise ValueError("missing 'title'.")

        hashtags = data.get("hashtags", [])
        if isinstance(hashtags, str):
            hashtags = [h for h in re.split(r"[\s,]+", hashtags) if h]
        hashtags = [str(h).strip() for h in hashtags if str(h).strip()]
        hashtags = [h if h.startswith("#") else f"#{h}" for h in hashtags]
        # Strip platform tags here; #shorts is added downstream only for vertical.
        hashtags = [h for h in hashtags if h.lower() not in ("#shorts", "#short")]

        voiceover_text = " ".join(s["narration"] for s in scenes)
        return {
            "title": title,
            "description": self._clean_text(str(data.get("description", ""))),
            "hashtags": hashtags,
            "visual_style": str(data.get("visual_style", "")).strip(),
            "scenes": scenes,
            "voiceover_text": voiceover_text,
            "pexels_keywords": [s["visual"] for s in scenes],
        }

    # ------------------------------------------------------------------ main
    def generate_content(self, profile_config: dict) -> dict:
        plan = self._plan(profile_config)
        domain = self._pick_domain(profile_config)
        avoid = self._load_recent_titles()
        print(f"[brain] Domain: {domain} | target {plan['words_target']}w / "
              f"{plan['num_scenes']} scenes")

        # Stage 1: choose a specific real subject.
        picked = self._pick_subject(domain, avoid)
        subject = picked["subject"]
        print(f"[brain] Subject: {subject}")

        # Stage 2: ground it in Wikipedia facts.
        grounding = self.researcher.research(picked["wiki_query"])

        # Stage 3: draft with length enforcement.
        system = self._story_system_prompt(profile_config, domain, plan)
        best: Optional[dict] = None
        best_words = -1
        correction = ""
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            user = self._story_user_prompt(subject, grounding, plan, correction)
            try:
                raw = self.llm.complete(system, user, json_mode=True, temperature=0.85)
            except Exception as e:
                print(f"[brain] Draft attempt {attempt} LLM error: {e}")
                continue
            data = self._parse_json(raw)
            if not data:
                print(f"[brain] Draft attempt {attempt}: unparseable JSON; retrying.")
                continue
            try:
                result = self._normalize_payload(data)
            except ValueError as e:
                print(f"[brain] Draft attempt {attempt}: {e}; retrying.")
                continue

            words = len(result["voiceover_text"].split())
            if words > best_words:
                best_words, best = words, result
            if words >= plan["min_words"]:
                print(f"[brain] Draft accepted: {words} words, {len(result['scenes'])} scenes.")
                best = result
                break
            print(f"[brain] Draft attempt {attempt}: {words} words (< {plan['min_words']}); "
                  "requesting a longer version.")
            correction = (
                f"Your previous draft was only {words} words - too short. Write a "
                f"richer version with about {plan['words_target']} words across "
                f"{plan['num_scenes']} scenes."
            )

        if best is None:
            raise RuntimeError("Story generation failed: no valid draft produced.")

        # Stage 4: best-effort polish for punchier hook/tension.
        polished = self._polish(best, subject, plan)
        result = polished or best
        if polished:
            print(f"[brain] Polished: {len(result['voiceover_text'].split())} words.")

        result["story_domain"] = domain
        result["subject"] = subject
        result["source_url"] = (grounding or {}).get("url", "")
        return result


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    config_path = Path(__file__).resolve().parent.parent / "config.json"
    with config_path.open("r", encoding="utf-8") as f:
        full_config = json.load(f)

    profile_key = sys.argv[1] if len(sys.argv) > 1 else "story"
    profile = full_config.get("profiles", {}).get(profile_key)
    if profile is None:
        sys.exit(f"[ERROR] Profile '{profile_key}' not found in config.json")

    print(f"[brain] Smoke-testing engine with profile '{profile_key}'...")
    engine = ScriptEngine()
    result = engine.generate_content(profile)
    wc = len(result.get("voiceover_text", "").split())
    print("=" * 64)
    print(f"DOMAIN : {result.get('story_domain')}")
    print(f"SUBJECT: {result.get('subject')}")
    print(f"SOURCE : {result.get('source_url')}")
    print(f"TITLE  : {result.get('title')}")
    print(f"WORDS  : {wc} | SCENES: {len(result.get('scenes', []))}")
    print(f"TAGS   : {' '.join(result.get('hashtags', []))}")
    print("-" * 64)
    for i, sc in enumerate(result.get("scenes", []), 1):
        print(f"  {i}. {sc['narration']}  [{sc['visual']}]")
    print("=" * 64)
