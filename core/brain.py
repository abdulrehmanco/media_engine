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
    SHORT_WORDS = 170
    SHORT_SCENES = 8
    SHORT_IMAGE_SCENES = 14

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
        image_mode = self._is_image_mode(profile_config)
        if target_minutes:
            words = int(float(target_minutes) * self.WORDS_PER_MIN)
            per_scene = 18 if image_mode else self.WORDS_PER_SCENE
            scenes = max(8, min(45, round(words / per_scene)))
        else:
            words = self.SHORT_WORDS
            scenes = int(
                profile_config.get("num_scenes")
                or (self.SHORT_IMAGE_SCENES if image_mode else self.SHORT_SCENES)
            )
        return {
            "words_target": words,
            "num_scenes": scenes,
            "min_words": int(words * 0.85),
            "max_words": int(words * 1.25),
        }

    @staticmethod
    def _is_image_mode(profile_config: dict) -> bool:
        mode = str(profile_config.get("visual_mode", "stock_video")).strip().lower()
        return mode in ("ai_image", "local_images", "image", "images")

    @staticmethod
    def _is_fact_grounded(profile_config: dict) -> bool:
        return bool(profile_config.get("fact_grounded", True))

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
        # Semicolons cause flat run-on TTS phrasing; split into natural pauses.
        s = re.sub(r"\s*;\s*", ". ", s)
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
    def _pick_subject(self, domain: str, avoid: List[str], fact_grounded: bool = True) -> dict:
        avoid_block = ""
        if avoid:
            avoid_block = "Avoid these already-covered stories: " + "; ".join(avoid[-25:])
        if fact_grounded:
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
        else:
            system = (
                "You are a cinematic story showrunner. Invent ONE gripping, original "
                "high-concept story premise with visual drama, clear stakes, and a "
                "memorable twist."
            )
            user = (
                f"Genre/Theme: {domain}\n{avoid_block}\n\n"
                "Create ONE original story concept (a specific character, conflict, and twist). "
                "Respond as JSON only: "
                '{"subject": "<short story title/concept>", "wiki_query": ""}'
            )
        raw = self.llm.complete(system, user, json_mode=True, temperature=0.9)
        data = self._parse_json(raw) or {}
        subject = str(data.get("subject", "")).strip() or domain
        wiki_query = str(data.get("wiki_query", "")).strip() or (subject if fact_grounded else "")
        return {"subject": subject, "wiki_query": wiki_query}

    # ------------------------------------------------------------------ stage 3
    def _story_system_prompt(self, profile_config: dict, domain: str, plan: dict) -> str:
        style = profile_config.get("content_style", "").strip()
        extension = profile_config.get("system_prompt_extension", "").strip()
        art_style = profile_config.get("art_style", "").strip()
        image_mode = self._is_image_mode(profile_config)
        fact_grounded = self._is_fact_grounded(profile_config)
        n = plan["num_scenes"]

        role_line = (
            "You are a master documentary STORYTELLER and science/history explainer. "
            if fact_grounded else
            "You are a master animated STORYTELLER and voiceover writer. "
        )
        truth_block = (
            "=== FACTUAL & KNOWLEDGEABLE ===\n"
            "Teach or tell ONE real, concrete, fascinating true story, scientific mystery, "
            "or historical event using the provided facts. Give the viewer real knowledge "
            "(specific names, numbers, dates, or how something actually works). "
            "Never invent fake science, fake cities, or fantasy jargon. If a detail is "
            "missing, stay accurate rather than fabricate.\n\n"
            if fact_grounded else
            "=== COHESIVE STORY ===\n"
            "Write a grounded, clear, easy-to-follow story with simple real-sounding names, "
            "concrete actions, and a satisfying twist or insight. Avoid made-up sci-fi/fantasy "
            "jargon words.\n\n"
        )
        if image_mode:
            style_hint = f" Target art style: {art_style}." if art_style else ""
            visual_block = (
                "=== PER-SCENE VISUAL (AI IMAGE PROMPTS) ===\n"
                "For each scene write 'visual': a clear 15-25 word image prompt that "
                "LITERALLY illustrates the exact concrete subject and action spoken in "
                f"that scene's 'narration'.{style_hint} Specify one clear focal subject, "
                "camera framing ('close-up', 'wide shot'), setting, and lighting. "
                "NEVER include split-screen, collages, text, labels, speech bubbles, "
                "question marks, watermarks, or graphic corpses/injuries. Keep PG.\n"
                "Include 'character_guide': a short 8-15 word description ONLY if one "
                "recurring character appears in most scenes, otherwise empty string \"\".\n\n"
            )
            shape_line = (
                'SHAPE: {"title":"...","description":"...","hashtags":["#facts","#..."],'
                '"visual_style":"...","character_guide":"...",'
                '"scenes":[{"narration":"...","visual":"..."},'
                f'... continue for all {n} scenes ...]}}'
            )
        else:
            visual_block = (
                "=== PER-SCENE VISUAL ===\n"
                "For each scene write 'visual': a SHORT 2-5 word stock-footage search "
                "query (concrete, filmable, PG). Examples: 'vintage war archival "
                "footage', 'stormy ocean night', 'old newspaper press', 'candle flame "
                "darkness', 'ancient desert ruins'. NEVER graphic/violent terms (no "
                "blood, corpse, killing, gore) - stock sites return nothing; use "
                "symbolic, atmospheric footage.\n\n"
            )
            shape_line = (
                'SHAPE: {"title":"...","description":"...","hashtags":["#history","#..."],'
                '"visual_style":"...","scenes":[{"narration":"...","visual":"..."},'
                f'... continue for all {n} scenes ...]}}'
            )

        return (
            role_line + "You write spoken scripts that spark instant curiosity and make "
            "the viewer learn something unforgettable in 60 seconds.\n\n"
            f"NARRATIVE STYLE: {style}\n"
            f"PROFILE DIRECTIVE: {extension}\n"
            f"DOMAIN: {domain}\n\n"
            + truth_block +
            "=== THE HOOK (scene 1) - critical ===\n"
            "Open with a surprising fact, paradox, or dramatic real moment in plain, "
            "everyday English. Make the listener think 'wait, why did that happen?' "
            "NO throat-clearing ('In this video', 'Imagine', 'Let me tell you').\n\n"
            "=== SPOKEN CLARITY & CURIOSITY CRAFT ===\n"
            "1. PLAIN SPOKEN ENGLISH: Write for the ear, not for a novel. Use short, "
            "clear sentences (8-16 words each, 2-3 sentences per scene). Every word must "
            "be instantly understood on first listen.\n"
            "2. NO QUESTION SPAM: Do NOT end scenes with rhetorical questions like "
            "'what now?', 'could she survive?', or 'what came next?'. End scenes with "
            "crisp DECLARATIVE statements (periods). Use at most ONE question in the "
            "entire script (if any).\n"
            "3. NO SEMICOLONS OR DASH-STUBS: Never use ';' and never tack '-what now?' "
            "onto the end of a sentence.\n"
            "4. CAUSE & EFFECT CURIOSITY: Build momentum through surprising reveals, "
            "real stakes, and clear explanations ('Here is the strange part.', "
            "'That tiny flaw broke everything.', 'Scientists later found out why.').\n"
            "5. CONCRETE DETAILS: Use real numbers, clear analogies, and everyday words. "
            "BAN purple prose and fake sci-fi buzzwords.\n"
            "6. ENDING: Land one crisp, memorable takeaway or twist in plain language. "
            "No 'in conclusion', no 'subscribe', no recap.\n\n"
            "=== BANNED PHRASES ===\n"
            "'little did they know', 'testament to', 'in the annals of history', "
            "'delve', 'in conclusion', 'the rest is history', 'stood the test of "
            "time', 'unsung hero', 'left an indelible mark', 'from humble beginnings'.\n\n"
            "=== LENGTH ===\n"
            f"Write EXACTLY {n} scenes. Each scene 'narration' is ~{max(10, round(plan['words_target']/n) - 3)}-{round(plan['words_target']/n) + 4} words "
            "(1-2 short, clear spoken sentences). TOTAL narration about "
            f"{plan['words_target']} words, NEVER below {plan['min_words']}.\n\n"
            + visual_block +
            "=== METADATA ===\n"
            "- 'title': punchy, curiosity-driven, 55-90 chars, no quotes, no "
            "clickbait lies.\n"
            "- 'description': 2-3 clear, informative sentences.\n"
            "- 'hashtags': 6-10 specific topical lowercase hashtags (array, each "
            "starts '#'). Do NOT include #shorts - platform tags are added later.\n"
            "- 'visual_style': short look phrase (e.g. 'clean 2D educational animation').\n\n"
            "=== STRICT JSON ===\n"
            "Respond with ONE JSON object, no backticks, no prose. First char '{', "
            "last char '}'. Single-line strings, escape inner quotes as \\\".\n"
            + shape_line
        )

    def _story_user_prompt(
        self,
        subject: str,
        grounding: Optional[dict],
        plan: dict,
        correction: str = "",
        image_mode: bool = False,
        fact_grounded: bool = True,
    ) -> str:
        facts = ""
        if grounding and grounding.get("extract"):
            facts = (
                f"FACTUAL SOURCE (Wikipedia: {grounding.get('title')}):\n"
                f"{grounding['extract']}\n\n"
            )
        visual_req = (
            "a clear 15-25 word AI image prompt per scene (plus character_guide)"
            if image_mode else
            "a short 2-5 word stock query per scene"
        )
        truth_req = "accurate facts only, " if fact_grounded else ""
        per_scene = max(10, round(plan["words_target"] / plan["num_scenes"]))
        return (
            f"Topic: {subject}.\n\n{facts}"
            f"Produce EXACTLY {plan['num_scenes']} scenes (1-2 short spoken sentences per "
            f"scene, ~{per_scene - 2}-{per_scene + 3} words each), TOTAL about "
            f"{plan['words_target']} words (never below {plan['min_words']}). Plain, "
            f"interesting, curiosity-building English with {truth_req}ZERO semicolons, "
            f"ZERO tacked-on '-what now?' questions, and declarative endings (period '.'). "
            f"Include {visual_req}, plus title/description/hashtags/visual_style. "
            f"JSON object only.{(' ' + correction) if correction else ''}"
        )

    # ------------------------------------------------------------------ stage 4
    def _polish(self, draft: dict, subject: str, plan: dict) -> Optional[dict]:
        system = (
            "You are a voiceover script editor for YouTube Shorts (like Kurzgesagt or "
            "Veritasium). Make the narration crystal-clear, conversational, and deeply "
            "interesting WITHOUT changing any facts or scene count: break long sentences "
            "into short 8-15 word spoken sentences, remove ALL semicolons and ALL "
            "tacked-on rhetorical questions ('what now?', 'could she survive?', etc.), "
            "replace vague or purple prose with clear concrete wording, and keep a sharp "
            "opening hook and memorable final line. Keep the SAME JSON shape and roughly "
            f"the SAME length (~{plan['words_target']} words)."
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
            "character_guide": self._clean_text(str(data.get("character_guide", ""))),
            "scenes": scenes,
            "voiceover_text": voiceover_text,
            "pexels_keywords": [s["visual"] for s in scenes],
        }

    # ------------------------------------------------------------------ main
    def generate_content(self, profile_config: dict) -> dict:
        plan = self._plan(profile_config)
        domain = self._pick_domain(profile_config)
        avoid = self._load_recent_titles()
        image_mode = self._is_image_mode(profile_config)
        fact_grounded = self._is_fact_grounded(profile_config)
        print(f"[brain] Domain: {domain} | target {plan['words_target']}w / "
              f"{plan['num_scenes']} scenes | mode={'image' if image_mode else 'stock'}")

        # Stage 1: choose a specific subject (real or original).
        picked = self._pick_subject(domain, avoid, fact_grounded=fact_grounded)
        subject = picked["subject"]
        print(f"[brain] Subject: {subject}")

        # Stage 2: ground it in Wikipedia facts (if fact_grounded).
        grounding = (
            self.researcher.research(picked["wiki_query"])
            if fact_grounded and picked.get("wiki_query")
            else None
        )

        # Stage 3: draft with length enforcement.
        system = self._story_system_prompt(profile_config, domain, plan)
        best: Optional[dict] = None
        best_words = -1
        correction = ""
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            user = self._story_user_prompt(
                subject, grounding, plan, correction,
                image_mode=image_mode, fact_grounded=fact_grounded,
            )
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
            q_count = sum(
                1 for sc in result["scenes"] if sc["narration"].rstrip().endswith("?")
            )
            if words > best_words and q_count <= 2:
                best_words, best = words, result
            elif best is None:
                best_words, best = words, result

            if q_count > 2:
                print(f"[brain] Draft attempt {attempt}: {q_count} scenes end with '?'; "
                      "regenerating with declarative sentences.")
                correction = (
                    "Your previous draft ended too many scenes with questions. "
                    "Rewrite using clear declarative statements ending in periods ('.'), "
                    "with at most ONE question in the whole script."
                )
                continue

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
