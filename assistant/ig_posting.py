"""Egasi yuborgan rasm yoki videoni tasdiqlatib, Instagramga joylash."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from telethon import Button

from . import instagram as ig
from . import redaction

log = logging.getLogger(__name__)

UTC = ZoneInfo("UTC")
WAITING = "instagram"  # qoralama holati: ishchilarga xabarlar ("pending") bilan aralashmasin
REPLY_WINDOW = timedelta(minutes=30)  # yozma "ha" shu vaqt ichida qabul qilinadi, keyin faqat tugma
KEEP_FILES = timedelta(hours=24)
REFRESH_EVERY = timedelta(days=7)
WARN_AFTER = timedelta(days=50)  # token 60 kun yashaydi
LABEL = {"story": "story", "post": "post"}


class InstagramMixin:
    instagram: ig.InstagramClient | None = None
    ig_server: ig.MediaServer | None = None
    _ig_album: int | None = None

    def _init_instagram(self) -> None:
        if not self.s.instagram_token:
            return
        self.instagram = ig.InstagramClient(self._stored_token(), username=self.s.instagram_username)
        self.ig_server = ig.MediaServer(self.s.media_port)

    def _start_instagram(self) -> None:
        if not self.instagram:
            return
        self._ig_cleanup()
        try:
            self.ig_server.start()
        except OSError:
            log.exception("Instagram uchun fayl serveri ishga tushmadi (port %s)", self.s.media_port)
        self.scheduler.add_job(self.instagram_token_tick, "interval", hours=12, next_run_time=datetime.now(self.s.tz))

    # ------------------------------------------------------------------ token
    def _token_state(self) -> dict:
        """Yangilangan token bazada turadi. Railway'dagi token almashtirilsa, bazadagisi unutiladi."""
        source = hashlib.sha256(self.s.instagram_token.encode()).hexdigest()
        state = json.loads(self.store.get_value("instagram_token") or "{}")
        if state.get("source") != source:
            state = {"source": source, "token": self.s.instagram_token,
                     "since": datetime.now(UTC).isoformat(), "refreshed": False, "warned": False}
            self.store.set_value("instagram_token", json.dumps(state))
        return state

    def _stored_token(self) -> str:
        token = self._token_state()["token"]
        redaction.register(token)
        return token

    async def instagram_token_tick(self) -> None:
        if self.instagram.unified:
            return  # bunday tokenni ig_refresh_token bilan yangilab bo'lmaydi
        state = self._token_state()
        age = datetime.now(UTC) - datetime.fromisoformat(state["since"])
        # Yangi token 24 soatdan keyin yangilanadi, chunki uning qachon olingani noma'lum
        if age < (REFRESH_EVERY if state["refreshed"] else timedelta(hours=25)):
            return
        try:
            token = await self.instagram.refresh_token()
        except ig.InstagramError as e:
            log.warning("Instagram tokeni yangilanmadi: %s", e)
            if not state["warned"] and (e.token_invalid or age > WARN_AFTER):
                state["warned"] = True
                self.store.set_value("instagram_token", json.dumps(state))
                await self.notify(f"⚠️ Instagram tokeni yangilanmadi. {e}")
            return
        redaction.register(token)
        state.update(token=token, since=datetime.now(UTC).isoformat(), refreshed=True, warned=False)
        self.store.set_value("instagram_token", json.dumps(state))

    # ------------------------------------------------------------------ rasm yoki video keldi
    @staticmethod
    def _ig_media_type(msg) -> str | None:
        """Fayl kengaytmasi (.jpg = rasm) yoki Instagramga yaramasa None."""
        if msg.photo:
            return ".jpg"
        if not msg.file or msg.gif or msg.sticker or msg.video_note:
            return None
        mime = msg.file.mime_type or ""
        return ".jpg" if mime in ig.IMAGE_MIMES else ig.VIDEO_MIMES.get(mime)

    async def _handle_instagram_media(self, msg) -> bool:
        if not self.instagram:
            return False
        ext = self._ig_media_type(msg)
        if not ext:
            return False
        text = (msg.raw_text or "").strip()
        request = ig.parse_request(text, loose=True)
        if msg.grouped_id:
            first, self._ig_album = self._ig_album != msg.grouped_id, msg.grouped_id
            if first and (request or (not text and self.bot)):
                await self.notify("📸 Instagramga hozircha bittadan joylayman. Rasm yoki videoni alohida yuboring.")
                return True
            return not text
        if text and not request:
            return False  # boshqa buyruq
        if not text and not self.bot:
            return False  # Saqlangan xabarlarga tashlangan har bir rasm haqida so'ramaymiz
        kind, caption = request or (None, "")
        is_video = ext != ".jpg"
        size = msg.file.size or 0
        duration = msg.file.duration if is_video else None
        problem = None
        if is_video:
            # Turi hali aytilmagan bo'lsa, kengroq chegara (post) bilan tekshiramiz
            problem = ig.check_video(kind or "post", duration, size)
        elif size > ig.MAX_IMAGE_BYTES:
            problem = "Rasm juda katta (50 MB dan oshmasin)."
        if problem:
            await self.notify(f"⚠️ {problem}")
            return True

        self._ig_cleanup()
        folder = self._ig_folder()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{time.time_ns()}{ext}"
        await msg.download_media(file=str(path))
        draft_id = self.store.save_draft({
            "stage": "ig_choose", "file": path.name, "is_video": is_video, "size": size, "duration": duration,
            "kind": None, "caption": "", "at": datetime.now(UTC).isoformat(),
        })
        self.store.set_draft_status(draft_id, WAITING)
        if kind:
            await self.choose_instagram(draft_id, kind, caption)
        else:
            await self.notify(
                "📸 Instagramga joylaymi? Story yoki post deb yozing.\nPost matni bilan: \"post: matn\".",
                buttons=[[Button.inline("Story", f"igstory:{draft_id}"), Button.inline("Post", f"igpost:{draft_id}")],
                         [Button.inline("❌ Kerak emas", f"igcancel:{draft_id}")]])
        return True

    def _ig_folder(self) -> Path:
        return self.s.data_dir / "instagram"

    def _ig_cleanup(self) -> None:
        """Javobsiz qolgan eski fayllar diskni to'ldirmasin."""
        limit = time.time() - KEEP_FILES.total_seconds()
        for f in self._ig_folder().glob("*"):
            if f.stat().st_mtime < limit:
                f.unlink(missing_ok=True)

    # ------------------------------------------------------------------ tanlash va tasdiqlash
    def _ig_draft(self, draft_id: int) -> dict | None:
        found = self.store.get_draft(draft_id)
        return found[0] if found and found[1] == WAITING else None

    async def _ig_file(self, draft_id: int, payload: dict) -> Path | None:
        path = self._ig_folder() / payload["file"]
        if path.exists():
            return path
        self.store.set_draft_status(draft_id, "cancelled")
        await self.notify("Bu fayl eskirgan. Rasm yoki videoni qayta yuboring.")
        return None

    async def choose_instagram(self, draft_id: int, kind: str, caption: str = "") -> None:
        payload = self._ig_draft(draft_id)
        if not payload:
            await self.notify("Bu rasm yoki video allaqachon joylangan yoki bekor qilingan.")
            return
        path = await self._ig_file(draft_id, payload)
        if not path:
            return
        if payload["is_video"]:
            problem = ig.check_video(kind, payload["duration"], payload["size"])
            if problem:
                await self.notify(f"⚠️ {problem}")
                return
        payload.update(stage="ig_confirm", kind=kind, caption=caption or payload["caption"],
                       at=datetime.now(UTC).isoformat())
        if len(payload["caption"]) > ig.MAX_CAPTION:
            await self.notify(f"⚠️ Post matni {ig.MAX_CAPTION} belgidan oshmasin (hozir {len(payload['caption'])}).")
            return
        try:
            _, username = await self.instagram.account()
        except ig.InstagramError as e:
            await self.notify(f"⚠️ {e}")
            return
        self.store.update_draft(draft_id, payload)
        lines = [f"📸 Instagramga {LABEL[kind]}", "", f"👤 Akkaunt: @{username}",
                 f"📎 {'Video' if payload['is_video'] else 'Rasm'}"
                 + (" (Reels bo'lib chiqadi)" if payload["is_video"] and kind == "post" else "")]
        if kind == "post":
            lines.append(f"💬 Matn: {payload['caption']}" if payload["caption"] else "💬 Matnsiz")
            lines.append("Matnni o'zgartirish: \"matn: yangi matn\"")
        elif payload["caption"]:
            lines.append("ℹ️ Storyga matn qo'shib bo'lmaydi, faqat o'zi joylanadi.")
        lines += ["", "Hammaga ko'rinadi. Joylaymi? (ha / yo'q)"]
        await self.notify("\n".join(lines), buttons=self._ig_buttons(draft_id))

    def _ig_buttons(self, draft_id: int):
        if not self.bot:
            return None
        return [[Button.inline("❌ Bekor qilish", f"igcancel:{draft_id}"),
                 Button.inline("✅ Joylash", f"igsend:{draft_id}")]]

    async def _handle_instagram_text(self, text: str, yes: bool, no: bool) -> bool:
        """Oxirgi rasm yoki video haqidagi yozma javob."""
        if not self.instagram:
            return False
        drafts = self.store.pending_drafts(WAITING)
        if not drafts:
            return False
        draft_id, payload = drafts[-1]
        if datetime.now(UTC) - datetime.fromisoformat(payload["at"]) > REPLY_WINDOW:
            return False
        request = ig.parse_request(text)
        if request:
            await self.choose_instagram(draft_id, *request)
            return True
        confirming = payload["stage"] == "ig_confirm"
        caption = ig.parse_caption(text)
        if confirming and payload["kind"] == "post" and caption is not None:
            payload["caption"] = ""
            self.store.update_draft(draft_id, payload)
            await self.choose_instagram(draft_id, "post", caption)
            return True
        # "ha" va "yo'q" eng oxirgi so'ralgan narsaga tegishli
        if (self.store.latest_pending_draft() or 0) > draft_id:
            return False
        if no:
            await self.cancel_instagram(draft_id)
            return True
        if yes and confirming:
            await self.publish_instagram(draft_id)
            return True
        return False

    async def cancel_instagram(self, draft_id: int) -> None:
        payload = self._ig_draft(draft_id)
        if not payload:
            await self.notify("Bu rasm yoki video allaqachon joylangan yoki bekor qilingan.")
            return
        self.store.set_draft_status(draft_id, "cancelled")
        (self._ig_folder() / payload["file"]).unlink(missing_ok=True)
        await self.notify("✖️ Instagramga joylanmaydi.")

    # ------------------------------------------------------------------ joylash
    async def publish_instagram(self, draft_id: int) -> None:
        payload = self._ig_draft(draft_id)
        if not payload:
            await self.notify("Bu rasm yoki video allaqachon joylangan yoki bekor qilingan.")
            return
        if payload["stage"] != "ig_confirm":
            return
        # Birinchi await'dan oldin: tugma ikki marta bosilsa ham bir marta joylanadi
        self.store.set_draft_status(draft_id, "publishing")
        label = LABEL[payload["kind"]]
        try:
            path = await self._ig_file(draft_id, payload)
            if not path:
                return
            await self.notify(f"⏳ Instagramga {label} joylanyapti...")
            link = await self._ig_upload(path, payload)
        except Exception as e:  # noqa: BLE001
            if isinstance(e, ig.InstagramError):
                reason = str(e)
            else:
                log.exception("Instagramga joylanmadi")
                reason = "Kutilmagan xato yuz berdi, loglarni tekshiring."
            if getattr(e, "maybe_published", False):
                self.store.set_draft_status(draft_id, "failed")
                await self.notify(f"⚠️ {reason} {label.capitalize()} chiqqan bo'lishi mumkin: avval Instagramni "
                                  "tekshiring, chiqmagan bo'lsa faylni qayta yuboring.")
                return
            self.store.set_draft_status(draft_id, WAITING)
            await self.notify(f"⚠️ {label.capitalize()} joylanmadi. {reason}", buttons=self._ig_buttons(draft_id))
            return
        self.store.set_draft_status(draft_id, "published")
        path.unlink(missing_ok=True)
        await self.notify(f"✅ Instagramga {label} joylandi" + (f"\n{link}" if link else ""))

    async def _ig_upload(self, path: Path, payload: dict) -> str | None:
        if not self.s.public_base_url:
            raise ig.InstagramError("Botga ochiq manzil kerak: Railway → Settings → Networking → Generate Domain.")
        ready = path
        if not payload["is_video"]:
            data, _ = await asyncio.to_thread(lambda: ig.prepare_image(path.read_bytes(), payload["kind"]))
            ready = path.with_name(f"{path.stem}-tayyor.jpg")
            ready.write_bytes(data)
        url_path = self.ig_server.share(ready)
        try:
            url = self.s.public_base_url + url_path
            await self.instagram.check_reachable(url, ready.stat().st_size)
            return await self.instagram.publish(payload["kind"], url, payload["is_video"], payload["caption"])
        finally:
            self.ig_server.unshare(url_path)
            if ready != path:
                ready.unlink(missing_ok=True)
