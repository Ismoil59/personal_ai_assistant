"""Instagramga joylash: soxta Instagram API va haqiqiy fayl serveri bilan."""
import asyncio
import dataclasses
import io
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from assistant import ig_posting
from assistant import instagram as ig
from tests.test_pipeline import make


def jpeg(w=800, h=800, fmt="JPEG", mode="RGB"):
    buf = io.BytesIO()
    Image.new(mode, (w, h), "red").save(buf, fmt)
    return buf.getvalue()


class FakeMeta:
    """graph.instagram.com o'rnida: faylni havoladan rostdan ham yuklab oladi."""

    def __init__(self):
        self.containers, self.published, self.fetched = [], 0, []
        self.publish_error = None
        self.statuses = ["FINISHED"]
        self.refreshes = 0
        self.token_error, self.hosts = None, set()
        self.assigned, self.pages = [{"id": "17", "username": "dokon"}], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.url.host == "127.0.0.1":
            r = httpx.head(str(request.url))
            return httpx.Response(r.status_code, headers=r.headers)
        assert request.headers["authorization"].startswith("Bearer ")
        if path.endswith("/refresh_access_token"):
            self.refreshes += 1
            return httpx.Response(200, json={"access_token": "IG-new-token", "expires_in": 5183944})
        if self.token_error:
            return httpx.Response(400, json={"error": {"code": 190, "message": self.token_error}})
        self.hosts.add(request.url.host)
        if path.endswith("/me/assigned_instagram_accounts"):
            if self.assigned is None:
                return httpx.Response(400, json={"error": {"code": 100, "message": "nonexisting field"}})
            return httpx.Response(200, json={"data": self.assigned})
        if path.endswith("/me/accounts"):
            return httpx.Response(200, json={"data": self.pages})
        if path.endswith("/me"):
            return httpx.Response(200, json={"user_id": "17", "username": "dokon"})
        if path.endswith("/17/media"):
            body = json.loads(request.content)
            self.containers.append(body)
            self.fetched.append(httpx.get(body.get("image_url") or body["video_url"]))
            return httpx.Response(200, json={"id": "c1"})
        if path.endswith("/c1"):
            status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return httpx.Response(200, json={"status_code": status, "status": "Error: 2207026"})
        if path.endswith("/17/media_publish"):
            self.published += 1
            if self.publish_error:
                raise self.publish_error
            return httpx.Response(200, json={"id": "m1"})
        return httpx.Response(200, json={"permalink": "https://www.instagram.com/p/x/"})


class FakeBot:
    def __init__(self):
        self.sent, self.files = [], []

    async def send_message(self, peer, text, buttons=None):
        self.sent.append((text, buttons))

    async def send_file(self, peer, path, **kw):
        self.files.append((path, kw))


def message(data=None, text="", mime="image/jpeg", photo=True, duration=None, grouped=None):
    async def download_media(file):
        with open(file, "wb") as f:
            f.write(data)
    has = data is not None
    return SimpleNamespace(
        raw_text=text, photo=has and photo, gif=False, sticker=False, video_note=False, voice=None, audio=None,
        grouped_id=grouped, download_media=download_media,
        file=SimpleNamespace(mime_type=mime, size=len(data), duration=duration) if has else None)


@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.setattr(ig_posting.montage, "available", lambda: False)  # montaj test_montage.py da
    a = make(tmp_path)
    a.s = dataclasses.replace(a.s, instagram_token="IG-old-token", media_port=0)
    a.bot, a.meta, a.commands = FakeBot(), FakeMeta(), []

    async def handle_command(text, **kw):
        a.commands.append(text)
    a.handle_command = handle_command
    a._init_instagram()
    a.instagram.http = httpx.AsyncClient(transport=httpx.MockTransport(a.meta))
    a.instagram.POLL_DELAYS = (0, 0, 0)
    a.ig_server.start()
    a.s = dataclasses.replace(a.s, public_base_url=f"http://127.0.0.1:{a.ig_server.port}")
    yield a
    a.ig_server.stop()


def send(a, *msgs):
    async def run():
        for m in msgs:
            await a._handle_owner_message(m)
    asyncio.run(run())


def files_left(a):
    return list((a.s.data_dir / "instagram").glob("*"))


@pytest.mark.parametrize("text,loose,expected", [
    ("story", False, ("story", "")),
    ("Storyga joyla", False, ("story", "")),
    ("Instagramga post qil: Yangi mahsulot", False, ("post", "Yangi mahsulot")),
    ("post\nBirinchi qator\nikkinchi", False, ("post", "Birinchi qator\nikkinchi")),
    ("instagramga story qoʻy", False, ("story", "")),
    ("post Yangi mahsulot", True, ("post", "Yangi mahsulot")),
    ("post qo'yganmi deb Alisherdan so'ra", False, None),
    ("postavshikka yoz", True, None),
    ("Alisherga ayt", True, None),
])
def test_parse_request(text, loose, expected):
    assert ig.parse_request(text, loose) == expected


