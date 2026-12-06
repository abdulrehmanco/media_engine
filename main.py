import os
from dotenv import load_dotenv
import argparse
import json
import sys
from pathlib import Path

# Make console output UTF-8 safe (story names/filenames may contain non-ASCII).
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from core.brain import ScriptEngine
from core.compiler import VideoCompiler
from core.visuals import VisualEngine

# Automatically load environment variables from the root .env file
load_dotenv()

# The rest of your main.py code continues perfectly below...
CONFIG_PATH = Path(__file__).parent / "config.json"
BAR = "=" * 64


def load_config(path: Path) -> dict:
    if not path.is_file():
        sys.exit(f"[ERROR] config.json not found at {path}")
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        sys.exit(f"[ERROR] Failed to parse config.json: {e}")


def resolve_profile(config: dict, profile_key: str) -> dict:
    profiles = config.get("profiles", {})
    if profile_key not in profiles:
        available = ", ".join(profiles.keys()) or "<none>"
        sys.exit(
            f"[ERROR] Profile '{profile_key}' not found in config.json. "
            f"Available profiles: {available}"
        )
    profile = dict(profiles[profile_key])
    profile["profile_name"] = profile_key
    return profile


def banner(title: str) -> None:
    print(BAR)
    print(f"  {title}")
    print(BAR)


