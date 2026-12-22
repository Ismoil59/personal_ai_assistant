"""Ijodiy montaj: reja, subtitr, haqiqiy render va botdagi oqim (soxta Claude va ElevenLabs bilan)."""
import asyncio
import json
import subprocess

import httpx
import pytest

from assistant import director, ig_posting, montage
from assistant.director import Word
from assistant.llm import ClaudeError
from assistant.voice import ElevenLabs, VoiceError
from tests.test_instagram import bot, files_left, jpeg, message, send  # noqa: F401

WORDS = [Word("Salom", 0.5, 1.0), Word("dostlar.", 1.0, 1.5), Word("Mana", 3.5, 4.0), Word("mahsulot", 4.0, 4.8)]


def seg(start, end, zoom="none", x=0.5):
    return {"start": start, "end": end, "zoom": zoom, "focus_x": x, "focus_y": 0.4}


def raw(*segments, **kw):
    return {"concept": "Eng kuchli joydan boshladim.", "segments": list(segments), "framing": "blur", "hook": "", "subtitles": True,
            "word_fixes": [], "key_words": [], "look": "natural", "music": "", "caption": "Yangi mahsulot! #yangi", **kw}


def test_plan_is_made_safe():
    plan = director.parse_plan(
        raw(seg(3.9, 99, "uchish", 7), seg(-5, 1.1), seg(1.0, 1.2), word_fixes=[{"index": 1, "text": "do'stlar."},
                                                                             {"index": 99, "text": "x"}]), WORDS, 6.0)
    a, b = plan.segments
    assert (a.start, a.end) == (0.0, 1.0)  # "dostlar." o'rtasidan kesilmaydi
    assert b.start == 4.0 and b.end == 6.0 and b.zoom == "none" and b.focus_x == 1.0
    assert plan.words[1].text == "do'stlar." and WORDS[1].text == "dostlar."
    with pytest.raises(ValueError):
        director.parse_plan(raw(seg(0, 1)), WORDS, 6.0)


def test_pauses_are_cut_but_words_are_kept_in_sync():
    plan = director.parse_plan(raw(seg(0.4, 5.0)), WORDS, 6.0)
    cut = montage.pieces(plan, [(1.5, 3.5), (0.9, 1.1)])  # ikkinchisi so'z ustida: kesilmaydi
    assert [(p.start, p.end, p.zoom) for p in cut] == [(12, 49, "none"), (101, 150, "punch")]
    placed = montage.place_words(WORDS, cut)
    assert placed[2][1] == pytest.approx((49 - 12) / 30 + 3.5 - 101 / 30, abs=0.001)


def test_subtitles_hide_ass_codes():
    plan = director.parse_plan(raw(seg(0, 6), hook=r"{\b1}Zo'r"), [Word(r"{\an8}hop", 1, 2)], 6.0)
    text = montage.subtitles(plan, montage.pieces(plan, []))
    assert r"\an8" not in text and "Zo’r" in text


def test_request_shows_words_with_numbers():
    content = director.request(frames=[(1.0, b"x")], words=WORDS, duration=6, size=(1920, 1080), kind="story",
                               max_seconds=58, wish="musiqasiz")
    assert content[1]["type"] == "image"
    assert "[0.5-1.5] 0:Salom 1:dostlar.\n[3.5-4.8] 2:Mana" in content[-1]["text"]
    assert "yotiq" in content[-1]["text"] and "musiqasiz" in content[-1]["text"]


def make_video(path, size, audio=True):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=s={size}:r=30:d=6"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "aevalsrc='if(between(t,1.5,3.5),0,sin(2764*t)/2)':d=6"]
    subprocess.run([*cmd, "-preset", "ultrafast", str(path)], check=True)
    return path


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)], check=True, capture_output=True)
    return {s["codec_type"]: s for s in json.loads(out.stdout)["streams"]}


