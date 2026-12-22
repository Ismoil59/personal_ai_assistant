"""Videoni ffmpeg bilan oddiy montaj qilish: jim joylarni kesish va 9:16 vertikal ko'rinishga keltirish."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

WIDTH, HEIGHT, FPS = 1080, 1920, 30
AUDIO_RATE = 48000
SILENCE_DB = -35
MIN_SILENCE = 0.8  # shundan qisqa tanaffus tabiiy, kesilmaydi
PAD = 0.2  # gap boshi va oxiri kesilib ketmasin
MIN_RESULT = 3.0
TIMEOUT = 30 * 60


class MontageError(RuntimeError):
    pass


@dataclass
class Info:
    duration: float
    width: int
    height: int
    has_audio: bool


@dataclass
class Result:
    duration: float
    cut_seconds: float  # olib tashlangan jim joylar


def available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


async def _run(*args: str) -> tuple[str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), TIMEOUT)
    except asyncio.TimeoutError as e:
        raise MontageError("Montaj juda uzoq davom etdi.") from e
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    err_text = err.decode(errors="replace")
    if proc.returncode:
        log.warning("%s xatosi: %s", args[0], err_text[-1500:])
        raise MontageError("Videoni qayta ishlab bo'lmadi.")
    return out.decode(errors="replace"), err_text


async def probe(path: Path) -> Info:
    out, _ = await _run("ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path))
    data = json.loads(out)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if not video:
        raise MontageError("Faylda video yo'q.")
    w, h = video["width"], video["height"]
    rotation = next((x["rotation"] for x in video.get("side_data_list", []) if "rotation" in x), 0)
    if round(abs(float(rotation))) % 180 == 90:  # telefon videoni yonboshlatib yozadi
        w, h = h, w
    return Info(float(data["format"].get("duration") or 0), w, h,
                any(s["codec_type"] == "audio" for s in data["streams"]))


async def find_silences(path: Path, duration: float) -> list[tuple[float, float]]:
    _, err = await _run("ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0", "-af",
                        f"silencedetect=noise={SILENCE_DB}dB:d={MIN_SILENCE}", "-f", "null", "-")
    found: list[tuple[float, float]] = []
    start: float | None = None
    for name, value in re.findall(r"silence_(start|end): (-?[\d.]+)", err):
        if name == "start":
            start = max(0.0, float(value))
        elif start is not None:
            found.append((start, float(value)))
            start = None
    if start is not None:
        found.append((start, duration))
    return found


def keep_segments(silences: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    """Qoladigan bo'laklar. Chegaralar kadrga yaxlitlanadi: ovoz va tasvir bir xil uzunlikda kesiladi."""
    keep: list[tuple[float, float]] = []
    at = 0.0
    for start, end in silences:
        # Video boshi va oxiridagi jimlikda bir tomonda gap yo'q, u yerda tanaffus qoldirilmaydi
        cut_from = 0.0 if start <= 0.05 else start + PAD
        cut_to = duration if end >= duration - 0.05 else end - PAD
        cut_from, cut_to = round(cut_from * FPS) / FPS, round(cut_to * FPS) / FPS
        if cut_to - cut_from < 0.1:
            continue
        if cut_from > at:
            keep.append((at, cut_from))
        at = cut_to
    if duration - at > 0.1:
        keep.append((at, duration))
    if sum(b - a for a, b in keep) < MIN_RESULT:
        return [(0.0, duration)]  # deyarli hammasi jim: bu gapirilgan video emas, kesmaymiz
    return keep


def _filters(info: Info, keep: list[tuple[float, float]]) -> str:
    cutting = keep != [(0.0, info.duration)]
    # Yarim kadr siljish: chegaradagi kadr yaxlitlash xatosidan ikki tomonga tushib qolmasin
    half = 0.5 / FPS
    expr = "+".join(f"gte(t,{a - half:.4f})*lt(t,{b - half:.4f})" for a, b in keep)
    video = f"[0:v:0]fps={FPS}:start_time=0"
    if cutting:
        video += f",select='{expr}',setpts=N/{FPS}/TB"
    if abs(info.width / info.height - WIDTH / HEIGHT) < 0.02:
        video += f",scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT}"
    else:  # qirqmaymiz: bo'sh joy videoning xira nusxasi bilan to'ladi
        video += (f",split[a][b];[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
                  f"boxblur=12:2,scale={WIDTH}:{HEIGHT}[bg];"
                  f"[b]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease[fg];"
                  f"[bg][fg]overlay=(W-w)/2:(H-h)/2")
    video += ",setsar=1,format=yuv420p[v]"
    if not info.has_audio:
        return video
    # Ovoz bo'lagi aynan bitta kadrga teng, shuning uchun kesilganda tasvirdan siljimaydi
    audio = f"[0:a:0]aresample={AUDIO_RATE}:async=1:first_pts=0,asetnsamples=n={AUDIO_RATE // FPS}:p=0"
    if cutting:
        audio += f",aselect='{expr}',asetpts=N/SR/TB"
    return f"{video};{audio}[a_out]"


async def edit(src: Path, dst: Path) -> Result:
    info = await probe(src)
    silences = await find_silences(src, info.duration) if info.has_audio else []
    keep = keep_segments(silences, info.duration)
    args = ["ffmpeg", "-hide_banner", "-nostats", "-y", "-i", str(src), "-filter_complex", _filters(info, keep),
            "-map", "[v]"]
    if info.has_audio:
        args += ["-map", "[a_out]", "-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-maxrate", "8M", "-bufsize", "16M",
             "-threads", "2", "-movflags", "+faststart", str(dst)]
    try:
        await _run(*args)
        result = await probe(dst)
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    return Result(result.duration, max(0.0, info.duration - sum(b - a for a, b in keep)))
