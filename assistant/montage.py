"""Videoni ffmpeg bilan montaj qilish.

edit() oddiy montaj: jim joylarni kesadi va 9:16 vertikal qiladi.
render() rejissyor rejasini bajaradi: kesish, yaqinlashtirish, subtitr, sarlavha, rang, ovoz va musiqa.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .director import Plan, Word

log = logging.getLogger(__name__)

WIDTH, HEIGHT, FPS = 1080, 1920, 30
AUDIO_RATE = 48000
SILENCE_DB = -35
MIN_SILENCE = 0.8  # shundan qisqa tanaffus tabiiy, kesilmaydi
PAD = 0.2  # gap boshi va oxiri kesilib ketmasin
MIN_RESULT = 3.0
TIMEOUT = 30 * 60
FONT = Path(__file__).parent / "assets" / "Montserrat-ExtraBold.ttf"
PUNCH, DRIFT = 1.14, 0.10  # keskin yaqinlashtirish va sekin zoom kattaligi
HOOK_SECONDS = 3.0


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


async def _run(*args: str, cwd: Path | None = None) -> tuple[str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        cwd=str(cwd) if cwd else None)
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


# ---------------------------------------------------------------- rejissyor uchun material
async def frames(path: Path, times: list[float], width: int = 360) -> list[tuple[float, bytes]]:
    out: list[tuple[float, bytes]] = []
    with tempfile.TemporaryDirectory(prefix="kadr-") as tmp:
        for i, at in enumerate(times):
            file = Path(tmp) / f"{i}.jpg"
            await _run("ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1",
                       "-vf", f"scale={width}:-2", "-q:v", "5", str(file))
            if file.exists():
                out.append((at, file.read_bytes()))
    return out


async def speech_audio(path: Path) -> bytes:
    with tempfile.TemporaryDirectory(prefix="ovoz-") as tmp:
        file = Path(tmp) / "a.ogg"
        await _run("ffmpeg", "-v", "error", "-y", "-i", str(path), "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0",
                   "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "48k", str(file))
        return file.read_bytes()


# ---------------------------------------------------------------- rejani bo'laklarga aylantirish
@dataclass
class Piece:
    """Asl videodagi bo'lak va uning tayyor videodagi o'rni (hammasi kadrlarda)."""
    start: int
    end: int
    at: int
    zoom: str
    focus_x: float
    focus_y: float


def pieces(plan: Plan, silences: list[tuple[float, float]]) -> list[Piece]:
    out: list[Piece] = []
    at = 0
    for seg in plan.segments:
        parts, cur = [], seg.start
        # Nutqsiz videoda jimlik kesilmaydi: u yerda tasvir muhim
        for a, b in (silences if plan.words else []):
            a, b = max(a + 0.12, seg.start), min(b - 0.12, seg.end)
            if a <= seg.start + 0.13:
                a = seg.start
            if b - a < 0.35 or any(w.start < b and w.end > a for w in plan.words):
                continue
            if a - cur > 0.25:
                parts.append((cur, a))
            cur = b
        if seg.end - cur > 0.25:
            parts.append((cur, seg.end))
        for i, (a, b) in enumerate(parts):
            zoom = seg.zoom
            if len(parts) > 1 and zoom in ("none", "punch"):
                # Bir joydagi kesimlar sakrab ko'rinmasin: kadr kattaligi navbat bilan o'zgaradi
                zoom = ("none", "punch")[(i + (zoom == "punch")) % 2]
            first, last = round(a * FPS), round(b * FPS)
            if last - first < 6:
                continue
            out.append(Piece(first, last, at, zoom, seg.focus_x, seg.focus_y))
            at += last - first
    if not out:
        raise MontageError("Montaj rejasi bo'sh chiqdi.")
    return out


def place_words(words: list[Word], cut: list[Piece]) -> list[tuple[int, float, float]]:
    """(so'z raqami, tayyor videodagi boshlanishi, tugashi). Kesilgan so'zlar tushib qoladi."""
    out = []
    for i, w in enumerate(words):
        middle = (w.start + w.end) / 2 * FPS
        for p in cut:
            if p.start <= middle < p.end:
                a, b = max(w.start * FPS, p.start), min(w.end * FPS, p.end)
                out.append((i, (p.at + a - p.start) / FPS, (p.at + b - p.start) / FPS))
                break
    return out


# ---------------------------------------------------------------- subtitr va sarlavha (ASS)
def _ass_time(t: float) -> str:
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def _ass_text(text: str) -> str:
    text = re.sub(r"[ʻʼ‘`']", "’", text)  # shriftda bor tutuq belgisi
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _groups(placed: list[tuple[int, float, float]], words: list[Word]) -> list[list[tuple[int, float, float]]]:
    """Ekranda birga turadigan 1-4 so'z."""
    out: list[list[tuple[int, float, float]]] = []
    for item in placed:
        i, start, _ = item
        if out:
            last = out[-1]
            chars = sum(len(words[j].text) + 1 for j, *_ in last) + len(words[i].text)
            ended = words[last[-1][0]].text.endswith((".", "?", "!", ","))
            if len(last) < 4 and chars <= 24 and start - last[-1][2] < 0.5 and not ended and i == last[-1][0] + 1:
                last.append(item)
                continue
        out.append([item])
    return out


def _wrap(text: str, width: int) -> str:
    lines = [""]
    for word in text.split():
        if lines[-1] and len(lines[-1]) + 1 + len(word) > width:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    return "\\N".join(lines)


def subtitles(plan: Plan, cut: list[Piece]) -> str:
    total = (cut[-1].at + cut[-1].end - cut[-1].start) / FPS
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {WIDTH}", f"PlayResY: {HEIGHT}", "WrapStyle: 0",
        "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
        "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        # Pastki 480 piksel bo'sh: u yerda Instagram tugmalari va izoh turadi
        "Style: Sub,Montserrat ExtraBold,78,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,0,0,0,0,100,100,0,0,1,7,3,2,90,90,480,1",
        "Style: Hook,Montserrat ExtraBold,74,&H00101010,&H00101010,&H00FFFFFF,&H00FFFFFF,0,0,0,0,100,100,0,0,3,22,0,8,100,100,300,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    def event(style: str, start: float, end: float, text: str) -> None:
        lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},{style},,0,0,0,,{text}")

    if plan.hook:
        event("Hook", 0, min(HOOK_SECONDS, total), r"{\fad(0,200)\fscx80\fscy80\t(0,160,\fscx100\fscy100)}"
              + _wrap(_ass_text(plan.hook), 20))
    if plan.subtitles:
        groups = _groups(place_words(plan.words, cut), plan.words)
        for g, group in enumerate(groups):
            until = groups[g + 1][0][1] if g + 1 < len(groups) else total
            for n, (_, start, end) in enumerate(group):
                # Har so'z aytilganda sariq bo'ladi; keyingi so'zgacha matn ekranda turadi
                stop = group[n + 1][1] if n + 1 < len(group) else min(until, end + 0.35)
                if stop - start < 0.02:
                    continue
                text = []
                for m, (j, *_rest) in enumerate(group):
                    word = _ass_text(plan.words[j].text).upper()
                    if m == n:
                        size = 116 if j in plan.key_words else 106
                        word = rf"{{\c&H00D4FF&\fscx{size}\fscy{size}}}{word}{{\r}}"
                    text.append(word)
                pop = r"{\fscx92\fscy92\t(0,90,\fscx100\fscy100)}" if n == 0 and len(group) > 1 else ""
                event("Sub", start, stop, pop + " ".join(text))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- tasvir va ovoz filtrlari