@pytest.mark.skipif(not montage.available(), reason="ffmpeg yo'q")
@pytest.mark.parametrize("size,audio,music,change", [
    ("320x180", True, True, {"framing": "fill", "look": "cinematic", "hook": "Sarlavha"}),
    ("180x320", True, False, {"look": "warm"}),
    ("320x180", False, True, {"look": "bw"}),
])
def test_real_render(tmp_path, size, audio, music, change):
    src, dst = make_video(tmp_path / "a.mp4", size, audio), tmp_path / "b.mp4"
    song = tmp_path / "m.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=300:d=2", str(song)], check=True)
    plan = director.parse_plan(raw(seg(0.3, 2, "slow_in"), seg(3, 5, "punch", 0.8), **change), WORDS if audio else [], 6.0)
    result = asyncio.run(montage.render(src, dst, plan, song.read_bytes() if music else None))
    out = streams(dst)
    assert (out["video"]["width"], out["video"]["height"], out["video"]["pix_fmt"]) == (1080, 1920, "yuv420p")
    assert float(out["audio"]["duration"]) == pytest.approx(float(out["video"]["duration"]), abs=0.05)
    assert 2.5 < result.duration < 4


# ---------------------------------------------------------------- ElevenLabs so'rovlari
def test_elevenlabs_words_and_music():
    seen = []

    def reply(request):
        seen.append(request)
        if request.url.path.endswith("/music"):
            return httpx.Response(200, content=b"mp3") if len(seen) < 3 else httpx.Response(402, text="limit")
        return httpx.Response(200, json={"words": [
            {"text": "Salom", "start": 0.1, "end": 0.5, "type": "word"}, {"text": " ", "start": 0.5, "end": 0.6, "type": "spacing"}]})
    v = ElevenLabs("x", None, "", "scribe_v3", "uz")
    v.http = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    assert asyncio.run(v.transcribe_words(b"a")) == [Word("Salom", 0.1, 0.5)]
    assert asyncio.run(v.compose_music("lo-fi", 4)) == b"mp3"
    body = json.loads(seen[1].content)
    assert body["force_instrumental"] and body["music_length_ms"] == 10000
    with pytest.raises(VoiceError):
        asyncio.run(v.compose_music("lo-fi", 4))


# ---------------------------------------------------------------- bot oqimi
@pytest.fixture
def studio(bot, monkeypatch):  # noqa: F811
    bot.requests, bot.songs, bot.plans, bot.rendered, bot.listened = [], [], [], [], 0

    async def plan_montage(content):
        bot.requests.append(content[-1]["text"])
        return bot.plans.pop(0)

    async def photo_caption(data):
        return "Rasm izohi"

    async def rewrite_caption(caption, wish):
        return f"{caption} | {wish}"

    async def transcribe_words(audio):
        bot.listened += 1
        return WORDS

    async def compose_music(prompt, seconds):
        bot.songs.append(prompt)
        return b"mp3"

    async def probe(path):
        return montage.Info(6.0, 1920, 1080, True)

    async def frames(path, times):
        return [(1.0, b"x")]

    async def speech_audio(path):
        return b"ogg"

    async def render(src, dst, plan, music):
        bot.rendered.append((plan, music))
        dst.write_bytes(b"ijodiy")
        return montage.Result(5.0, 1.0)

    async def edit(src, dst):
        dst.write_bytes(b"oddiy")
        return montage.Result(5.0, 1.0)
    for f in (plan_montage, photo_caption, rewrite_caption):
        monkeypatch.setattr(bot.claude, f.__name__, f, raising=False)
    for f in (transcribe_words, compose_music):
        monkeypatch.setattr(bot.voice, f.__name__, f, raising=False)
    for f in (probe, frames, speech_audio, render, edit):
        monkeypatch.setattr(ig_posting.montage, f.__name__, f)
    monkeypatch.setattr(ig_posting.montage, "available", lambda: True)
    return bot


def video(text=""):
    return message(b"asl", text, "video/mp4", photo=False, duration=6)


