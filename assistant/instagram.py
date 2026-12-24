"""Instagram API orqali post va story joylash (Instagram Login va Unified Login tokenlari bilan)."""
from __future__ import annotations

import asyncio
import io
import logging
import re
import secrets
import shutil
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

VERSION = "v26.0"
INSTAGRAM_HOST = "https://graph.instagram.com"  # Instagram Login tokeni (IG...)
FACEBOOK_HOST = "https://graph.facebook.com"  # Unified yoki Facebook Login tokeni (EAA...)

MAX_CAPTION = 2200
MAX_IMAGE_BYTES = 50 * 1024 * 1024  # asl rasm; Instagramga kichraytirilgan JPEG ketadi
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}
VIDEO_MIMES = {"video/mp4": ".mp4", "video/quicktime": ".mov"}
# Meta chegaralari: (eng uzun soniya, eng katta hajm MB)
VIDEO_LIMITS = {"story": (60, 100), "post": (15 * 60, 300)}
MIN_VIDEO_SECONDS = 3


class InstagramError(RuntimeError):
    def __init__(self, message: str, *, code: int = 0, maybe_published: bool = False):
        super().__init__(message)
        self.code = code
        # Joylash so'rovi ketgan, lekin javobi kelmagan: qayta urinish ikkinchi post chiqarishi mumkin
        self.maybe_published = maybe_published

    @property
    def token_invalid(self) -> bool:
        return self.code == 190


def clean_token(raw: str) -> str:
    """Nusxalashda qo'shilib qolgan qo'shtirnoq, bo'sh joy va "Bearer" so'zini olib tashlaydi."""
    token = re.sub(r"[\s\"'“”‘’]", "", raw)
    return re.sub(r"^Bearer:?", "", token, flags=re.I)


# ---------------------------------------------------------------- buyruqni tushunish
_KIND = (r"(?:(?:instagram|insta|инстаграм)\w*\s+)?"
         r"(?P<kind>stor(?:y|i|is|ies)|istoriya|сторис|история|post|пост)(?:ga|da|ni|\s+qilib)?")
_VERB = r"(?:\s+(?:qil|qiling|joyla|joylang|joylab\s+ber|qo'y|qo'ying|qo'yib\s+ber|chiqar|yubor|uchun))*"
_COMMAND = re.compile(rf"\s*{_KIND}{_VERB}\s*(?:$|[:\n.,—–-]\s*(?P<rest>.*))", re.I | re.S)
_LOOSE = re.compile(rf"\s*{_KIND}\s+(?P<rest>.*)", re.I | re.S)
_CAPTION = re.compile(r"\s*(?:izoh|matn|caption|текст)\s*:\s*(?P<rest>.*)", re.I | re.S)


def parse_request(text: str, loose: bool = False) -> tuple[str, str] | None:
    """"post: Yangi mahsulot" -> ("post", "Yangi mahsulot"). Instagram buyrug'i bo'lmasa None.

    loose: rasm ostidagi matn uchun, "post Yangi mahsulot" (ajratgichsiz) ham qabul qilinadi.
    """
    plain = re.sub(r"[ʻʼ‘’`]", "'", text)  # uzunlik o'zgarmaydi, shuning uchun matn asl holida olinadi
    m = _COMMAND.fullmatch(plain) or (_LOOSE.fullmatch(plain) if loose else None)
    if not m:
        return None
    kind = "post" if m["kind"].lower() in {"post", "пост"} else "story"
    rest = text[m.start("rest"):m.end("rest")] if m["rest"] else ""
    return kind, rest.strip()


_WHEN = (r"(?:(?P<day>bugun|ertaga|indinga|(?P<d>\d{1,2})[./](?P<m>\d{1,2})(?:[./](?P<y>\d{4}))?)\s*,?\s+)?"
         r"(?:soat\s+)?(?P<hh>\d{1,2}):(?P<mm>\d{2})(?:\s*(?:da|ga))?")
_ACT = r"(?:\s+(?:joyla|yukla|qo'y|chiqar)\w*)?\s*[.!]?\s*"
_WHEN_ONLY = re.compile(rf"\s*{_WHEN}{_ACT}", re.I)
_WHEN_CAPTION = re.compile(rf"\s*{_WHEN}\s*[:\n]\s*(?P<rest>.*)", re.I | re.S)
_NOW = re.compile(rf"\s*hozir(?:oq)?{_ACT}", re.I)


def is_now(text: str) -> bool:
    return bool(_NOW.fullmatch(re.sub(r"[ʻʼ‘’`]", "'", text)))