LOOKS = {
    "natural": "eq=contrast=1.04:saturation=1.07",
    "warm": "colorbalance=rm=0.05:bm=-0.05:rh=0.03:bh=-0.03,eq=contrast=1.04:saturation=1.10",
    "cool": "colorbalance=rm=-0.04:bm=0.05:bh=0.03,eq=contrast=1.05:saturation=1.02",
    "vivid": "eq=contrast=1.08:saturation=1.28",
    "cinematic": "curves=all='0/0.02 0.25/0.21 0.75/0.79 1/0.98',colorbalance=rs=-0.04:bs=0.05:rh=0.05:bh=-0.05,vignette=PI/7",
    "bw": "hue=s=0,eq=contrast=1.12",
}


def _sum(cut: list[Piece], var: str, value) -> str:
    """Har bo'lak uchun o'z qiymati bo'lgan ffmpeg ifodasi."""
    return "+".join(f"between({var},{p.at},{p.at + p.end - p.start - 1})*({value(p)})" for p in cut)


def _zoom(p: Piece) -> str:
    n = max(1, p.end - p.start - 1)
    return {"punch": f"{PUNCH}", "slow_in": f"1+{DRIFT}*(on-{p.at})/{n}",
            "slow_out": f"{1 + DRIFT}-{DRIFT}*(on-{p.at})/{n}"}.get(p.zoom, "1")