def _save_script_artifacts(profile_key: str, script_data: dict) -> tuple[Path, Path]:
    out_dir = Path("output")
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{profile_key}_script.json"
    txt_path = out_dir / f"{profile_key}_prompts.txt"

    json_path.write_text(
        json.dumps(script_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        f"TITLE: {script_data.get('title', '')}",
        f"DOMAIN: {script_data.get('story_domain', '')}",
        f"STYLE: {script_data.get('visual_style', '')}",
    ]
    if script_data.get("character_guide"):
        lines.append(f"CHARACTER GUIDE: {script_data['character_guide']}")
    lines.append("")
    for i, sc in enumerate(script_data.get("scenes", [])):
        lines.append(f"--- scene_{i} ---")
        lines.append(f"Narration: {sc.get('narration', '')}")
        lines.append(f"Visual   : {sc.get('visual', '')}")
        lines.append("")
    txt_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, txt_path


def print_profile_summary(profile_key: str, profile: dict) -> None:
    banner(f"MEDIA ENGINE :: PROFILE LOADED -> '{profile_key}'")
    print(f"  Channel Name   : {profile.get('channel_name', '-')}")
    print(f"  Target Niche   : {profile.get('niche', '-')}")
    print(f"  Content Style  : {profile.get('content_style', '-')}")
    print(f"  Visual Mode    : {profile.get('visual_mode', 'stock_video')}")
    print(f"  Voice Engine   : {profile.get('voice_engine', '-')}")
    print(f"  Font Color     : {profile.get('font_color', '-')}")
    overrides = profile.get("pexels_search_overrides", [])
    print(f"  Pexels Queries : {', '.join(overrides) if overrides else '-'}")


def step_a_generate_script(profile: dict) -> dict:
    banner("STEP A :: BRAIN - Generating story")
    try:
        engine = ScriptEngine()
        script_data = engine.generate_content(profile)
    except Exception as e:
        sys.exit(f"[FAIL @ STEP A] Story generation failed: {e}")

    title = script_data.get("title", "")
    voiceover = script_data.get("voiceover_text", "")
    scenes = script_data.get("scenes", [])

    if not title or not voiceover or not scenes:
        sys.exit(
            "[FAIL @ STEP A] LLM response missing required fields "
            "(title/scenes)."
        )

    # Remember this story so future runs don't retell it.
    try:
        ScriptEngine.record_story(title, script_data.get("story_domain", "-"))
    except Exception as e:
        print(f"  [warn] could not record story history: {e}")

    try:
        json_path, txt_path = _save_script_artifacts(
            profile.get("profile_name", "story"), script_data
        )
        print(f"  Saved Script   : {json_path}")
        print(f"  Saved Prompts  : {txt_path}")
    except OSError as e:
        print(f"  [warn] could not save script files: {e}")

    print(f"  Domain         : {script_data.get('story_domain', '-')}")
    print(f"  Title          : {title}")
    print(f"  Voiceover len  : {len(voiceover.split())} words across {len(scenes)} scenes")
    print(f"  Hashtags       : {' '.join(script_data.get('hashtags', []))}")
    print("[OK] Step A complete.\n")
    return script_data


def step_b_generate_visuals(
    script_data: dict, profile: dict, images_dir: str | None = None
) -> list:
    visual_mode = profile.get("visual_mode", "stock_video")
    resolved_dir = images_dir or profile.get("images_dir")
    banner(f"STEP B :: VISUALS - Sourcing visuals ({visual_mode})")
    scenes = script_data.get("scenes", [])
    try:
        engine = VisualEngine(
            orientation=profile.get("orientation", "portrait"),
            visual_mode=visual_mode,
            art_style=profile.get("art_style", ""),
            image_model=profile.get("image_model", ""),
            images_dir=resolved_dir,
        )
        assets = engine.generate_assets(
            scenes,
            script_data.get("visual_style", ""),
            script_data.get("character_guide", ""),
        )
    except Exception as e:
        sys.exit(f"[FAIL @ STEP B] Visual generation failed: {e}")

    if not assets or len(assets) != len(scenes):
        sys.exit(
            f"[FAIL @ STEP B] Visual count ({len(assets)}) does not match "
            f"scenes ({len(scenes)})."
        )

    print(f"  Visuals        : {len(assets)} asset(s)")
    for i, a in enumerate(assets):
        print(f"    - scene {i}: {a['type']} {a['path']}")
    print("[OK] Step B complete.\n")
    return assets


def step_c_compile_video(
    script_data: dict, profile: dict, assets: list
) -> str:
    banner("STEP C :: COMPILER - Rendering story video")
    try:
        compiler = VideoCompiler()
        output_path = compiler.compile_story(script_data, profile, assets)
    except Exception as e:
        sys.exit(f"[FAIL @ STEP C] Video compilation failed: {e}")

    print(f"  Render Output  : {output_path}")
    print("[OK] Step C complete.\n")
    return output_path


def step_d_publish_video(
    video_path: str,
    title: str,
    description: str,
    privacy_status: str,
    tags: list | None = None,
    add_shorts_tag: bool = True,
) -> dict:
    banner("STEP D :: PUBLISHER - Uploading to YouTube")
    try:
        from core.publisher import SocialPublisher

        publisher = SocialPublisher()
        response = publisher.upload_to_youtube_shorts(
            video_path=video_path,
            title=title or "Untitled",
            description=description or "",
            privacy_status=privacy_status,
            tags=tags,
            add_shorts_tag=add_shorts_tag,
        )
    except Exception as e:
        sys.exit(f"[FAIL @ STEP D] YouTube upload failed: {e}")

    video_id = response.get("id")
    print(f"  Video ID       : {video_id}")
    print(f"  Privacy        : {privacy_status}")
    if video_id:
        url = (
            f"https://www.youtube.com/shorts/{video_id}"
            if add_shorts_tag else f"https://youtu.be/{video_id}"
        )
        print(f"  URL            : {url}")
    print("[OK] Step D complete.\n")
    return response


def run_upload_only(args: argparse.Namespace) -> None:
    video_path = Path(args.upload_file)
    if not video_path.is_file():
        sys.exit(f"[ERROR] --upload_file path does not exist: {video_path}")

    title = args.title or video_path.stem.replace("_", " ").title()
    description = args.description or ""

    banner(f"UPLOAD-ONLY MODE :: {video_path.name}")
    print(f"  File           : {video_path}")
    print(f"  Title          : {title}")
    print(f"  Privacy        : {args.privacy}")
    print()

    response = step_d_publish_video(
        str(video_path), title, description, args.privacy
    )

    banner("UPLOAD COMPLETE")
    vid = response.get("id")
    print(f"  YouTube Video  : {vid}")
    if vid:
        print(f"  Shorts URL     : https://www.youtube.com/shorts/{vid}")
    print(BAR)


def run_full_pipeline(args: argparse.Namespace) -> None:
    if not args.profile:
        sys.exit(
            "[ERROR] --profile is required when running the full pipeline. "
            "(Provide --upload_file to skip generation and upload an existing file.)"
        )

    config = load_config(CONFIG_PATH)
    profile = resolve_profile(config, args.profile)
    print_profile_summary(args.profile, profile)
    print()

    if args.script_file:
        sp = Path(args.script_file)
        if not sp.is_file():
            sys.exit(f"[ERROR] --script_file not found: {sp}")
        try:
            script_data = json.loads(sp.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            sys.exit(f"[ERROR] Invalid JSON in --script_file: {e}")
        print(f"[main] Loaded existing script from {sp}\n")
    else:
        script_data = step_a_generate_script(profile)

    if args.script_only:
        banner("SCRIPT-ONLY COMPLETE")
        print(f"  Profile        : {args.profile}")
        print(f"  Title          : {script_data.get('title')}")
        print(f"  Scenes         : {len(script_data.get('scenes', []))}")
        print(BAR)
        return

    assets = step_b_generate_visuals(script_data, profile, images_dir=args.images_dir)
    output_path = step_c_compile_video(script_data, profile, assets)

    publish_response = None
    if args.publish:
        orientation = str(profile.get("orientation", "portrait")).lower()
        is_short = orientation not in ("landscape", "horizontal", "16:9", "wide")

        hashtags = list(script_data.get("hashtags", []))
        if is_short and not any(h.lower() == "#shorts" for h in hashtags):
            hashtags = ["#shorts"] + hashtags

        blurb = (
            args.description
            or script_data.get("description")
            or script_data.get("voiceover_text")
            or ""
        )
        source_url = script_data.get("source_url", "")
        parts = [blurb]
        if source_url:
            parts.append(f"Source: {source_url}")
        if hashtags:
            parts.append(" ".join(hashtags))
        full_description = "\n\n".join(p for p in parts if p).strip()

        publish_response = step_d_publish_video(
            output_path,
            args.title or script_data.get("title") or "Untitled",
            full_description,
            args.privacy,
            tags=hashtags,
            add_shorts_tag=is_short,
        )

    banner("PIPELINE COMPLETE")
    print(f"  Profile        : {args.profile}")
    print(f"  Title          : {script_data.get('title')}")
    print(f"  Final Render   : {output_path}")
    if publish_response is not None:
        vid = publish_response.get("id")
        print(f"  YouTube Video  : {vid}")
        if vid:
            print(f"  Shorts URL     : https://www.youtube.com/shorts/{vid}")
    print(BAR)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Profile-Driven Media Engine - Master Orchestrator"
    )
    parser.add_argument(
        "--profile",
        required=False,
        help=(
            "Profile key defined under 'profiles' in config.json. "
            "Required for full pipeline; ignored in --upload_file mode."
        ),
    )
    parser.add_argument(
        "--upload_file",
        metavar="PATH",
        help=(
            "Upload-only mode: skip Groq/Pexels/MoviePy and upload this existing "
            ".mp4 directly to YouTube Shorts."
        ),
    )
    parser.add_argument(
        "--title",
        help=(
            "Override the YouTube video title. In upload-only mode, defaults "
            "to a humanized version of the filename."
        ),
    )
    parser.add_argument(
        "--description",
        help="Override the YouTube video description.",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="After rendering, upload the result to YouTube as a Short.",
    )
    parser.add_argument(
        "--images_dir",
        metavar="DIR",
        help=(
            "Directory of pre-made images (scene_0.png, ... or sorted files) to use "
            "for scenes; any missing scenes still auto-generate if AI image keys are set."
        ),
    )
    parser.add_argument(
        "--script_only",
        action="store_true",
        help="Run Step A only: save script JSON + scene image prompts to output/ and exit.",
    )
    parser.add_argument(
        "--script_file",
        metavar="PATH",
        help="Skip Step A and render using an existing script JSON produced by --script_only.",
    )
    parser.add_argument(
        "--privacy",
        choices=("public", "unlisted", "private"),
        default="public",
        help="YouTube privacy status (default: public). Applies to --publish and --upload_file.",
    )
    args = parser.parse_args()

    if args.upload_file:
        run_upload_only(args)
        return

    run_full_pipeline(args)


if __name__ == "__main__":
    main()