def parse_when(text: str, now: datetime) -> datetime | None:
    """"18:00", "ertaga 9:00 da", "25.12 18:00" -> vaqt. Aniq soat aytilmagan bo'lsa None (uni Claude tushunadi)."""
    m = _WHEN_ONLY.fullmatch(re.sub(r"[ʻʼ‘’`]", "'", text))
    return _when(m, now) if m else None


def split_when(rest: str, now: datetime) -> tuple[datetime | None, str]:
    """"ertaga 18:00: Yangi mahsulot" -> (vaqt, "Yangi mahsulot"). Vaqt bo'lmasa (None, rest)."""
    at = parse_when(rest, now)
    if at:
        return at, ""
    m = _WHEN_CAPTION.fullmatch(rest)
    at = _when(m, now) if m else None
    return (at, m["rest"].strip()) if at else (None, rest)


def _when(m: re.Match, now: datetime) -> datetime | None:
    try:
        at = now.replace(hour=int(m["hh"]), minute=int(m["mm"]), second=0, microsecond=0)
        day = (m["day"] or "").lower()
        if m["d"]:
            at = at.replace(year=int(m["y"] or now.year), month=int(m["m"]), day=int(m["d"]))
            if not m["y"] and at.date() < now.date():
                at = at.replace(year=now.year + 1)
        elif day in {"ertaga", "indinga"}:
            at += timedelta(days=1 if day == "ertaga" else 2)
        elif not day and at <= now:
            at += timedelta(days=1)  # "9:00" kechqurun aytilsa, ertangi 9:00
        return at
    except ValueError:
        return None


def parse_caption(text: str) -> str | None:
    m = _CAPTION.fullmatch(text)
    return m["rest"].strip() if m else None