def _render_video(info: Info, plan: Plan, cut: list[Piece]) -> str:
    keep = "+".join(f"between(n,{p.start},{p.end - 1})" for p in cut)
    video = f"[0:v:0]fps={FPS}:start_time=0,select='{keep}',setpts=N/{FPS}/TB"
    ratio, target = info.width / info.height, WIDTH / HEIGHT
    if ratio <= target + 0.02 and ratio > target - 0.12:  # deyarli tik: ozgina qirqiladi
        video += f",scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT}"
    elif plan.framing == "fill" and ratio > target:
        center = _sum(cut, "n", lambda p: f"{p.focus_x:.3f}")
        video += f",scale=-2:{HEIGHT},crop={WIDTH}:{HEIGHT}:x='clip(iw*({center})-ow/2,0,iw-ow)':y=0"
    else:
        video += (f",split[a][b];[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
                  f"boxblur=12:2,eq=brightness=-0.08,scale={WIDTH}:{HEIGHT}[bg];"
                  f"[b]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease[fg];"
                  f"[bg][fg]overlay=(W-w)/2:(H-h)/2")
    video += f",setsar=1,{LOOKS[plan.look]}"
    if any(p.zoom != "none" for p in cut):
        # "fill" da kadr allaqachon obyekt atrofidan qirqilgan
        filled = plan.framing == "fill" and ratio > target
        fx = _sum(cut, "on", lambda p: "0.5" if filled else f"{p.focus_x:.3f}")
        fy = _sum(cut, "on", lambda p: f"{p.focus_y:.3f}")
        if any(p.zoom.startswith("slow") for p in cut):  # kattalashtirilmasa, sekin zoom titraydi
            video += f",scale={WIDTH * 3 // 2}:{HEIGHT * 3 // 2}:flags=bilinear"
        video += (f",zoompan=z='{_sum(cut, 'on', _zoom)}'"
                  f":x='clip(iw*({fx})-iw/zoom/2,0,iw-iw/zoom)':y='clip(ih*({fy})-ih/zoom/2,0,ih-ih/zoom)'"
                  f":d=1:s={WIDTH}x{HEIGHT}:fps={FPS}")
    return video + ",ass=matn.ass:fontsdir=.,format=yuv420p[v]"


def _render_audio(info: Info, plan: Plan, cut: list[Piece], music: bool) -> str | None:
    total = (cut[-1].at + cut[-1].end - cut[-1].start) / FPS
    step = AUDIO_RATE // FPS
    voice = None
    if info.has_audio:
        keep = "+".join(f"between(n,{p.start},{p.end - 1})" for p in cut)
        voice = (f"[0:a:0]aresample={AUDIO_RATE}:async=1:first_pts=0,asetnsamples=n={step}:p=0,aselect='{keep}',"
                 "asetpts=N/SR/TB,aformat=channel_layouts=stereo")
        if plan.words:  # nutqni tozalash: past g'uvillash, shovqin, notekis balandlik
            voice += ",highpass=f=80,afftdn=nr=10:nf=-40,acompressor=threshold=-20dB:ratio=3:attack=10:release=200"
    song = (f"[1:a]aresample={AUDIO_RATE},aformat=channel_layouts=stereo,atrim=0:{total:.3f},afade=t=in:d=0.4,"
            f"afade=t=out:st={max(0.0, total - 1.5):.3f}:d=1.5") if music else None
    # aresample: loudnorm 192 kHz qaytaradi
    finish = f"loudnorm=I=-14:TP=-1.5:LRA=11,aresample={AUDIO_RATE}[a]"
    if voice and song:
        if not plan.words:  # nutqsiz: musiqa asosiy, muhit ovozi orqada
            return (f"{voice},volume=0.35[v0];{song}[m0];"
                    f"[v0][m0]amix=inputs=2:duration=longest:normalize=0,{finish}")
        return (f"{voice},asplit[v0][key];{song},volume=0.22[m0];"
                "[m0][key]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[m1];"
                f"[v0][m1]amix=inputs=2:duration=first:normalize=0,{finish}")
    if voice or song:
        return f"{voice or song},{finish}"
    return None


async def render(src: Path, dst: Path, plan: Plan, music: bytes | None = None) -> Result:
    info = await probe(src)
    silences = await find_silences(src, info.duration) if info.has_audio and plan.words else []
    cut = pieces(plan, silences)
    # Fayllar vaqtinchalik papkada nisbiy nom bilan: ffmpeg filtrida yo'lni ekranlash kerak bo'lmaydi
    with tempfile.TemporaryDirectory(prefix="montaj-") as tmp:
        folder = Path(tmp)
        shutil.copy(FONT, folder / FONT.name)
        (folder / "matn.ass").write_text(subtitles(plan, cut), encoding="utf-8")
        args = ["ffmpeg", "-hide_banner", "-nostats", "-y", "-i", str(src.resolve())]
        if music:
            (folder / "musiqa.mp3").write_bytes(music)
            args += ["-stream_loop", "-1", "-i", "musiqa.mp3"]
        filters, audio = _render_video(info, plan, cut), _render_audio(info, plan, cut, bool(music))
        if audio:
            filters += ";" + audio
        args += ["-filter_complex", filters, "-map", "[v]"]
        if audio:
            args += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k", "-shortest"]
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-maxrate", "10M", "-bufsize", "20M",
                 "-threads", "2", "-movflags", "+faststart", str(dst.resolve())]
        try:
            await _run(*args, cwd=folder)
            result = await probe(dst)
        except BaseException:
            dst.unlink(missing_ok=True)
            raise
    return Result(result.duration, max(0.0, info.duration - result.duration))
