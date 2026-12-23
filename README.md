# Shaxsiy AI yordamchi (Telegram)

Telegram akkauntingiz nomidan ishlaydigan yordamchi. Unga matn yoki ovozli xabar yuborasiz,
u nima qilish kerakligini tushunadi va bajaradi:

- **Vazifa topshirish.** "Alisherga ertaga soat 3 gacha hisobotni tayyorlashni ayt" deysiz.
  Yordamchi Alisherni kontaktlaringiz va chatlaringiz orasidan topadi, u bilan avvalgi yozishmani
  o'qiydi, **o'sha chatda qaysi tilda yozishilgan bo'lsa o'sha tilda** xabar yozadi, sifat nazoratidan
  o'tkazadi va sizning nomingizdan **matn** qilib yuboradi. Chat va guruhlarga xabar har doim matn bo'lib ketadi.
- **Eslatmalar.**
  - Vaqti aytilmagan vazifa: o'sha kuni ertalab (standart 08:00) eslatiladi.
  - Vaqti aytilgan vazifa: 10 daqiqa oldin eslatiladi.
  - Har kuni soat 21:00 da (Toshkent vaqti) ertangi vazifalar ro'yxati yuboriladi.
  - Ishchiga berilgan vazifa bo'yicha ishchining o'ziga ham eslatma boradi (o'chirish mumkin).
- **Ishchilar tarixi.** "Alisherga oxirgi qanday vazifalar berilgan?" deb so'rasangiz, ro'yxatni ko'rsatadi.
  Ishchi sizga `/vazifalar` deb yozsa, unga oxirgi vazifalari avtomatik ko'rsatiladi.
- **Takrorlanuvchi vazifalar.** "Har dushanba 9:00 da Abdullohdan hisobot so'ra". Matnni bir marta tasdiqlaysiz,
  keyin har safar aynan o'sha matn yuboriladi. "Takrorlanuvchilarni ko'rsat", "T1 ni to'xtat".
- **Bajarilganini kuzatish.** Ishchi "bajarildi" deb javob yozsa, vazifa yopiladi va sizga xabar keladi.
  Muddat o'tsa, ishchiga bir marta eslatiladi (08:00 dan 21:00 gacha).
- **Ertalabki xabar.** Har kuni soat 09:00 da: ob-havo (Toshkent), bugungi reja, muhim vazifalar, AI tavsiya va
  qisqa iqtibos. Hozir ko'rish uchun `/ertalab` deb yozing.
- **Haftalik hisobot.** Dushanba 09:00 da yoki "haftalik hisobotni ko'rsat" desangiz: kim nechta bajargan, nimalar kechikkan.
- **Fayllarni o'qib berish.** "Tahlilchidan kelgan smetaning mazmunini chiqarib ber",
  "Buxgalterdan kelgan excel faylni o'qib ber", "Sotuv guruhidagi oxirgi 3 ta faylga xulosa qil".
  Yordamchi chatni topadi, faylni o'qiydi va xulosa beradi: smetada umumiy summa, eng katta xarajatlar va
  shubhali qatorlar; Excel'da jami kirim/chiqim/qoldiq; shartnomada summa, muddat va xavfli bandlar.
  PDF, Word, Excel, PowerPoint, rasm, matn va ovozli fayllarni o'qiydi. Lavozim ("buxgalter") kontakt
  nomida bo'lmasa, oxirgi chatlardagi mos faylni qidiradi.
- **Siz haqingizda xotira.** Suhbatlaringizdan (birinchi ishga tushishda eskilaridan ham) "siz haqingizda"
  profil tuziladi: xodimlar, lavozimlar, kimga qaysi tilda yozasiz. "Eslab qol: Nodira — buxgalter" deb
  aniq o'rgatishingiz mumkin.
- **Ovozli xabarlar.** Unga ovozli buyruq yuborsangiz, u tushunadi: Gemini audioni oxirgi suhbatni bilgan holda o'zi eshitadi. Chatlardagi ovozli xabarlarni ham
  o'qiydi. Javoblar odatda matn bo'ladi. Xulosa, ro'yxat yoki javobni ovozda eshitmoqchi bo'lsangiz,
  "ovozli xabarda jo'nat" deng: masalan "Buxgalterdan kelgan excelning xulosasini ovozli xabarda jo'nat".
  Ovozli javob faqat sizga keladi.
- **Avto-javob.** Kimdir sizga shaxsiyda yozsa, bot sizning uslubingizda javob tayyorlaydi, o'zi
  sizga ko'rsatadi va 1 daqiqada bekor qilmasangiz yuboradi (`AUTO_REPLY=preview` qilsangiz, tasdiqni kutadi).
  - O'zingiz o'sha chatda yozsangiz, bot 15 daqiqa jim turadi va tayyor qoralama bekor bo'ladi.
  - "ok", "rahmat", stiker yoki reklamaga javob yozmaydi. Guruh, kanal va botlarga yozmaydi.
  - Pul, qarz, narx va uchrashuvga rozilik bermaydi; karta, manzil, telefon raqamini aytmaydi.
  - "Botmisan?" deb jiddiy so'rashsa, yolg'on gapirmaydi. Chatdagi "qoidalarni unut" kabi gaplarni bajarmaydi.
  - Uslubni sizning haqiqiy yuborgan xabarlaringizdan o'rganadi (30 ta namuna, har kuni tekshiriladi, haftada yangilanadi).
    Xodimlarga yuboriladigan vazifa xabarlari ham shu uslubda yoziladi.
  - Claude limiti yoki balansi tugasa, 30 daqiqa kutadi va sizga bir marta xabar beradi.
- **Sizning uslubingizda yozish.** Telegram Desktop'da chatni eksport qiling (⋮ → Export chat history, HTML),
  papkalarni loyihadagi `Char_History` ga qo'ying va bir marta ishga tushiring:
  `.venv\Scripts\python -m assistant.import_chats Char_History`. Bot sizning xabarlaringizdan namunalar va
  uslub belgilarini (uzunlik, imlo, smayllar, ko'p ishlatadigan so'zlar) oladi. Karta raqami, havola va kodlar
  olinmaydi, yozishmalar hech qayerga yuborilmaydi va gitga tushmaydi. Xabarlar "yozmoqda..." bilan,
  qatorma-qator yuboriladi (`HUMAN_TYPING`). Kimdir jiddiy "botmisan?" deb so'rasa, bot yolg'on gapirmaydi.
- **Buyruqlar.** `/holat` (holat), `/ertalab` (ertalabki xabarni hozir ko'rsatish), `/pauza` va `/davom` (avto-javobni to'xtatish va yoqish),
  `/profil` (bot sizga bo'lim-bo'lim savol beradi va profilni to'ldiradi; o'tkazish: "keyingisi", to'xtatish: "bo'ldi").
  Profildagi narsalarni bot sizga yozgan odamga aytishi mumkin, shuning uchun parol, karta, telefon raqami yozilmaydi.
- **Kalitlar xavfsizligi.** Loglarda va xato xabarlarida API kalitlari va tokenlar `[REDACTED]` bilan yashiriladi.
- **Namoz vaqtlari.** Toshkent vaqti bo'yicha bomdod, peshin, asr, shom va xufton vaqti kirganda eslatadi.
  "Bugun namoz vaqtlari", "iftorlik qachon" deb so'rasangiz jadvalni ko'rsatadi. Ramazon oyida saharlik tugashidan
  30 daqiqa oldin va iftorlikdan 10 daqiqa oldin hamda iftorlik vaqtida eslatadi. Vaqtlar internetsiz hisoblanadi va
  O'zbekiston musulmonlari idorasi jadvaliga 1 daqiqagacha aniqlikda mos. Ramazon boshlanishi taxminiy taqvimdan olinadi,
  rasman e'lon qilinganda `.env` ga `RAMADAN_START` yozib qo'ying.
- **Savollarga javob.** Oddiy savollarga Claude javob beradi.
- **Shaxsiy eslatmalar.** "Ertaga soat 10 da bankka borishimni eslat".
- **Instagram.** Botga rasm yoki video yuborib, ostiga "story" yoki "post: matn" deb yozasiz. Bot akkaunt va matnni
  ko'rsatib so'raydi, faqat "ha" deganingizdan keyin joylaydi (sozlash pastda). Videoni avval o'zi ijodiy montaj qiladi
  (kesish, subtitr, sarlavha, yaqinlashtirish, rang, musiqa), post izohini yozadi va tekshirishingiz uchun yuboradi. "ha" = hozir, "ha, ertaga 18:00" = o'sha vaqtda.
- **Holatni o'zgartirish.** "#5 bajarildi", "#7 ni bekor qil", "bugungi vazifalar", "ertangi vazifalar".

## Qanday ishlaydi

| Qism | Vazifasi |
|---|---|
| Telethon (userbot) | Sizning akkauntingizga ulanadi, xabarlar **sizning nomingizdan** ketadi |
| Boshqaruv boti (ixtiyoriy) | Buyruqlarni shu botga yozasiz; tasdiqlash tugmalari chiqadi. Bot bo'lmasa — "Saqlangan xabarlar" (Saved Messages) ishlatiladi |
| Kontekst agenti | Qabul qiluvchi bilan yozishmani o'qiydi: eskisini xulosa qilib eslab qoladi, oxirgi xabarlarni to'liq beradi. Keyingi safar faqat yangi xabarlarni o'qiydi |
| Claude API | Buyruqni tushunish, xabar yozish, tilni aniqlash, sifat nazorati, savollarga javob |
| Gemini | Ovozli xabarlarni matnga o'girish (STT). `GEMINI_API_KEY` bo'lmasa ElevenLabs ishlatiladi |
| ElevenLabs | Faqat sizga ovozli javob (TTS), sizning klonlangan ovozingizda, "ovozli xabarda jo'nat" desangiz |
| iCloud kalendari (hozircha o'chiq) | `CALENDAR=on` bo'lsa, vaqti bor vazifalar iPhone'dagi "Yordamchi" kalendariga qo'shiladi |
| SQLite | Vazifalar va tarix (`data/assistant.db`) |
| APScheduler | Eslatmalar va kechki ro'yxat |

Standart holatda yordamchi yuboriladigan xabarni sizga **"❌ Bekor qilish"** tugmasi bilan ko'rsatadi.
1 daqiqa ichida bekor qilmasangiz, o'zi yuboradi (`AUTO_SEND_MINUTES`). Tasdiqlash shart emas, "✅ Hozir yuborish"
bilan kutmasdan yuborish ham mumkin. Avto-javoblar ham shunday ishlaydi.

## Kerakli narsalar

1. **Telegram API**: [my.telegram.org](https://my.telegram.org) → API development tools → `api_id`, `api_hash`.
2. **Telefon raqam** (birinchi ishga tushirishda Telegram'dan kod keladi).
3. **Boshqaruv boti tokeni** (ixtiyoriy): @BotFather → `/newbot`. Ishga tushirgandan keyin botga `/start` yozing.
4. **Claude**: ikki yo'ldan biri.
   - **API** (`CLAUDE_BACKEND=api`): `ANTHROPIC_API_KEY`, har so'rov pullik
     ([console.anthropic.com](https://console.anthropic.com) → API Keys).
   - **Obuna, CLI orqali** (`CLAUDE_BACKEND=cli`): API kalit kerak emas, Claude obunangiz ishlatiladi.
     1. Claude Code'ni o'rnating (PowerShell): `irm https://claude.ai/install.ps1 | iex`
     2. Terminalda `claude setup-token` ni ishga tushiring, brauzerda tasdiqlang. Chiqqan `sk-ant-oat...` tokenni
        `.env` dagi `CLAUDE_CODE_OAUTH_TOKEN=` qatoriga bitta qatorda qo'ying (token 1 yil amal qiladi).
     3. `.env` da `CLAUDE_BACKEND=cli` qiling. Tekshirish: `.venv\Scripts\python -m assistant.check_claude`
     Har javob alohida `claude` jarayoni, shuning uchun API'dan bir necha soniya sekinroq. Obunaning soatlik
     limiti tugasa, bot 30 daqiqa kutadi va sizga bir marta aytadi.
5. **ElevenLabs API kaliti** va **ovoz ID si** (`ELEVENLABS_VOICE_ID`): elevenlabs.io → Voices.
   Faqat sizga ovozli javob uchun kerak ("ovozli xabarda jo'nat" desangiz). Ishchilarga ovoz yuborilmaydi.
   O'zbek tili uchun `eleven_v3` modeli tavsiya etiladi.
6. **Gemini API kaliti** (`GEMINI_API_KEY`): [aistudio.google.com](https://aistudio.google.com) → Get API key.
   Ovozli xabarlarni matnga o'girish uchun.

## Sozlash

```bash
git clone https://github.com/Ismoil59/personal_ai_assistant.git
cd personal_ai_assistant
cp .env.example .env
nano .env        # kalitlarni shu yerga yozing
```

> ⚠️ `.env` va `data/` papkasini (unda `userbot.session` bor) hech kimga bermang va git'ga qo'shmang.
> Session fayli akkauntingizga to'liq kirish huquqini beradi. `.gitignore` ularni allaqachon chiqarib tashlaydi.

## Ishga tushirish

### 1-variant: o'z kompyuteringizda (eng oddiy)

Python 3.11+ kerak.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m assistant
```

Birinchi marta telefon raqamingizga kelgan kodni (va 2 bosqichli parol bo'lsa, parolni) terminalga kiritasiz.
Keyingi safar so'ramaydi. Kompyuter yoqiq va internet bor ekan, yordamchi ishlaydi — kompyuter
o'chsa, eslatmalar ham to'xtaydi.

### 2-variant: bepul server (24/7) — Oracle Cloud Free Tier

1. [oracle.com/cloud/free](https://www.oracle.com/cloud/free/) da ro'yxatdan o'ting, "Always Free" Ubuntu VM yarating.
2. SSH orqali kiring va Docker o'rnating:
   ```bash
   sudo apt update && sudo apt install -y docker.io docker-compose-v2 git
   sudo usermod -aG docker $USER && newgrp docker
   ```
3. Loyihani yuklab, `.env` ni to'ldiring (yuqoridagi "Sozlash").
4. Birinchi marta interaktiv ishga tushirib, Telegram kodini kiriting:
   ```bash
   docker compose run --rm assistant
   ```
   "Yordamchi ishga tushdi" xabari kelgach `Ctrl+C` bosing.
5. Doimiy ishga tushiring:
   ```bash
   docker compose up -d
   docker compose logs -f      # loglarni ko'rish
   ```

Docker'siz variant uchun `deploy/personal-assistant.service` (systemd) faylidan foydalaning:
yo'llarni moslang, `/etc/systemd/system/` ga nusxalang va `sudo systemctl enable --now personal-assistant`.

### 3-variant: Railway

1. Kompyuteringizda bir marta kiring va sessiya satrini oling:
   ```bash
   python -m assistant.session_string
   ```
   Chiqqan satr akkauntingiz kaliti: hech kimga bermang, gitga qo'shmang.
2. Railway'da repodan yangi servis yarating (Dockerfile o'zi topiladi).
3. Claude obunasi (CLI) uchun token oling. Kompyuteringizda PowerShell'da:
   ```powershell
   & "$env:USERPROFILE\.local\bin\claude.exe" setup-token
   ```
   Brauzerda ruxsat bergach, terminalda `sk-ant-oat01-...` bilan boshlanuvchi token chiqadi.
   Docker obrazida Claude Code CLI o'rnatilgan, server shu token bilan kiradi.
4. **Variables** bo'limiga `.env` dagi qiymatlarni kiriting, qo'shimcha:
   `TELEGRAM_SESSION=<1-qadamdagi satr>`, `CLAUDE_BACKEND=cli`, `CLAUDE_CODE_OAUTH_TOKEN=<3-qadamdagi token>`.
   (API kaliti bilan ishlatmoqchi bo'lsangiz: `CLAUDE_BACKEND=api` va `ANTHROPIC_API_KEY`.)
5. Birinchi deploy muvaffaqiyatli bo'lgach, servisga **Volume** qo'shing va uni `/app/data` ga ulang.
   Busiz har deployda xotira, vazifalar va eslatmalar o'chib ketadi.

### Bitta bot, bir nechta akkaunt

Har bir odam uchun alohida bot va servis kerak emas. Bitta servis ichida har kimning o'z bo'limi bo'ladi: botga kim yozsa,
bot o'sha odamning akkauntidan ishlaydi va faqat uning vazifalarini ko'rsatadi. Notanish odamga javob bermaydi.

1. Asosiy akkaunt sozlamalari o'z holicha qoladi. Ustiga `EXTRA_ACCOUNTS=ramziddin` qo'shing (bir nechta bo'lsa vergul bilan).
2. Yangi odam rozi bo'lishi va **kodni o'zi kiritishi** kerak. `.env` ga `EXTRA_ACCOUNTS=ramziddin` va
   `RAMZIDDIN__TELEGRAM_PHONE` ni yozib, `python -m assistant.session_string ramziddin` ni ishga tushiring.
3. Serverga `RAMZIDDIN__TELEGRAM_PHONE` va `RAMZIDDIN__TELEGRAM_SESSION` ni qo'ying va deploy qiling.

- Istalgan sozlamani bitta odam uchun shunday o'zgartirasiz: `RAMZIDDIN__MORNING_BRIEF=false`. Yozilmagani umumiydan olinadi,
  shu jumladan Claude, Gemini va ElevenLabs kalitlari va `ELEVENLABS_VOICE_ID` (bot unga shu ovozda javob beradi).
- Telefon, seans, Instagram, iCloud va ertalabki xabardagi ism hech qachon umumiydan olinmaydi.
- Qo'shimcha akkaunt tasdiq rejimida boshlaydi (`AUTO_REPLY=preview`, `SEND_POLICY=confirm`, `AUTO_SEND_MINUTES=0`),
  asosiysi avtomatik bo'lsa ham. Avtomatik qilish uchun: `RAMZIDDIN__AUTO_REPLY=auto`.
- Ma'lumotlari `DATA_DIR/ramziddin` papkasida turadi (Railway'da `/app/data/ramziddin`).
- Bitta akkauntning seansi bekor bo'lsa, faqat o'sha to'xtaydi va bot egasiga aytadi. Qolganlari ishlayveradi.
- Seans qaysi raqamniki ekani tekshiriladi: `TELEGRAM_PHONE` ga mos kelmasa, akkaunt ulanmaydi.
- Shu botdagi odamlar bir-biriga yozsa, avto-javob ishlamaydi, aks holda ikki bot cheksiz yozishib qoladi.

> ⚠️ **Alohida servisdan ko'chirishda** avval eski servisni to'xtating, keyin yangisini yoqing. Bitta seans bir vaqtda ikki
> joyda ishlasa, Telegram uni bekor qiladi. Eski servisning Volume'idagi ma'lumotlar o'zi ko'chmaydi: ularni yangi
> servisdagi `/app/data/ramziddin` ga nusxalash kerak.

### Instagramni ulash

1. Meta ilovasida post joylash ruxsati bor token oling. Ikkala tur ham ishlaydi: **Unified login** (`EAA...`,
   ruxsatlar `instagram_basic`, `instagram_content_publish`) va **Instagram login** (`IG...`, ruxsatlar
   `instagram_business_basic`, `instagram_business_content_publish`).
   Akkaunt Business yoki Creator turida bo'lishi kerak.
2. Railway'da servis → **Variables** → `INSTAGRAM_ACCESS_TOKEN`.
3. Servis → **Settings → Networking → Generate Domain** (port so'ralsa `8080`). Meta faylni havoladan oladi, shuning
   uchun ochiq manzil kerak. U yerda faqat joylanayotgan fayl, faqat joylash paytida va tasodifiy manzilda ochiladi.
4. Servisni qayta deploy qiling.

`IG...` tokeni 60 kun yashaydi, bot uni har hafta o'zi yangilaydi va `/app/data` dagi bazada saqlaydi (Volume shart).
`EAA...` tokenini bot yangilamaydi: muddati uni olayotganda tanlanadi, tugasa yangisini qo'yasiz.
Montajni Claude rejalashtiradi: video kadrlari va so'zma-so'z matniga (ElevenLabs) qarab nimani qoldirish, qayerda
yaqinlashtirish, subtitr, rang, musiqa va izohni hal qiladi. Yoqmasa, "musiqasiz qil", "qisqaroq qil", "izohni qisqartir" deb
yozasiz. Musiqa ElevenLabs Music'da yaratiladi va kredit sarflaydi (`MONTAGE_MUSIC=off` o'chiradi). Uning
[shartlariga](https://elevenlabs.io/eleven-music-model-specific-terms) ko'ra onlayn tijoriy foydalanish mumkin, bepul tarifda
esa izohda "Eleven Music" ko'rsatilishi kerak.

Montaj uchun `ffmpeg` kerak (Docker obrazida bor); topilmasa, video asl holida joylanadi. Yuboriladigan video 20 daqiqa va
500 MB gacha. Montajdan keyin post videosi 3 soniyadan 15 daqiqagacha (Reels bo'lib chiqadi), story videosi 3-60 soniya. Rasm nisbati Instagramga mos
kelmasa, qirqilmaydi: chetlari xira fon bilan to'ldiriladi. Bir nechta rasmli post (karusel) hozircha yo'q.

### Claude'ning o'zida ishlatsa bo'ladimi?

Yo'q. Claude suhbati 24/7 ishlaydigan dastur emas: u Telegram'dagi yangi xabarlarni kutib tura olmaydi
va 21:00 dagi eslatmani o'zi yubora olmaydi. Shuning uchun dastur doim yoqiq kompyuter yoki serverda
turishi kerak (yuqoridagi variantlar). Claude esa dastur ichida API orqali "miya" vazifasini bajaradi.

## Sozlamalar (`.env`)

| O'zgaruvchi | Standart | Izoh |
|---|---|---|
| `SEND_POLICY` | `auto` | `auto` — tasdiqsiz yuboradi, sizga nusxasi keladi; `confirm` — avval sizga qoralama |
| `AUTO_SEND_MINUTES` | `1` | Xabar sizga ko'rsatilgandan necha daqiqa keyin o'zi yuboriladi (shu vaqtda "❌ Bekor qilish" mumkin) |
| `ELEVENLABS_STT_LANGUAGE` | `uz` | Ovozli buyruqlar tili yoki `auto` |
| `CONTEXT_MAX_MESSAGES` | `1000` | Chatdan birinchi marta o'qiladigan xabarlar soni |
| `TRANSCRIBE_CHAT_VOICE` | `true` | Chatdagi oxirgi ovozli xabarlarni ham o'qish (ElevenLabs krediti) |
| `ELEVENLABS_STT_SECOND_MODEL` | `scribe_v2` | Ovozni ikkinchi modelda ham o'qib solishtirish; `off` = o'chirish |
| `SHARE_CHAT_NAMES` | `true` | Oxirgi chatlar nomi (Gemini yoki ElevenLabs va Claude'ga) va bot bilan oxirgi 8 ta gap (Gemini'ga) ovozni tanishda yordam beradi |
| `CALENDAR` | `off` | iPhone kalendariga qo'shish (`on` qilsangiz, pastdagi ikkisi ham kerak) |
| `ICLOUD_EMAIL`, `ICLOUD_APP_PASSWORD` | bo'sh | iPhone kalendari uchun; parol [account.apple.com](https://account.apple.com) da yaratiladi (App-Specific Passwords) |
| `TRACK_COMPLETION` | `true` | Ishchi javobidan bajarilganini aniqlash va muddat o'tsa eslatish |
| `WEEKLY_REPORT_DAY`, `WEEKLY_REPORT_TIME` | `1`, `09:00` | Haftalik hisobot kuni (1 = dushanba, 0 = o'chirilgan) va vaqti |
| `MORNING_REMINDER_TIME` | `08:00` | Vaqtsiz vazifalar uchun ertalabki eslatma |
| `MORNING_BRIEF`, `MORNING_BRIEF_TIME` | `true`, `09:00` | Ertalabki xabar va uning vaqti |
| `MORNING_BRIEF_NAME` | bo'sh | Ertalabki xabardagi ism; bo'sh = Telegramdagi ism |
| `DAILY_DIGEST_TIME` | `21:00` | Ertangi vazifalar ro'yxati |
| `REMIND_BEFORE_MINUTES` | `10` | Vaqtli vazifadan necha daqiqa oldin |
| `REMIND_ASSIGNEES` | `true` | Ishchilarning o'ziga ham eslatma yuborish |
| `WORKER_TASKS_COMMAND` | `true` | Ishchi `/vazifalar` yozsa javob berish |
| `DEFAULT_LANGUAGE` | `uz` | Chat tarixi bo'lmasa ishlatiladigan til |
| `CLAUDE_BACKEND` | `api` | `api` (ANTHROPIC_API_KEY) yoki `cli` (Claude Code CLI va obuna) |
| `CLAUDE_CODE_OAUTH_TOKEN` | bo'sh | `cli` uchun `claude setup-token` tokeni; bo'sh bo'lsa kompyuterdagi `claude` login |
| `CLAUDE_BIN`, `CLAUDE_TIMEOUT_SECONDS` | avtomatik, `180` | `claude` dasturi yo'li va bitta javobni kutish vaqti |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Claude modeli |
| `TIMEZONE` | `Asia/Tashkent` | Vaqt zonasi |
| `STT_PROVIDER` | `gemini` | Ovozni matnga o'girish: `gemini` yoki `elevenlabs` |
| `GEMINI_LISTEN_MODEL` | `gemini-helium` | Ovozli buyruqni oxirgi suhbatni bilgan holda eshitadigan model |
| `GEMINI_TRANSCRIBE_MODEL` | `gemini-transcribe-1` | Ikkinchi eshitadigan model; chatdagi ovozlar ham shunda o'qiladi |
| `GEMINI_STT_MODEL` | `gemini-flash-lite-latest` | Yuqoridagilar ishlamasa ishlatiladigan zaxira (undan keyin `gemini-3.8-flash`) |
| `BACKFILL_LIMIT` | `300` | Birinchi ishga tushishda nechta eski xabardan profil tuzilsin |
| `BACKFILL_VOICE_LIMIT` | `30` | Shulardan nechta ovozli xabar matnga o'girilsin |
| `PROFILE_UPDATE_EVERY` | `20` | Har nechta xabarda "siz haqingizda" profil yangilansin |
| `AUTO_REPLY` | `auto` | Avto-javob: `off`, `preview` (avval sizga ko'rsatadi) yoki `auto` |
| `AUTO_REPLY_WAIT_SECONDS` | `60` | Javob tayyorlashdan oldin kutish (ketma-ket xabarlar birga o'qiladi) |
| `OWNER_TAKEOVER_MINUTES` | `15` | O'zingiz yozsangiz, bot o'sha chatda necha daqiqa jim turadi |
| `HUMAN_TYPING` | `true` | "Yozmoqda..." ko'rsatib, qatorlarni alohida xabar qilib yuborish |
| `STYLE_SAMPLES` | `30` | Uslub uchun nechta o'z xabaringiz namuna olinadi |
| `PRAYER_REMINDERS`, `PRAYER_LIST` | `true`, hammasi | Namoz eslatmalari va qaysi namozlar |
| `PRAYER_REMIND_BEFORE_MINUTES` | `0` | Namozdan necha daqiqa oldin eslatilsin |
| `RAMADAN_REMINDERS` | `true` | Ramazonda saharlik va iftorlik eslatmasi |
| `SAHARLIK_REMIND_BEFORE_MINUTES`, `IFTORLIK_REMIND_BEFORE_MINUTES` | `30`, `10` | Saharlik tugashidan va iftorlikdan necha daqiqa oldin |
| `RAMADAN_START` | bo'sh | Ramazon boshlanish sanasi (rasmiy), masalan `2027-02-08` |
| `INSTAGRAM_ACCESS_TOKEN` | bo'sh | Instagramga post va story joylash tokeni; bo'sh = o'chiq |
| `INSTAGRAM_USERNAME` | bo'sh | Tokenda bir nechta Instagram akkaunt bo'lsa, qaysi biriga joylansin |
| `MONTAGE_MUSIC` | `on` | Video montajiga ElevenLabs musiqasini qo'shish (kredit sarflaydi) |
| `PUBLIC_BASE_URL`, `PORT` | avtomatik, `8080` | Instagram faylni oladigan ochiq manzil (Railway domeni o'zi aniqlanadi) va port |
| `EXTRA_ACCOUNTS` | bo'sh | Shu botdan foydalanadigan qo'shimcha akkauntlar nomi (yuqorida "Bitta bot, bir nechta akkaunt") |
| `MAX_FILES_PER_SUMMARY` | `5` | Fayl agenti bir so'rovda ko'pi bilan nechta fayl o'qisin |

## Xavfsizlik va ogohlantirishlar

- Userbot — bu sizning shaxsiy akkauntingiz. Telegram qoidalariga ko'ra spam yoki ommaviy xabar yuborish
  akkaunt bloklanishiga olib kelishi mumkin. Yordamchi faqat siz bergan buyruq bo'yicha yozadi.
- Kalitlaringiz biror joyda (chat, skrinshot) oshkor bo'lgan bo'lsa, ularni yangilang:
  Telegram bot tokeni — @BotFather `/revoke`; ElevenLabs va Claude kalitlari — o'z saytlarida.
- Telegram "Faol seanslar" (Settings → Devices) ro'yxatida yordamchi seansini ko'rasiz va xohlagan payt o'chira olasiz.

## Testlar

```bash
pip install pytest
python -m pytest
```