def test_creative_edit_with_music_and_caption(studio):
    studio.plans = [raw(seg(0, 5), music="lo-fi beat")]
    send(studio, video("post"))
    said = "\n".join(t for t, _ in studio.bot.sent)
    assert "Eng kuchli joydan" in said and "musiqa" in said and "Yangi mahsulot! #yangi" in said
    assert not studio.meta.containers  # tasdiqsiz joylanmaydi
    send(studio, message(text="ha"))
    assert studio.meta.fetched[0].content == b"ijodiy"
    assert studio.meta.containers[0]["caption"] == "Yangi mahsulot! #yangi" and not files_left(studio)


def test_owner_caption_wins(studio):
    studio.plans = [raw(seg(0, 5))]
    send(studio, video("post: O'zim yozdim"), message(text="ha"))
    assert studio.meta.containers[0]["caption"] == "O'zim yozdim"


def test_music_can_be_off_or_fail(studio, monkeypatch):
    async def broken(prompt, seconds):
        raise VoiceError("402")
    monkeypatch.setattr(studio.voice, "compose_music", broken)
    studio.plans = [raw(seg(0, 5), music="lo-fi")]
    send(studio, video("story"))
    assert studio.rendered[0][1] is None and any("Musiqa yaratib bo'lmadi" in t for t, _ in studio.bot.sent)


def test_reedit_uses_wish_and_does_not_listen_again(studio):
    studio.plans = [raw(seg(0, 5), music="lo-fi"), raw(seg(0, 4))]
    send(studio, video("post"))
    (draft_id, _), = studio.store.pending_drafts("instagram")
    asyncio.run(studio._run_intent({"action": "edit_instagram", "draft_id": draft_id, "task": "musiqasiz qil"}, ""))
    assert "musiqasiz qil" in studio.requests[1] and "lo-fi" in studio.requests[1] and studio.listened == 1
    assert len(studio.rendered) == 2 and len(files_left(studio)) == 2  # asl va oxirgi montaj


def test_failed_reedit_keeps_previous_video(studio, monkeypatch):
    studio.plans = [raw(seg(0, 5))]
    send(studio, video("post"))
    (draft_id, before), = studio.store.pending_drafts("instagram")
    asyncio.run(studio.reedit_instagram(draft_id, "boshqacha"))  # reja qolmagan: xato
    (_, after), = studio.store.pending_drafts("instagram")
    assert after["file"] == before["file"] and after["stage"] == "ig_confirm"
    send(studio, message(text="ha"))
    assert studio.meta.fetched[0].content == b"ijodiy"


def test_director_failure_falls_back_to_simple_edit(studio, monkeypatch):
    async def broken(content):
        raise ClaudeError("limit")
    monkeypatch.setattr(studio.claude, "plan_montage", broken)
    send(studio, video("post"), message(text="ha"))
    assert studio.meta.fetched[0].content == b"oddiy"


def test_caption_can_be_rewritten(studio):
    studio.plans = [raw(seg(0, 5))]
    send(studio, video("post"))
    (draft_id, _), = studio.store.pending_drafts("instagram")
    asyncio.run(studio._run_intent({"action": "caption_instagram", "draft_id": draft_id, "task": "qisqartir"}, ""))
    assert "| qisqartir" in studio.bot.sent[-1][0]
    send(studio, message(text="izoh:"), message(text="ha"))
    assert "caption" not in studio.meta.containers[0]


def test_photo_post_gets_a_caption(studio):
    send(studio, message(jpeg(), "post"), message(text="ha"))
    assert studio.meta.containers[0]["caption"] == "Rasm izohi"


def test_story_switched_to_post_keeps_written_caption(studio):
    studio.plans = [raw(seg(0, 5))]
    send(studio, video("story"), message(text="post"), message(text="ha"))
    assert studio.meta.containers[0]["caption"] == "Yangi mahsulot! #yangi" and len(studio.rendered) == 1
