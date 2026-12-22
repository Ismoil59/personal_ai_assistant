"""Video montaji, tasdiqlash va aytilgan vaqtda joylash."""
import asyncio
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from assistant import ig_posting, montage
from assistant import instagram as ig
from tests.test_instagram import bot, files_left, jpeg, message, send  # noqa: F401

TZ = ZoneInfo("Asia/Tashkent")
NOW = datetime(2026, 12, 22, 15, 0, tzinfo=TZ)


@pytest.mark.parametrize("text,expected", [
    ("18:00", "2026-12-22 18:00"), ("9:00 da", "2026-12-23 09:00"), ("ertaga soat 9:30 da joyla", "2026-12-23 09:30"),
    ("indinga 10:00", "2026-12-24 10:00"), ("25.12 18:00", "2026-12-25 18:00"), ("5.01 08:00", "2027-01-05 08:00"),
    ("bugun 10:00", "2026-12-22 10:00"), ("25:00", None), ("kechqurun 7 da", None), ("18:00 da majlis bor", None),
])
def test_parse_when(text, expected):
    at = ig.parse_when(text, NOW)
    assert (at.strftime("%Y-%m-%d %H:%M") if at else None) == expected


def test_split_when_keeps_captions_that_mention_time():
    assert ig.split_when("ertaga 18:00: Yangi", NOW)[1] == "Yangi"
    assert ig.split_when("20:00 da ochilamiz", NOW) == (None, "20:00 da ochilamiz")


def test_keep_segments():
    silences = [(0.0, 2.0), (4.0, 7.0), (12.0, 14.0)]
    keep = montage.keep_segments(silences, 14.0)
    assert [(round(a, 1), round(b, 1)) for a, b in keep] == [(1.8, 4.2), (6.8, 12.2)]
    assert montage.keep_segments([], 5.0) == [(0.0, 5.0)]
    assert montage.keep_segments([(0.0, 60.0)], 60.0) == [(0.0, 60.0)]  # butunlay jim video kesilmaydi


@pytest.mark.skipif(not montage.available(), reason="ffmpeg yo'q")
@pytest.mark.parametrize("size,audio", [("320x180", True), ("180x320", True), ("320x180", False)])
def test_real_edit(tmp_path, size, audio):
    src, dst = tmp_path / "a.mp4", tmp_path / "b.mp4"
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s={size}:r=25:d=8"]
    if audio:  # 0-2 va 5-8 soniyada ovoz, o'rtasi jim
        cmd += ["-f", "lavfi", "-i", "aevalsrc='if(between(t,2,5),0,sin(2764*t)/2)':d=8"]
    subprocess.run([*cmd, str(src)], check=True)
    result = asyncio.run(montage.edit(src, dst))
    out = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(dst)],
                                    check=True, capture_output=True).stdout)["streams"]
    video = next(s for s in out if s["codec_type"] == "video")
    assert (video["width"], video["height"], video["codec_name"], video["pix_fmt"]) == (1080, 1920, "h264", "yuv420p")
    assert result.duration == pytest.approx(5.4 if audio else 8, abs=0.1)
    if audio:
        sound = next(s for s in out if s["codec_type"] == "audio")
        assert float(sound["duration"]) == pytest.approx(float(video["duration"]), abs=0.05)
    assert dst.read_bytes().index(b"moov") < dst.read_bytes().index(b"mdat")


# ---------------------------------------------------------------- bot oqimi (soxta montaj)
@pytest.fixture
def editor(bot, monkeypatch):  # noqa: F811
    async def edit(src: Path, dst: Path):
        shutil.copy(src, dst)
        dst.write_bytes(b"montaj")
        return montage.Result(bot.edited_duration, 4.0)

    async def probe(path):
        return montage.Info(90, 1, 1, True)
    bot.edited_duration = 30
    monkeypatch.setattr(ig_posting.montage, "available", lambda: True)
    monkeypatch.setattr(ig_posting.montage, "edit", edit)
    monkeypatch.setattr(ig_posting.montage, "probe", probe)
    return bot


def video(text="", duration=90):
    return message(b"asl", text, "video/mp4", photo=False, duration=duration)


def scheduled(a):
    return a.store.pending_drafts("ig_scheduled")


def move_to_past(a, **ago):
    (draft_id, payload), = scheduled(a)
    payload["when"] = (datetime.now(timezone.utc) - timedelta(**ago)).isoformat()
    a.store.update_draft(draft_id, payload)