@pytest.mark.parametrize("kind,size,padded,ratio", [
    ("post", (1000, 1000), False, 1), ("post", (900, 1600), True, 0.8), ("post", (3000, 1000), True, 1.91),
    ("story", (1080, 1920), False, 9 / 16), ("story", (1600, 1200), True, 9 / 16),
])
def test_prepare_image_fits_instagram_limits(kind, size, padded, ratio):
    data, was_padded = ig.prepare_image(jpeg(*size), kind)
    img = Image.open(io.BytesIO(data))
    assert img.format == "JPEG" and was_padded is padded and img.width <= 1440
    assert img.width / img.height == pytest.approx(ratio, abs=0.01)
    if kind == "post":
        assert 0.8 <= img.width / img.height <= 1.91


def test_png_with_transparency_becomes_jpeg():
    data, _ = ig.prepare_image(jpeg(fmt="PNG", mode="RGBA"), "post")
    assert Image.open(io.BytesIO(data)).format == "JPEG"
    with pytest.raises(ig.InstagramError):
        ig.prepare_image(b"rasm emas", "post")


def test_post_is_published_only_after_yes(bot):
    send(bot, message(jpeg(), "post: Yangi mahsulot"))
    text, buttons = bot.bot.sent[-1]
    assert "@dokon" in text and "Yangi mahsulot" in text and buttons
    assert not bot.meta.containers

    send(bot, message(text="ha"))
    (body,), (got,) = bot.meta.containers, bot.meta.fetched
    assert body["caption"] == "Yangi mahsulot" and "media_type" not in body
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(got.content)).format == "JPEG"
    assert "instagram.com/p/x" in bot.bot.sent[-1][0]
    # joylangach havola yopiladi va fayl o'chadi
    assert httpx.get(body["image_url"]).status_code == 404 and not files_left(bot)


def test_photo_without_caption_asks_then_story(bot):
    send(bot, message(jpeg()))
    assert "Story yoki post" in bot.bot.sent[-1][0]
    send(bot, message(text="story"), message(text="ha"))
    assert bot.meta.containers[0]["media_type"] == "STORIES" and bot.meta.published == 1


def test_caption_can_be_changed_before_publishing(bot):
    send(bot, message(jpeg(), "post"), message(text="matn: Chegirma 20%"), message(text="ha"))
    assert bot.meta.containers[0]["caption"] == "Chegirma 20%"


def test_video_post_is_reel_and_waits_until_ready(bot):
    bot.meta.statuses = ["IN_PROGRESS", "FINISHED"]
    send(bot, message(b"v" * 100, "post", "video/mp4", photo=False, duration=20), message(text="ha"))
    assert bot.meta.containers[0]["media_type"] == "REELS" and bot.meta.fetched[0].content == b"v" * 100


def test_too_long_story_video_is_refused(bot):
    send(bot, message(b"v", "story", "video/mp4", photo=False, duration=90))
    assert "60 soniya" in bot.bot.sent[-1][0] and not bot.store.pending_drafts("instagram")


def test_no_cancels(bot):
    send(bot, message(jpeg(), "story"), message(text="yo'q"), message(text="ha"))
    assert not bot.meta.containers and not files_left(bot) and bot.commands == ["ha"]


def test_double_press_publishes_once(bot):
    send(bot, message(jpeg(), "story"))
    (draft_id, _), = bot.store.pending_drafts("instagram")

    async def run():
        await asyncio.gather(bot.publish_instagram(draft_id), bot.publish_instagram(draft_id))
    asyncio.run(run())
    assert bot.meta.published == 1