# ---------------------------------------------------------------- rasmni tayyorlash
def prepare_image(data: bytes, kind: str) -> tuple[bytes, bool]:
    """Rasmni Instagram qabul qiladigan JPEG ga aylantiradi.

    Nisbati mos kelmasa, rasm qirqilmaydi: chetlari o'zining xiralashgan foni bilan to'ldiriladi (True qaytadi).
    """
    from PIL import Image, ImageFilter, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as src:
            img = ImageOps.exif_transpose(src)
            if img.mode in {"RGBA", "LA", "P", "PA"}:
                img = img.convert("RGBA")
                white = Image.new("RGBA", img.size, "white")
                img = Image.alpha_composite(white, img)
            img = img.convert("RGB")
    except Exception as e:  # noqa: BLE001 — Pillow turli xatolar beradi
        raise InstagramError("Rasmni o'qib bo'lmadi. JPG yoki PNG qilib yuboring.") from e

    w, h = img.size
    ratio = w / h
    if kind == "story":
        target = 9 / 16 if abs(ratio - 9 / 16) > 0.01 else ratio
    else:
        target = min(max(ratio, 4 / 5), 1.91)
    padded = abs(target - ratio) > 1e-6
    if padded:
        width = 1080
        height = round(width / target)
        if kind == "post":  # yaxlitlash nisbatni chegaradan chiqarib yubormasin
            height = min(max(height, 566), 1350)
        fg = ImageOps.contain(img, (width, height), Image.Resampling.LANCZOS)
        small = ImageOps.fit(img, (width // 8, height // 8)).filter(ImageFilter.GaussianBlur(5))
        canvas = small.resize((width, height), Image.Resampling.BICUBIC)
        canvas.paste(fg, ((width - fg.width) // 2, (height - fg.height) // 2))
        img = canvas
    elif w > 1440:
        img = img.resize((1440, round(h * 1440 / w)), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92)
    return out.getvalue(), padded


def check_video(kind: str, duration: float | None, size: int) -> str | None:
    """Video chegaraga sig'masa, sababini qaytaradi."""
    longest, max_mb = VIDEO_LIMITS[kind]
    if duration and not MIN_VIDEO_SECONDS <= duration <= longest:
        limit = f"{longest} soniya" if longest <= 60 else f"{longest // 60} daqiqa"
        return f"{kind.capitalize()} uchun video {MIN_VIDEO_SECONDS} soniyadan {limit}gacha bo'lishi kerak."
    if size > max_mb * 1024 * 1024:
        return f"{kind.capitalize()} uchun video {max_mb} MB dan oshmasligi kerak."
    return None


# ---------------------------------------------------------------- faylni Meta'ga berish
class MediaServer:
    """Meta faylni ochiq havoladan oladi. Faqat joylanayotgan fayl, faqat taxmin qilib bo'lmaydigan manzilda ochiladi."""

    def __init__(self, port: int):
        self.port = port
        self._files: dict[str, Path] = {}
        self._httpd: ThreadingHTTPServer | None = None

    def start(self) -> None:
        if self._httpd:
            return  # bitta server hamma akkauntga xizmat qiladi
        files = self._files

        class Handler(BaseHTTPRequestHandler):
            timeout = 60

            def do_GET(self) -> None:  # noqa: N802
                self._serve(body=True)

            def do_HEAD(self) -> None:  # noqa: N802
                self._serve(body=False)

            def _serve(self, body: bool) -> None:
                path = files.get(self.path.partition("?")[0])
                try:
                    f = path.open("rb") if path else None
                except OSError:
                    f = None
                if f is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                with f:
                    mime = {".jpg": "image/jpeg", ".mov": "video/quicktime"}.get(path.suffix, "video/mp4")
                    self.send_response(200)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(path.stat().st_size))
                    self.end_headers()
                    if body:
                        try:
                            shutil.copyfileobj(f, self.wfile)
                        except OSError:
                            pass  # qabul qiluvchi ulanishni uzdi

            def log_message(self, *args) -> None:
                pass  # manzillar logga tushmasin

        self._httpd = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        threading.Thread(target=self._httpd.serve_forever, daemon=True, name="ig-media").start()

    def share(self, path: Path) -> str:
        url_path = f"/ig/{secrets.token_urlsafe(24)}{path.suffix}"
        self._files[url_path] = path
        return url_path

    def unshare(self, url_path: str) -> None:
        self._files.pop(url_path, None)

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


# ---------------------------------------------------------------- API
class InstagramClient:
    # Video tayyor bo'lishini kutish: jami taxminan 10 daqiqa
    POLL_DELAYS = (2, 3, 5, 10, 10) + (30,) * 19

    def __init__(self, token: str, http: httpx.AsyncClient | None = None, username: str | None = None):
        self.token = token
        self.username = (username or "").strip().lstrip("@").lower()  # tokenda bir nechta akkaunt bo'lsa kerak
        self.http = http or httpx.AsyncClient(timeout=60)
        self._account: tuple[str, str] | None = None

    @property
    def unified(self) -> bool:
        """Unified/Facebook Login tokeni: boshqa host, akkaunt boshqacha topiladi, haftalik yangilash yo'q."""
        return self.token.startswith("EAA")

    @property
    def api(self) -> str:
        return f"{FACEBOOK_HOST if self.unified else INSTAGRAM_HOST}/{VERSION}"

    def _check_token(self) -> None:
        if not self.token.startswith(("IG", "EAA")):
            raise InstagramError("INSTAGRAM_ACCESS_TOKEN tokenga o'xshamaydi: token IG yoki EAA bilan boshlanadi. "
                                 "App Secret yoki App ID emas, Generate token bergan qiymatni qo'ying.")

    async def _request(self, method: str, url: str, **kw) -> dict:
        try:
            r = await self.http.request(method, url, headers={"Authorization": f"Bearer {self.token}"}, **kw)
        except httpx.HTTPError as e:
            raise InstagramError(f"Instagram bilan aloqa uzildi ({type(e).__name__}).") from e
        return self._parse(r)

    @staticmethod
    def _parse(r: httpx.Response) -> dict:
        try:
            data = r.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise InstagramError(f"Instagram tushunarsiz javob qaytardi ({r.status_code}).")
        err = data.get("error")
        if err or r.status_code >= 400:
            err = err if isinstance(err, dict) else {}
            code = err.get("code") or 0
            detail = str(err.get("error_user_msg") or err.get("message") or f"xato {r.status_code}")[:300]
            log.warning("Instagram xatosi: status=%s code=%s subcode=%s %s", r.status_code, code,
                        err.get("error_subcode"), detail)
            if code == 190:
                raise InstagramError("Instagram tokenni qabul qilmadi. Meta sahifasida yangi token olib, Railway'dagi "
                                     f"INSTAGRAM_ACCESS_TOKEN ni almashtiring.\nMeta javobi: {detail}", code=code)
            if code == 10 or 200 <= code < 300:
                raise InstagramError("Tokenda post joylash ruxsati yo'q (content_publish). Ruxsatni qo'shib, yangi "
                                     f"token oling.\nMeta javobi: {detail}", code=code)
            raise InstagramError(f"Instagram rad etdi: {detail}", code=code)
        return data

    async def account(self) -> tuple[str, str]:
        """(akkaunt id, username)."""
        if not self._account and self.unified:
            self._account = await self._unified_account()
        if not self._account:
            self._check_token()
            data = await self._request("GET", f"{self.api}/me", params={"fields": "user_id,username"})
            if isinstance(data.get("data"), list) and data["data"]:
                data = data["data"][0]
            if not data.get("user_id"):
                raise InstagramError("Instagram akkaunti aniqlanmadi. Token qaysi akkauntga olinganini tekshiring.")
            self._account = str(data["user_id"]), data.get("username") or "?"
        return self._account

    async def _unified_account(self) -> tuple[str, str]:
        """Unified Login'da /me Instagram akkaunti emas, tizim foydalanuvchisi: akkaunt alohida so'raladi."""
        found: dict[str, str] = {}
        try:
            data = await self._request("GET", f"{self.api}/me/assigned_instagram_accounts",
                                       params={"fields": "id,username", "limit": 50})
            found = {str(x["id"]): x.get("username") or "?" for x in data.get("data") or []}
        except InstagramError as e:
            if e.code != 100:  # 100: oddiy Facebook tokenida bunday bo'lim yo'q
                raise
        if not found:  # Facebook sahifasiga ulangan akkaunt
            data = await self._request("GET", f"{self.api}/me/accounts",
                                       params={"fields": "instagram_business_account{id,username}", "limit": 50})
            linked = [x["instagram_business_account"] for x in data.get("data") or []
                      if x.get("instagram_business_account")]
            found = {str(x["id"]): x.get("username") or "?" for x in linked}
        if self.username:
            found = {i: name for i, name in found.items() if name.lower() == self.username}
        if not found:
            who = f"@{self.username}" if self.username else "Instagram akkaunti"
            raise InstagramError(f"Bu tokenga {who} biriktirilmagan. Meta sahifasida token olayotganda "
                                 "Instagram akkauntini tanlang.")
        if len(found) > 1:
            names = ", ".join(f"@{n}" for n in found.values())
            raise InstagramError(f"Tokenda bir nechta akkaunt bor: {names}. Keraklisini Railway'da "
                                 "INSTAGRAM_USERNAME ga yozing.")
        return next(iter(found.items()))

    async def check_reachable(self, url: str, size: int) -> None:
        """Fayl havolasi tashqaridan ochilishini Meta'dan oldin o'zimiz tekshiramiz."""
        try:
            r = await self.http.head(url)
            ok = r.status_code == 200 and int(r.headers.get("content-length") or -1) == size
        except (httpx.HTTPError, ValueError):
            ok = False
        if not ok:
            raise InstagramError("Botning ochiq manzili (domen) ishlamayapti. Railway → Settings → Networking da domen "
                                 "borligini va uning porti botnikiga mosligini tekshiring.")

    async def publish(self, kind: str, url: str, is_video: bool, caption: str = "") -> str | None:
        """Joylaydi va post havolasini qaytaradi (havola olinmasa None)."""
        user_id, _ = await self.account()
        body: dict[str, str] = {"video_url" if is_video else "image_url": url}
        if kind == "story":
            body["media_type"] = "STORIES"
        else:
            if is_video:
                body["media_type"] = "REELS"
            if caption:
                body["caption"] = caption
        container = (await self._request("POST", f"{self.api}/{user_id}/media", json=body)).get("id")
        if not container:
            raise InstagramError("Instagram faylni qabul qilmadi.")
        await self._wait_ready(container)
        try:
            r = await self.http.post(f"{self.api}/{user_id}/media_publish", json={"creation_id": container},
                                     headers={"Authorization": f"Bearer {self.token}"})
        except httpx.HTTPError as e:
            raise InstagramError("Joylash so'roviga javob kelmadi.", maybe_published=True) from e
        if r.status_code >= 500:
            raise InstagramError(f"Joylash paytida Instagram xato qaytardi ({r.status_code}).", maybe_published=True)
        media_id = self._parse(r).get("id")
        try:
            return (await self._request("GET", f"{self.api}/{media_id}", params={"fields": "permalink"})).get("permalink")
        except InstagramError as e:
            log.warning("Instagram havolasi olinmadi: %s", e)
            return None

    async def _wait_ready(self, container: str) -> None:
        for delay in self.POLL_DELAYS:
            data = await self._request("GET", f"{self.api}/{container}", params={"fields": "status_code,status"})
            status = data.get("status_code")
            if status == "FINISHED":
                return
            if status in {"ERROR", "EXPIRED"}:
                raise InstagramError(f"Instagram faylni qayta ishlay olmadi: {data.get('status') or status}")
            await asyncio.sleep(delay)
        raise InstagramError("Instagram faylni 10 daqiqada tayyorlab ulgurmadi. Keyinroq qayta urinib ko'ring.")

    async def refresh_token(self) -> str:
        """60 kunlik yangi token (eskisi kamida 24 soatlik va hali yaroqli bo'lishi kerak)."""
        data = await self._request("GET", f"{INSTAGRAM_HOST}/refresh_access_token",
                                   params={"grant_type": "ig_refresh_token", "access_token": self.token})
        token = data.get("access_token")
        if not token:
            raise InstagramError("Yangi token kelmadi.")
        self.token = token
        return token

    async def close(self) -> None:
        await self.http.aclose()