def test_video_is_edited_shown_and_published_now(editor):
    send(editor, video("story"))
    assert editor.bot.files[0][0].count("-montaj-") and not editor.meta.containers
    assert "4 soniya jim joy" in "".join(t for t, _ in editor.bot.sent)
    send(editor, message(text="ha"))
    assert editor.meta.fetched[0].content == b"montaj" and editor.meta.published == 1
    assert not files_left(editor)


def test_approved_video_waits_for_its_time(editor):
    send(editor, video("post: Yangi"), message(text="ha, ertaga 18:00"))
    assert "Rejalashtirildi" in editor.bot.sent[-1][0] and "18:00" in editor.bot.sent[-1][0]
    asyncio.run(editor.instagram_schedule_tick())
    assert not editor.meta.containers
    move_to_past(editor, minutes=1)
    asyncio.run(editor.instagram_schedule_tick())
    asyncio.run(editor.instagram_schedule_tick())
    assert editor.meta.published == 1 and editor.meta.containers[0]["caption"] == "Yangi"


def test_time_in_caption_still_needs_yes(editor):
    send(editor, video("post ertaga 18:00: Yangi"))
    assert "18:00" in editor.bot.sent[-1][0] and not scheduled(editor)
    send(editor, message(text="ha"))
    (_, payload), = scheduled(editor)
    assert payload["caption"] == "Yangi"


def test_late_post_is_asked_again(editor):
    send(editor, video("story"), message(text="18:00"))
    move_to_past(editor, hours=2)
    asyncio.run(editor.instagram_schedule_tick())
    assert "o'chiq bo'lgani" in editor.bot.sent[-1][0] and not editor.meta.containers and not scheduled(editor)


def test_scheduled_file_survives_cleanup(editor):
    import os
    send(editor, video("story"), message(text="ertaga 18:00"))
    for f in files_left(editor):
        os.utime(f, (0, 0))
    editor._ig_cleanup()
    assert len(files_left(editor)) == 2


def test_too_long_after_edit_offers_post(editor):
    editor.edited_duration = 80
    send(editor, video("story"))
    assert "60 soniya" in editor.bot.sent[-1][0] and editor.bot.sent[-1][1]
    send(editor, message(text="post"), message(text="ha"))
    assert editor.meta.containers[0]["media_type"] == "REELS" and len(editor.bot.files) == 1  # qayta montaj yo'q


def test_original_video_can_be_used(editor):
    send(editor, video("post"))
    (draft_id, _), = editor.store.pending_drafts("instagram")
    asyncio.run(editor.use_original_video(draft_id))
    send(editor, message(text="ha"))
    assert editor.meta.fetched[0].content == b"asl"


def test_failed_edit_falls_back_to_original(editor, monkeypatch):
    async def broken(src, dst):
        raise montage.MontageError("Videoni qayta ishlab bo'lmadi.")
    monkeypatch.setattr(ig_posting.montage, "edit", broken)
    send(editor, video("post"), message(text="ha"))
    assert editor.meta.fetched[0].content == b"asl"


def test_cancel_while_editing(editor, monkeypatch):
    async def slow(src, dst):
        (draft_id, _), = editor.store.pending_drafts("instagram")
        await editor.cancel_instagram(draft_id)
        dst.write_bytes(b"x")
        return montage.Result(5, 0)
    monkeypatch.setattr(ig_posting.montage, "edit", slow)
    send(editor, video("story"))
    assert not editor.bot.files and not files_left(editor)


def test_claude_schedules_and_cancels(editor):
    send(editor, video("story"))
    (draft_id, _), = editor.store.pending_drafts("instagram")
    assert f"Instagram {draft_id} (story, video, egasining" in editor._pending_text()
    day = (datetime.now(TZ) + timedelta(days=1)).strftime("%Y-%m-%d")

    async def run():
        intent = {"action": "schedule_instagram", "draft_id": draft_id}
        await editor._run_intent({**intent, "send_date": "", "send_time": ""}, "")
        assert not scheduled(editor) and not editor.meta.containers  # vaqtsiz bo'lsa joylamaydi
        await editor._run_intent({**intent, "send_date": day, "send_time": "19:00"}, "")
        assert f"{day} 19:00" in editor._pending_text()
        await editor._run_intent({"action": "cancel_draft", "draft_id": draft_id}, "")
        assert not scheduled(editor)
    asyncio.run(run())


def test_photo_can_be_scheduled(bot):  # noqa: F811
    send(bot, message(jpeg(), "story 18:00 da"), message(text="ha"))
    assert len(scheduled(bot)) == 1