def test_old_draft_is_not_published_by_plain_yes(bot):
    send(bot, message(jpeg(), "story"))
    (draft_id, payload), = bot.store.pending_drafts("instagram")
    payload["at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    bot.store.update_draft(draft_id, payload)
    send(bot, message(text="ha"))
    assert not bot.meta.containers and bot.commands == ["ha"]


def test_yes_goes_to_newer_worker_message(bot):
    send(bot, message(jpeg(), "story"))
    newer = bot.store.save_draft({"stage": "confirm"})
    confirmed = []

    async def confirm(draft_id):
        confirmed.append(draft_id)
    bot.confirm_draft = confirm
    send(bot, message(text="ha"))
    assert confirmed == [newer] and not bot.meta.containers


def test_failure_can_be_retried(bot):
    bot.meta.statuses = ["ERROR"]
    send(bot, message(jpeg(), "post"), message(text="ha"))
    assert "joylanmadi" in bot.bot.sent[-1][0] and bot.meta.published == 0
    bot.meta.statuses = ["FINISHED"]
    send(bot, message(text="ha"))
    assert bot.meta.published == 1


def test_lost_publish_answer_is_not_retried(bot):
    bot.meta.publish_error = httpx.ReadTimeout("x")
    send(bot, message(jpeg(), "post"), message(text="ha"), message(text="ha"))
    assert bot.meta.published == 1
    assert any("chiqqan bo'lishi mumkin" in t for t, _ in bot.bot.sent)


def test_unreachable_domain_is_explained(bot):
    port = bot.ig_server.port
    bot.s = dataclasses.replace(bot.s, public_base_url=f"http://127.0.0.1:{port}/boshqa")
    send(bot, message(jpeg(), "post"), message(text="ha"))
    assert "domen" in bot.bot.sent[-1][0] and not bot.meta.containers


def test_other_captions_and_disabled_feature_go_to_commands(bot):
    send(bot, message(jpeg(), "Alisherga ayt"))
    bot.instagram = None
    send(bot, message(jpeg(), "post: x"), message(jpeg()))
    assert bot.commands == ["Alisherga ayt", "post: x"] and not bot.bot.sent


def test_album_is_answered_once(bot):
    send(bot, *(message(jpeg(), grouped=5) for _ in range(3)))
    assert len(bot.bot.sent) == 1 and "bittadan" in bot.bot.sent[0][0]


def test_token_is_refreshed_and_replaced_by_new_env_token(bot):
    asyncio.run(bot.instagram_token_tick())
    assert bot.meta.refreshes == 0  # hali 24 soat bo'lmagan
    state = json.loads(bot.store.get_value("instagram_token"))
    state["since"] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    bot.store.set_value("instagram_token", json.dumps(state))
    asyncio.run(bot.instagram_token_tick())
    assert bot.meta.refreshes == 1 and bot._stored_token() == "IG-new-token" == bot.instagram.token
    bot.s = dataclasses.replace(bot.s, instagram_token="IG-other")
    assert bot._stored_token() == "IG-other"


def use_token(a, token, username=None):
    a.instagram.token, a.instagram.username = token, username or ""


def test_unified_login_token_uses_facebook_host(bot):
    use_token(bot, "EAAtoken")
    send(bot, message(jpeg(), "post"), message(text="ha"))
    assert bot.meta.published == 1 and bot.meta.hosts == {"graph.facebook.com"}
    state = json.loads(bot.store.get_value("instagram_token"))
    state["since"] = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    bot.store.set_value("instagram_token", json.dumps(state))
    asyncio.run(bot.instagram_token_tick())
    assert bot.meta.refreshes == 0


def test_instagram_login_token_uses_instagram_host(bot):
    send(bot, message(jpeg(), "post"), message(text="ha"))
    assert bot.meta.published == 1 and bot.meta.hosts == {"graph.instagram.com"}


@pytest.mark.parametrize("assigned", [None, []])
def test_account_is_found_through_facebook_page(bot, assigned):
    use_token(bot, "EAAtoken")
    bot.meta.assigned = assigned
    bot.meta.pages = [{"id": "1"}, {"id": "2", "instagram_business_account": {"id": "17", "username": "dokon"}}]
    assert asyncio.run(bot.instagram.account()) == ("17", "dokon")


def test_several_accounts_need_a_username(bot):
    use_token(bot, "EAAtoken")
    bot.meta.assigned = [{"id": "17", "username": "dokon"}, {"id": "18", "username": "boshqa"}]
    with pytest.raises(ig.InstagramError, match="INSTAGRAM_USERNAME"):
        asyncio.run(bot.instagram.account())
    use_token(bot, "EAAtoken", "boshqa")
    assert asyncio.run(bot.instagram.account()) == ("18", "boshqa")


def test_token_without_account_is_explained(bot):
    use_token(bot, "EAAtoken")
    bot.meta.assigned = []
    send(bot, message(jpeg(), "post"))
    assert "biriktirilmagan" in bot.bot.sent[-1][0]


def test_token_errors_say_why(bot):
    bot.meta.token_error = "Session has expired"
    send(bot, message(jpeg(), "post"))
    assert "Session has expired" in bot.bot.sent[-1][0]
    use_token(bot, "0123456789abcdef")
    send(bot, message(jpeg(), "post"))
    assert "App Secret" in bot.bot.sent[-1][0]


def test_clean_token():
    assert ig.clean_token(' "EAAab\ncd" ') == "EAAabcd" and ig.clean_token("Bearer IGAAx") == "IGAAx"
