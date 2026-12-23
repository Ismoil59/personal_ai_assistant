"""Egasi yuborgan rasm yoki videoni (video montaj qilinadi) tasdiqlatib, Instagramga joylash."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from telethon import Button
from telethon.tl.types import DocumentAttributeVideo

from . import director
from . import instagram as ig
from . import montage
from . import redaction

log = logging.getLogger(__name__)

UTC = ZoneInfo("UTC")
WAITING = "instagram"  # qoralama holati: ishchilarga xabarlar ("pending") bilan aralashmasin
SCHEDULED = "ig_scheduled"
PUBLISHING = "publishing"
LATE = timedelta(minutes=30)  # bot o'chiq bo'lib shuncha kechiksa, joylashdan oldin qayta so'raydi
RAW_VIDEO = (20 * 60, 500)  # montajdan oldingi video: soniya, MB
YES_AND = re.compile(r"\s*(?:ha|xa|ok|yes|да)\b[\s,.!]+(?P<rest>.+)", re.I | re.S)
REPLY_WINDOW = timedelta(minutes=30)  # yozma "ha" shu vaqt ichida qabul qilinadi, keyin faqat tugma
KEEP_FILES = timedelta(hours=24)
REFRESH_EVERY = timedelta(days=7)
WARN_AFTER = timedelta(days=50)  # token 60 kun yashaydi
MAX_SECONDS = {"story": 58, "post": 180}  # rejissyor shundan uzun qilmaydi
LABEL = {"story": "story", "post": "post"}


class InstagramMixin:
    instagram: ig.InstagramClient | None = None
    ig_server: ig.MediaServer | None = None
    _ig_album: int | None = None
    _ig_edit_lock: asyncio.Lock | None = None

    def _init_instagram(self) -> None:
        if not self.s.instagram_token:
            return
        self.instagram = ig.InstagramClient(self._stored_token(), username=self.s.instagram_username)
        self.ig_server = self.ig_server or ig.MediaServer(self.s.media_port)

    def _start_instagram(self) -> None:
        if not self.instagram:
            return
        self._ig_cleanup()
        try:
            self.ig_server.start()
        except OSError:
            log.exception("Instagram uchun fayl serveri ishga tushmadi (port %s)", self.s.media_port)
        self.scheduler.add_job(self.instagram_token_tick, "interval", hours=12, next_run_time=datetime.now(self.s.tz))
        self.scheduler.add_job(self.instagram_schedule_tick, "interval", seconds=20)
        editing = [i for i, p in self.store.pending_drafts(WAITING) if p["stage"] == "ig_editing"]
        publishing = [i for i, _ in self.store.pending_drafts(PUBLISHING)]
        if editing or publishing:
            self.scheduler.add_job(self._ig_interrupted, args=[editing, publishing])

    async def _ig_interrupted(self, editing: list[int], publishing: list[int]) -> None:
        """Bot ish o'rtasida qayta ishga tushgan."""
        for draft_id in editing:
            self.store.set_draft_status(draft_id, "cancelled")
        for draft_id in publishing:
            self.store.set_draft_status(draft_id, "failed")
        if editing:
            await self.notify("⚠️ Bot qayta ishga tushgani uchun montaj to'xtab qoldi. Videoni qayta yuboring.")
        if publishing:
            await self.notify("⚠️ Bot Instagramga joylayotgan paytda qayta ishga tushdi. Instagramni tekshiring: "
                              "chiqmagan bo'lsa, faylni qayta yuboring.")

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
        when, caption = ig.split_when(caption, datetime.now(self.s.tz))
        is_video = ext != ".jpg"
        size = msg.file.size or 0
        duration = msg.file.duration if is_video else None
        problem = None
        if is_video and montage.available():
            longest, max_mb = RAW_VIDEO  # Instagram chegarasi montajdan keyin tekshiriladi
            if (duration or 0) > longest or size > max_mb * 1024 * 1024:
                problem = f"Montaj uchun video {longest // 60} daqiqa va {max_mb} MB dan oshmasin."
        elif is_video:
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
            "stage": "ig_choose", "file": path.name, "original": path.name, "is_video": is_video, "size": size,
            "duration": duration, "source_duration": duration, "kind": None, "caption": "", "when": when.isoformat() if when else None,
            "edited": False, "at": datetime.now(UTC).isoformat(),
        })
        self.store.set_draft_status(draft_id, WAITING)
        if kind:
            await self.choose_instagram(draft_id, kind, caption)
        else:
            await self.notify(
                "📸 Instagramga joylaymi? Story yoki post deb yozing.\nPost matni bilan: \"post: matn\"."
                + ("\nKeyin videoni montaj qilib, tekshirishingiz uchun yuboraman." if is_video else ""),
                buttons=self._ig_kind_buttons(draft_id))
        return True

    def _ig_folder(self) -> Path:
        return self.s.data_dir / "instagram"

    def _ig_cleanup(self) -> None:
        """Javobsiz qolgan eski fayllar diskni to'ldirmasin. Rejalashtirilganlari joylanguncha turadi."""
        needed = {name for status in (SCHEDULED, PUBLISHING) for _, p in self.store.pending_drafts(status)
                  for name in (p["file"], p.get("original"))}
        limit = time.time() - KEEP_FILES.total_seconds()
        for f in self._ig_folder().glob("*"):
            if f.name not in needed and f.stat().st_mtime < limit:
                f.unlink(missing_ok=True)

    def _ig_delete_files(self, payload: dict) -> None:
        for name in {payload["file"], payload.get("original") or payload["file"]}:
            (self._ig_folder() / name).unlink(missing_ok=True)

    # ------------------------------------------------------------------ tanlash, montaj va tasdiqlash
    def _ig_draft(self, draft_id: int, *statuses: str) -> dict | None:
        found = self.store.get_draft(draft_id)
        return found[0] if found and found[1] in (statuses or (WAITING,)) else None

    async def _ig_gone(self) -> None:
        await self.notify("Bu rasm yoki video allaqachon joylangan yoki bekor qilingan.")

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
            await self._ig_gone()
            return
        if payload["stage"] == "ig_editing":
            await self.notify("⏳ Video hali montaj qilinyapti, tayyor bo'lgach yuboraman.")
            return
        if not await self._ig_file(draft_id, payload):
            return
        caption = caption or (payload["caption"] if payload.get("own_caption") else "")
        if len(caption) > ig.MAX_CAPTION:
            await self.notify(f"⚠️ Post matni {ig.MAX_CAPTION} belgidan oshmasin (hozir {len(caption)}).")
            return
        payload.setdefault("original", payload["file"])  # yangilanishdan oldingi qoralama
        payload.update(kind=kind, caption=caption, own_caption=bool(caption) or payload.get("own_caption", False))
        self.store.update_draft(draft_id, payload)
        if payload["is_video"] and not payload.get("edited") and montage.available():
            payload = await self._ig_edit(draft_id, payload)
            if not payload:
                return
        if payload["is_video"]:
            problem = ig.check_video(kind, payload["duration"], payload["size"])
            if problem:
                payload.update(stage="ig_choose", at=datetime.now(UTC).isoformat())
                self.store.update_draft(draft_id, payload)
                now = f" Hozir {round(payload['duration'])} soniya." if payload["duration"] else ""
                await self.notify(f"⚠️ {problem}{now}", buttons=self._ig_kind_buttons(draft_id))
                return
        if kind == "post" and not payload["own_caption"]:
            if not payload["is_video"] and not payload.get("ai_caption"):
                payload["ai_caption"] = await self._ig_photo_caption(self._ig_folder() / payload["file"])
                if not self._ig_draft(draft_id):  # shu orada bekor qilingan
                    return
            payload["caption"] = payload.get("ai_caption") or ""
        await self._ig_ask(draft_id, payload)

    async def _ig_photo_caption(self, path: Path) -> str:
        try:
            jpeg, _ = await asyncio.to_thread(lambda: ig.prepare_image(path.read_bytes(), "post"))
            return (await self.claude.photo_caption(jpeg))[:ig.MAX_CAPTION]
        except Exception:  # noqa: BLE001
            log.exception("Rasmga izoh yozilmadi")
            return ""

    async def _ig_edit(self, draft_id: int, payload: dict) -> dict | None:
        """Montaj qilib, natijani egasiga ko'rsatadi. Shu orada bekor qilingan bo'lsa None."""
        payload["stage"] = "ig_editing"
        self.store.update_draft(draft_id, payload)
        await self.notify("🎬 Videoni ko'rib, montaj qilyapman. Bu bir necha daqiqa oladi, tayyor bo'lgach tekshirish "
                          "uchun yuboraman.", buttons=self._ig_cancel_button(draft_id))
        src = self._ig_folder() / payload["original"]
        dst = src.with_name(f"{src.stem}-montaj-{time.time_ns()}.mp4")
        self._ig_edit_lock = self._ig_edit_lock or asyncio.Lock()
        result, note, extra = None, "", {}
        try:
            async with self._ig_edit_lock:  # server kuchsiz: bir vaqtda bitta video
                if self._ig_draft(draft_id):
                    result, note, extra = await self._ig_montage(src, dst, payload)
        except montage.MontageError as e:
            note = f"⚠️ {e} Video oldingi holida qoladi."
        except Exception:  # noqa: BLE001
            log.exception("Montaj qilinmadi")
            note = "⚠️ Montaj qilib bo'lmadi, video oldingi holida qoladi."
        payload = self._ig_draft(draft_id)
        if not payload:
            dst.unlink(missing_ok=True)
            return None
        payload.update(extra, stage="ig_choose", edited=True, wish="")
        if result:
            if payload["file"] != payload["original"]:  # oldingi montaj
                (self._ig_folder() / payload["file"]).unlink(missing_ok=True)
            payload.update(file=dst.name, size=dst.stat().st_size, duration=result.duration)
        self.store.update_draft(draft_id, payload)
        if result:
            try:
                await self._ig_send_video(dst, result.duration)
            except Exception:  # noqa: BLE001
                log.exception("Montaj qilingan video egasiga yuborilmadi")
                note += "\n⚠️ Lekin videoni sizga yuborib bo'lmadi."
        await self.notify(note)
        return payload

    async def _ig_montage(self, src: Path, dst: Path, payload: dict) -> tuple[montage.Result, str, dict]:
        """Rejissyor montaji; u ishlamasa oddiy montaj. (natija, egasiga izoh, qoralamaga qo'shiladigan ma'lumot)."""
        extra: dict = {}
        try:
            plan = await self._ig_plan(src, payload, extra)
            music, no_music = None, ""
            if plan.music and self.s.montage_music:
                try:
                    music = await self.voice.compose_music(plan.music, sum(x.end - x.start for x in plan.segments) + 1)
                except Exception as e:  # noqa: BLE001
                    log.warning("Musiqa yaratilmadi: %s", e)
                    no_music = "\nℹ️ Musiqa yaratib bo'lmadi, videoga musiqa qo'shilmadi."
            result = await montage.render(src, dst, plan, music)
        except Exception:  # noqa: BLE001
            log.exception("Rejissyor montaji bajarilmadi")
            if payload.get("plan"):  # oldingi ijodiy montaj oddiysiga almashib qolmasin
                raise montage.MontageError("Qayta montaj chiqmadi, birozdan keyin yana urinib ko'ring.") from None
            result = await montage.edit(src, dst)
            cut = round(result.cut_seconds)
            return result, (f"🎬 Oddiy montaj: {round(result.duration)} soniya, 9:16 vertikal"
                            + (f", {cut} soniya jim joy kesildi" if cut else "")
                            + ".\n⚠️ Ijodiy montaj bu safar chiqmadi, \"🔁 Boshqacha montaj\" ni bosib qayta urinib ko'ring."), extra
        done = [f"{round(payload['source_duration'] or 0)} → {round(result.duration)} soniya" if payload.get("source_duration")
                else f"{round(result.duration)} soniya"]
        done += [name for name, on in (("subtitr", plan.subtitles), ("sarlavha", plan.hook), ("musiqa", music)) if on]
        return result, f"🎬 Montaj tayyor ({', '.join(done)}).\n{plan.concept}{no_music}".strip(), extra

    async def _ig_plan(self, src: Path, payload: dict, extra: dict) -> director.Plan:
        info = await montage.probe(src)
        if payload.get("words") is None:
            words, reference = await self._ig_listen(src) if info.has_audio else ([], "")
            extra.update(words=[[w.text, w.start, w.end] for w in words], reference=reference)
        else:  # qayta montajda ovoz yana eshitilmaydi
            words, reference = [director.Word(*w) for w in payload["words"]], payload.get("reference") or ""
        data = await self.claude.plan_montage(director.request(
            frames=await montage.frames(src, director.frame_times(info.duration)), words=words, duration=info.duration,
            size=(info.width, info.height), kind=payload["kind"], max_seconds=MAX_SECONDS[payload["kind"]],
            reference=reference, wish=payload.get("wish") or "", previous=payload.get("plan") or "",
            profile=self.store.get_memory("profile")))
        plan = director.parse_plan(data, words, info.duration)
        shown = {k: data.get(k) for k in ("concept", "segments", "framing", "hook", "subtitles", "look", "music")}
        extra.update(plan=json.dumps(shown, ensure_ascii=False)[:6000], ai_caption=plan.caption)
        return plan

    async def _ig_listen(self, src: Path) -> tuple[list[director.Word], str]:
        """So'zlar vaqti ElevenLabs'dan; Gemini bo'lsa, uning matni so'zlarni tuzatishga yordam beradi."""
        audio = await montage.speech_audio(src)

        async def second() -> str:
            return "" if self.stt is self.voice else await self.stt.speech_to_text(audio)
        words, reference = await asyncio.gather(self.voice.transcribe_words(audio), second(), return_exceptions=True)
        if isinstance(reference, BaseException):
            log.warning("Ikkinchi model videoni eshitmadi: %s", reference)
            reference = ""
        if isinstance(words, BaseException):
            raise words  # so'zlar vaqtisiz gapni o'rtasidan kesib qo'yish mumkin: oddiy montaj ma'qul
        return words, reference

    async def reedit_instagram(self, draft_id: int, wish: str) -> None:
        """Egasi boshqacha montaj so'radi."""
        payload = self._ig_draft(draft_id, WAITING, SCHEDULED)
        if not payload or not payload["is_video"] or not payload["kind"] or not montage.available():
            await self.notify("Qayta montaj qilinadigan video topilmadi.")
            return
        if payload["stage"] == "ig_editing":
            await self.notify("⏳ Video hali montaj qilinyapti, tayyor bo'lgach yuboraman.")
            return
        payload.setdefault("original", payload["file"])
        if not (self._ig_folder() / payload["original"]).exists():
            await self.notify("Asl video eskirgan. Videoni qayta yuboring.")
            return
        payload.update(edited=False, wish=wish)
        self.store.update_draft(draft_id, payload)
        self.store.set_draft_status(draft_id, WAITING)  # rejalashtirilgan bo'lsa, qayta tasdiqlanadi
        await self.choose_instagram(draft_id, payload["kind"])

    async def rewrite_instagram_caption(self, draft_id: int, wish: str) -> None:
        payload = self._ig_draft(draft_id, WAITING, SCHEDULED)
        if not payload or payload["stage"] != "ig_confirm" or payload["kind"] != "post":
            await self.notify("Izohi o'zgartiriladigan post topilmadi.")
            return
        caption = (await self.claude.rewrite_caption(payload["caption"], wish))[:ig.MAX_CAPTION]
        payload = self._ig_draft(draft_id, WAITING, SCHEDULED)
        if not payload:
            return
        payload.update(caption=caption, own_caption=True)
        self.store.update_draft(draft_id, payload)
        self.store.set_draft_status(draft_id, WAITING)
        await self._ig_ask(draft_id, payload)

    async def _ig_send_video(self, path: Path, duration: float) -> None:
        attributes = [DocumentAttributeVideo(duration=round(duration), w=montage.WIDTH, h=montage.HEIGHT,
                                             supports_streaming=True)]
        if self.bot:
            await self.bot.send_file(self.owner_id, str(path), attributes=attributes, supports_streaming=True)
        else:
            await self.user.send_file("me", str(path), attributes=attributes, supports_streaming=True, caption="🤖")

    async def use_original_video(self, draft_id: int) -> None:
        payload = self._ig_draft(draft_id)
        if not payload or payload["stage"] == "ig_editing" or not payload["kind"]:
            await self._ig_gone()
            return
        path = self._ig_folder() / payload["original"]
        if path.exists():
            payload.update(file=payload["original"], size=path.stat().st_size, edited=True)
            try:
                payload["duration"] = (await montage.probe(path)).duration
            except montage.MontageError:
                payload["duration"] = None
            self.store.update_draft(draft_id, payload)
        await self.choose_instagram(draft_id, payload["kind"])

    async def _ig_ask(self, draft_id: int, payload: dict, note: str = "") -> None:
        try:
            _, username = await self.instagram.account()
        except ig.InstagramError as e:
            await self.notify(f"⚠️ {e}")
            return
        kind, when = payload["kind"], payload.get("when")
        if when and datetime.fromisoformat(when) <= datetime.now(UTC):
            when, note = None, note or "⚠️ Aytilgan vaqt o'tib ketgan."
        payload.update(stage="ig_confirm", when=when, at=datetime.now(UTC).isoformat())
        self.store.update_draft(draft_id, payload)
        lines = [note, ""] if note else []
        lines += [f"📸 Instagramga {LABEL[kind]}", "", f"👤 Akkaunt: @{username}",
                  f"📎 {'Video' if payload['is_video'] else 'Rasm'}"
                  + (" (Reels bo'lib chiqadi)" if payload["is_video"] and kind == "post" else "")]
        if kind == "post":
            lines.append(f"💬 Izoh:\n{payload['caption']}\n" if payload["caption"] else "💬 Izohsiz")
            lines.append("Izohni almashtirish: \"izoh: yangi matn\"")
        elif payload["caption"]:
            lines.append("ℹ️ Storyga matn qo'shib bo'lmaydi, faqat o'zi joylanadi.")
        if payload["is_video"] and montage.available():
            lines.append("Montajni o'zgartirish: nimasi yoqmaganini yozing, masalan \"musiqasiz qil\"")
        lines.append(f"🕒 Vaqti: {self._send_text(when)}" if when else "🕒 Vaqti: tasdiqlashingiz bilan, darhol")
        lines += ["", "Hammaga ko'rinadi. Tasdiqlaysizmi? (ha / yo'q)",
                  "Boshqa vaqtga: \"ha, 18:00\" yoki \"ha, ertaga 9:00\""]
        await self.notify("\n".join(lines), buttons=self._ig_buttons(draft_id, payload))

    def _ig_kind_buttons(self, draft_id: int):
        if not self.bot:
            return None
        return [[Button.inline("Story", f"igstory:{draft_id}"), Button.inline("Post", f"igpost:{draft_id}")],
                [Button.inline("❌ Kerak emas", f"igcancel:{draft_id}")]]

    def _ig_cancel_button(self, draft_id: int):
        return [[Button.inline("❌ Bekor qilish", f"igcancel:{draft_id}")]] if self.bot else None

    def _ig_buttons(self, draft_id: int, payload: dict):
        if not self.bot:
            return None
        rows = [[Button.inline("❌ Bekor qilish", f"igcancel:{draft_id}"),
                 Button.inline("✅ Tasdiqlash" if payload.get("when") else "✅ Hozir joylash", f"igsend:{draft_id}")]]
        if payload["file"] != payload.get("original", payload["file"]):
            rows.append([Button.inline("↩️ Asl video", f"igraw:{draft_id}"),
                         Button.inline("🔁 Boshqacha montaj", f"igredo:{draft_id}")])
        return rows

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
        now = datetime.now(self.s.tz)
        request = ig.parse_request(text)
        if request:
            when, caption = ig.split_when(request[1], now)
            if when and payload["stage"] != "ig_editing":
                payload["when"] = when.isoformat()
                self.store.update_draft(draft_id, payload)
            await self.choose_instagram(draft_id, request[0], caption)
            return True
        confirming = payload["stage"] == "ig_confirm"
        caption = ig.parse_caption(text)
        if confirming and payload["kind"] == "post" and caption is not None:
            payload.update(caption="", own_caption=True)
            self.store.update_draft(draft_id, payload)
            await self.choose_instagram(draft_id, "post", caption)
            return True
        # "ha", "yo'q" va vaqt eng oxirgi so'ralgan narsaga tegishli
        if (self.store.latest_pending_draft() or 0) > draft_id:
            return False
        if no:
            await self.cancel_instagram(draft_id)
            return True
        if not confirming:
            return False
        if yes:
            await self.approve_instagram(draft_id)
            return True
        m = YES_AND.fullmatch(text)
        answer = m["rest"] if m else text
        when = ig.parse_when(answer, now)
        if when:
            await self.schedule_instagram(draft_id, when)
            return True
        if ig.is_now(answer):
            await self.publish_instagram(draft_id)
            return True
        return False  # "ha, kechqurun yettida" kabi gapni Claude tushunadi

    async def cancel_instagram(self, draft_id: int) -> None:
        payload = self._ig_draft(draft_id, WAITING, SCHEDULED)
        if not payload:
            await self._ig_gone()
            return
        self.store.set_draft_status(draft_id, "cancelled")
        self._ig_delete_files(payload)
        await self.notify("✖️ Instagramga joylanmaydi.")

    # ------------------------------------------------------------------ vaqtida joylash
    async def approve_instagram(self, draft_id: int) -> None:
        """Egasi tasdiqladi: vaqt aytilgan bo'lsa o'sha paytda, aks holda hozir."""
        payload = self._ig_draft(draft_id)
        if not payload:
            await self._ig_gone()
        elif payload["stage"] == "ig_confirm" and payload.get("when"):
            await self.schedule_instagram(draft_id, datetime.fromisoformat(payload["when"]))
        else:
            await self.publish_instagram(draft_id)

    async def schedule_instagram(self, draft_id: int, when: datetime | None) -> None:
        payload = self._ig_draft(draft_id, WAITING, SCHEDULED)
        if not payload or payload["stage"] != "ig_confirm":
            await self.notify("Rejalashtiriladigan tayyor rasm yoki video topilmadi.")
            return
        if when is None or when <= datetime.now(UTC):
            # Vaqt noaniq yoki o'tgan: o'zimizcha hozir joylab yubormaymiz
            await self.notify("Qaysi vaqtga joylashni aniq yozing, masalan: \"ertaga 18:00\". Bu vaqt o'tib ketmagan bo'lsin.")
            return
        payload["when"] = when.astimezone(UTC).isoformat()
        self.store.update_draft(draft_id, payload)
        self.store.set_draft_status(draft_id, SCHEDULED)
        buttons = None
        if self.bot:
            buttons = [[Button.inline("❌ Bekor qilish", f"igcancel:{draft_id}"),
                        Button.inline("✅ Hozir joylash", f"ignow:{draft_id}")]]
        await self.notify(f"🕒 Rejalashtirildi: {LABEL[payload['kind']]} Instagramga "
                          f"{self._send_text(payload['when'])} da joylanadi.", buttons=buttons)

    async def instagram_schedule_tick(self) -> None:
        now = datetime.now(UTC)
        for draft_id, payload in self.store.pending_drafts(SCHEDULED):
            when = datetime.fromisoformat(payload["when"])
            if when > now:
                continue
            if now - when > LATE:
                self.store.set_draft_status(draft_id, WAITING)
                payload["when"] = None
                self.store.update_draft(draft_id, payload)
                await self._ig_ask(draft_id, payload, "⏸ Bot o'chiq bo'lgani uchun bu vaqtida joylanmadi.")
                continue
            await self.publish_instagram(draft_id)

    def _instagram_pending_text(self) -> list[str]:
        """Claude uchun: egasi "uni ertaga kechqurun 7 da joyla" desa, qaysi fayl haqidaligi."""
        lines = []
        for status in (WAITING, SCHEDULED):
            for i, p in self.store.pending_drafts(status):
                if p["stage"] != "ig_confirm":
                    continue
                if status == SCHEDULED:
                    at = datetime.fromisoformat(p["when"]).astimezone(self.s.tz)
                    state = f"tasdiqlangan, {at.strftime('%Y-%m-%d %H:%M')} da joylanadi"
                elif datetime.now(UTC) - datetime.fromisoformat(p["at"]) < KEEP_FILES:
                    state = "egasining tasdig'ini kutmoqda"
                else:
                    continue
                lines.append(f"Instagram {i} ({LABEL[p['kind']]}, {'video' if p['is_video'] else 'rasm'}, {state}). Izohi: {p['caption'][:200] or '(yo`q)'}")
        return lines

    # ------------------------------------------------------------------ joylash
    async def publish_instagram(self, draft_id: int) -> None:
        payload = self._ig_draft(draft_id, WAITING, SCHEDULED)
        if not payload:
            await self._ig_gone()
            return
        if payload["stage"] != "ig_confirm":
            return
        # Birinchi await'dan oldin: tugma ikki marta bosilsa ham bir marta joylanadi
        self.store.set_draft_status(draft_id, PUBLISHING)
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
            payload.update(when=None, at=datetime.now(UTC).isoformat())
            self.store.update_draft(draft_id, payload)
            self.store.set_draft_status(draft_id, WAITING)
            await self.notify(f"⚠️ {label.capitalize()} joylanmadi. {reason}",
                              buttons=self._ig_buttons(draft_id, payload))
            return
        self.store.set_draft_status(draft_id, "published")
        self._ig_delete_files(payload)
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
