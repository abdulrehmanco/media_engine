import asyncio
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional

import edge_tts
import imageio_ffmpeg


class VideoCompiler:
    """
    ffmpeg-based renderer (fast, low-memory, high quality).

    Per scene: edge-tts voice (with word timings) + one stock clip/image, encoded
    to a normalized temp file ONE AT A TIME (bounded memory). Scenes are then
    concatenated (stream copy) and muxed with the voiceover + optional music.
    Subtitles are burned via a generated .ass file only when the profile enables
    them (Shorts yes, long-form no). No moviepy, no whisper/torch.
    """

    FPS = 30
    CODEC = "libx264"
    CRF = "20"                 # visually crisp; fixes the low-bitrate "noise"
    SCENE_PRESET = "veryfast"
    FINAL_PRESET = "medium"
    AUDIO_CODEC = "aac"
    AUDIO_BITRATE = "192k"

    TARGET_WIDTH = 1080
    TARGET_HEIGHT = 1920

    MUSIC_DIR = Path("assets/audio/music")
    MUSIC_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
    MUSIC_VOLUME = "0.12"

    SUB_FONT_NAME = "Arial" if os.name == "nt" else "DejaVu Sans"
    SUB_COLOUR = "&H0000D7FF"       # ASS BGR: warm gold (#FFD700)
    SUB_OUTLINE = "&H00000000"      # black

    def __init__(self, output_dir: str = "output", work_dir: str = "output/_work") -> None:
        self.output_dir = Path(output_dir)
        self.work_dir = Path(work_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        self.target_w = self.TARGET_WIDTH
        self.target_h = self.TARGET_HEIGHT

    # ------------------------------------------------------------------ helpers
    def _set_orientation(self, profile_config: dict) -> None:
        orientation = str(profile_config.get("orientation", "portrait")).lower()
        if orientation in ("landscape", "horizontal", "16:9", "wide"):
            self.target_w, self.target_h = 1920, 1080
        else:
            self.target_w, self.target_h = 1080, 1920
        print(f"[compiler] Orientation: {orientation} -> {self.target_w}x{self.target_h}")

    def _subtitles_enabled(self, profile_config: dict) -> bool:
        if "subtitles" in profile_config:
            return bool(profile_config["subtitles"])
        return self.target_h > self.target_w  # default: on for vertical, off for landscape

    def _resolve_profile_name(self, profile_config: dict) -> str:
        explicit = profile_config.get("profile_name") or profile_config.get("profile_key")
        if explicit:
            return str(explicit)
        channel = profile_config.get("channel_name", "profile")
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", channel).strip("_").lower()
        return slug or "profile"

    def _discover_music(self) -> Optional[Path]:
        if not self.MUSIC_DIR.is_dir():
            return None
        tracks = sorted(
            f for f in self.MUSIC_DIR.iterdir()
            if f.is_file() and f.suffix.lower() in self.MUSIC_EXTS
        )
        return tracks[0] if tracks else None

    @staticmethod
    def _safe(s) -> str:
        """ASCII-safe string for the Windows console (filenames may hold emoji)."""
        return str(s).encode("ascii", "replace").decode("ascii")

    def _run(self, args: list, cwd: Optional[str] = None) -> None:
        cmd = [self.ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *args]
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(
                f"ffmpeg failed ({' '.join(str(a) for a in args[:8])} ...):\n"
                f"{proc.stderr[-1000:]}"
            )

    def _media_duration(self, path: Path) -> float:
        proc = subprocess.run([self.ffmpeg, "-i", str(path)], capture_output=True, text=True)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr)
        if not m:
            raise RuntimeError(f"Could not read duration of {path}")
        h, mn, s = m.groups()
        return int(h) * 3600 + int(mn) * 60 + float(s)

    # ------------------------------------------------------------------ tts
    async def _synth(self, text: str, voice: str, out_path: Path) -> List[dict]:
        """Synthesize one scene; capture timing boundaries (word or sentence)."""
        communicate = edge_tts.Communicate(text, voice)
        segments: List[dict] = []
        with open(out_path, "wb") as f:
            async for chunk in communicate.stream():
                t = chunk.get("type")
                if t == "audio":
                    f.write(chunk["data"])
                elif t in ("WordBoundary", "SentenceBoundary"):
                    start = chunk["offset"] / 1e7
                    end = (chunk["offset"] + chunk["duration"]) / 1e7
                    segments.append({"text": chunk.get("text", ""), "start": start, "end": end})
        return segments

    @staticmethod
    def _segments_to_words(segments: List[dict]) -> List[dict]:
        """Split each (word or sentence) segment into word-level timings.

        edge-tts emits SentenceBoundary in this version, so we distribute each
        sentence's time window across its words in proportion to word length -
        good enough for captions and needs no whisper.
        """
        words: List[dict] = []
        for seg in segments:
            toks = str(seg.get("text", "")).split()
            if not toks:
                continue
            span = max(seg["end"] - seg["start"], 0.01)
            total = sum(len(t) for t in toks) or 1
            acc = 0
            for t in toks:
                ws = seg["start"] + span * (acc / total)
                acc += len(t)
                we = seg["start"] + span * (acc / total)
                words.append({"text": t, "start": ws, "end": we})
        return words

    # ------------------------------------------------------------------ encode
    def _scale_crop_vf(self) -> str:
        return (
            f"scale={self.target_w}:{self.target_h}:"
            "force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={self.target_w}:{self.target_h},setsar=1,"
            f"fps={self.FPS},format=yuv420p"
        )

    def _image_ken_burns_vf(self, duration: float, scene_index: int) -> str:
        # 2.5x supersampling keeps zoompan sub-pixel smooth; centered-only zoom
        # prevents the sideways camera shake caused by horizontal panning.
        sw = int(self.target_w * 2.5)
        sh = int(self.target_h * 2.5)
        frames = max(1, int(round(duration * self.FPS)))
        den = max(frames - 1, 1)
        if scene_index % 2 == 0:
            zp = f"z='1+0.07*(on/{den})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        else:
            zp = f"z='1.07-0.07*(on/{den})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        return (
            f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={sw}:{sh},setsar=1,"
            f"zoompan={zp}:d={frames}:fps={self.FPS}:s={self.target_w}x{self.target_h},"
            "format=yuv420p"
        )

    def _encode_scene(self, asset: dict, duration: float, out: Path, scene_index: int = 0) -> None:
        if asset.get("type") == "video":
            vf = self._scale_crop_vf()
            base = ["-t", f"{duration:.3f}", "-an", "-vf", vf,
                    "-c:v", self.CODEC, "-crf", self.CRF,
                    "-preset", self.SCENE_PRESET, "-pix_fmt", "yuv420p"]
            self._run(["-stream_loop", "-1", "-i", str(asset["path"]), *base, str(out)])
        else:  # image (Ken Burns motion)
            vf = self._image_ken_burns_vf(duration, scene_index)
            base = ["-t", f"{duration:.3f}", "-an", "-vf", vf,
                    "-c:v", self.CODEC, "-crf", self.CRF,
                    "-preset", self.SCENE_PRESET, "-pix_fmt", "yuv420p"]
            self._run(["-i", str(asset["path"]), *base, str(out)])

    def _concat(self, files: List[Path], out: Path, cwd: Path) -> None:
        listing = "".join(f"file '{Path(f).name}'\n" for f in files)
        (cwd / "concat_list.txt").write_text(listing, encoding="utf-8")
        # cwd is the work dir (so the list's basenames resolve); output must be absolute.
        self._run(["-f", "concat", "-safe", "0", "-i", "concat_list.txt",
                   "-c", "copy", str(Path(out).resolve())], cwd=str(cwd))

    # ------------------------------------------------------------------ subtitles
    @staticmethod
    def _group_words(words: List[dict], max_chars: int = 18, max_words: int = 3,
                     max_gap: float = 0.5) -> List[dict]:
        cues: List[dict] = []
        cur: List[dict] = []
        for w in words:
            if not w.get("text"):
                continue
            if cur:
                cur_text = " ".join(x["text"] for x in cur)
                gap = w["start"] - cur[-1]["end"]
                if (len(cur_text) + 1 + len(w["text"]) > max_chars
                        or len(cur) >= max_words or gap > max_gap):
                    cues.append({"text": " ".join(x["text"] for x in cur),
                                 "start": cur[0]["start"], "end": cur[-1]["end"]})
                    cur = []
            cur.append(w)
        if cur:
            cues.append({"text": " ".join(x["text"] for x in cur),
                         "start": cur[0]["start"], "end": cur[-1]["end"]})
        return cues

    @classmethod
    def _hex_to_ass_colour(cls, hex_color: Optional[str]) -> str:
        s = (hex_color or "").strip().lstrip("#")
        if len(s) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in s):
            rr, gg, bb = s[0:2], s[2:4], s[4:6]
            return f"&H00{bb.upper()}{gg.upper()}{rr.upper()}"
        return cls.SUB_COLOUR

    @staticmethod
    def _ass_time(t: float) -> str:
        h = int(t // 3600)
        m = int((t % 3600) // 60)
        s = t % 60
        return f"{h}:{m:02d}:{s:05.2f}"

    def _write_ass(self, cues: List[dict], path: Path, primary_colour: Optional[str] = None) -> None:
        fontsize = max(28, int(self.target_h * 0.035))
        marginv = int(self.target_h * 0.14)
        colour = primary_colour or self.SUB_COLOUR
        header = (
            "[Script Info]\n"
            "ScriptType: v4.00+\n"
            "WrapStyle: 2\n"
            f"PlayResX: {self.target_w}\nPlayResY: {self.target_h}\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, "
            "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
            "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding\n"
            f"Style: Default,{self.SUB_FONT_NAME},{fontsize},{colour},"
            f"{self.SUB_OUTLINE},&H00000000,-1,0,0,0,100,100,0,0,1,4,0,2,60,60,"
            f"{marginv},1\n\n"
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
            "Effect, Text\n"
        )
        lines = []
        for c in cues:
            txt = c["text"].strip().replace("{", "(").replace("}", ")")
            if c["end"] > c["start"] and txt:
                lines.append(
                    f"Dialogue: 0,{self._ass_time(c['start'])},{self._ass_time(c['end'])},"
                    f"Default,,0,0,0,,{txt.upper()}"
                )
        path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------ audio
    def _build_audio(self, scene_audio: List[Path], cwd: Path) -> Path:
        voice = cwd / "voice_full.mp3"
        self._concat(scene_audio, voice, cwd)
        music = self._discover_music()
        if music is None:
            print("[compiler] No music bed found; voiceover only.")
            return voice
        # Copy to an ASCII temp name (music filenames may contain emoji/spaces).
        bed = cwd / f"music_bed{music.suffix.lower()}"
        shutil.copyfile(music, bed)
        print(f"[compiler] Mixing music bed: {self._safe(music.name)} @ vol={self.MUSIC_VOLUME}")
        mixed = cwd / "audio_full.m4a"
        self._run([
            "-i", str(voice), "-stream_loop", "-1", "-i", str(bed),
            "-filter_complex",
            f"[1:a]volume={self.MUSIC_VOLUME}[m];"
            "[0:a][m]amix=inputs=2:duration=first:normalize=0[a]",
            "-map", "[a]", "-c:a", self.AUDIO_CODEC, "-b:a", self.AUDIO_BITRATE,
            str(mixed),
        ])
        return mixed

    # ------------------------------------------------------------------ main
    def compile_story(self, script_data: dict, profile_config: dict, assets: list) -> str:
        scenes = script_data.get("scenes") or []
        if not scenes:
            raise ValueError("script_data['scenes'] is empty - nothing to render.")
        if len(assets) != len(scenes):
            raise ValueError(f"assets ({len(assets)}) must match scenes ({len(scenes)}) 1:1.")
        voice = profile_config.get("voice_engine")
        if not voice:
            raise ValueError("profile_config['voice_engine'] is required.")

        self._set_orientation(profile_config)
        subs_on = self._subtitles_enabled(profile_config)
        name = self._resolve_profile_name(profile_config)
        work = self.work_dir
        print(f"[compiler] Subtitles: {'on' if subs_on else 'off'} | {len(scenes)} scenes")

        scene_audio: List[Path] = []
        scene_video: List[Path] = []
        all_segments: List[dict] = []
        cursor = 0.0
        try:
            # 1. Per-scene: TTS (+timings) -> duration -> encode video.
            for i, (scene, asset) in enumerate(zip(scenes, assets)):
                text = (scene.get("narration") or "").strip()
                if not text:
                    raise ValueError(f"scene {i} has empty narration.")
                a = work / f"{name}_a{i}.mp3"
                segs = asyncio.run(self._synth(text, voice, a))
                dur = self._media_duration(a)
                scene_audio.append(a)
                for s in segs:
                    all_segments.append({"text": s["text"],
                                         "start": s["start"] + cursor,
                                         "end": s["end"] + cursor})
                cursor += dur

                v = work / f"{name}_v{i}.mp4"
                self._encode_scene(asset, dur, v, scene_index=i)
                scene_video.append(v)
                print(f"[compiler] scene {i}: {asset.get('type')} -> {dur:.2f}s")

            # 2. Concat visuals (stream copy) + build audio track.
            visual = work / f"{name}_visual.mp4"
            self._concat(scene_video, visual, work)
            audio = self._build_audio(scene_audio, work)

            # 3. Mux (burn subtitles only if enabled).
            output_path = self.output_dir / f"{name}_render.mp4"
            if subs_on:
                cues = self._group_words(self._segments_to_words(all_segments))
                ass = work / "subs.ass"
                sub_colour = self._hex_to_ass_colour(profile_config.get("font_color"))
                self._write_ass(cues, ass, primary_colour=sub_colour)
                print(f"[compiler] Burning {len(cues)} subtitle cues.")
                self._run([
                    "-i", str(visual.resolve()), "-i", str(audio.resolve()),
                    "-vf", "subtitles=subs.ass",
                    "-c:v", self.CODEC, "-crf", self.CRF, "-preset", self.FINAL_PRESET,
                    "-pix_fmt", "yuv420p", "-c:a", self.AUDIO_CODEC,
                    "-b:a", self.AUDIO_BITRATE, "-shortest", str(output_path.resolve()),
                ], cwd=str(work))
            else:
                self._run([
                    "-i", str(visual), "-i", str(audio), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", self.AUDIO_CODEC, "-b:a", self.AUDIO_BITRATE,
                    "-shortest", str(output_path),
                ])
            print(f"[compiler] Rendered -> {output_path}")
            return str(output_path)
        finally:
            for p in (*scene_audio, *scene_video):
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
            for extra in ("voice_full.mp3", "audio_full.m4a", "concat_list.txt", "subs.ass"):
                try:
                    (work / extra).unlink(missing_ok=True)
                except Exception:
                    pass
            for bed in work.glob("music_bed.*"):
                try:
                    bed.unlink(missing_ok=True)
                except Exception:
                    pass
            try:
                (work / f"{name}_visual.mp4").unlink(missing_ok=True)
            except Exception:
                pass


if __name__ == "__main__":
    print("VideoCompiler is ffmpeg-based. Run via: python main.py --profile <key>")
