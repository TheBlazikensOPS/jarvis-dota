# Пост-анонс для Discord (J.A.R.V.I.S. v1.0.0)

Публикуйте после выхода релиза v1.0.0, когда ссылки на релиз уже работают. Ниже готовые тексты на русском и английском языках. Каждый язык разбит на 2 сообщения — каждое укладывается в лимит Discord (2000 символов).

---

## Русская версия

### Сообщение 1 (RU)

Скачать (JarvisVoice.exe и jarvis_voice.lua): https://github.com/TheBlazikensOPS/jarvis-dota/releases/latest
Инструкция и исходники: https://github.com/TheBlazikensOPS/jarvis-dota

Выпустил **J.A.R.V.I.S. Voice Assistant for Dota 2 v1.0.0** для Umbrella (Windows 10/11 x64). Никакого Python ставить не нужно, и свои API-ключи на старте тоже не требуются: запускаете `JarvisVoice.exe`, он сам находит папку скриптов Umbrella, копирует `jarvis_voice.lua` и скачивает речевые модели.

• **Два способа активации и два языка (RU / EN):** говорите **«Джарвис, ...»** без кнопок (офлайн Vosk, пауза конца фразы `0.8–2.6 с`) или держите **Push-to-Talk** (`V`). Язык переключается прямо в меню Umbrella.
• **Живые данные меты и телеметрия матча:** в игре ассистент видит героя, союзников, врагов, предметы, способности и время. Ответы про билды, винрейты и контрпики строятся на данных **OpenDota** и **STRATZ** (Dotabuff и dota2protracker не используются), а без сети работает встроенная офлайн-база.
• **Подсказки по драфту и контрпикам (по запросу):** автоматических всплывающих советов нет — просто назовите героев голосом, и Джарвис предложит 1–3 варианта пика по данным меты, подскажет баны и ключевые предметы.
• **Управление поиском игры голосом:** *«найди игру»*, *«поставь турбо на сервере Европа»*, *«ищи как в прошлый раз»*, *«отмени поиск»*, *«прими игру»*. Есть **Авто-принятие игры** (по умолчанию выкл) и **Спрашивать перед Ranked** (по умолчанию вкл).
• **Честные ответы:** Джарвис не говорит, что нажал кнопку или запустил поиск, если команда реально не была отправлена и выполнена.

### Сообщение 2 (RU)

• **Команды в игре:** отправка сообщений в командный/общий чат, добавление предметов в QuickBuy и автоматический **Стак кемпов** (пауза на время ТП и каста, отмена любым кликом, кнопкой **Отменить стак** или словом *«стоп»*).
• **Буфер войса тиммейтов (16 с):** запоминает последние 16 секунд звука игры без голоса самого Джарвиса, чтобы по запросу разобрать слова тиммейта и подсказать ответ.
• **Голоса и HUD:** офлайн Turbo-голоса (Piper) и облачные Neural-голоса (Edge TTS) для русского (8 голосов) и английского (6 голосов), настройка скорости/тона и анимированное **Ядро J.A.R.V.I.S.** с перетаскиванием.
• **Автообновление и диагностика (`F8`):** скрипт и `JarvisVoice.exe` обновляются автоматически (с проверкой `SHA256SUMS.txt`). По `F8` сохраняется баг-репорт с 90 с логов и снимком матча (ключи внутри маскируются).

**Важно знать:**
• **Общий бесплатный ключ и приватность:** по умолчанию запросы идут через прокси-сервер автора к Groq и Gemini (аудиофраза проходит через прокси к Groq, на сервере не сохраняется и не логируется). У общего ключа есть дневной лимит — когда он исчерпан, Джарвис попросит вставить ваш бесплатный ключ **Groq** или **Gemini** (`GROQ_API_KEY` / `GEMINI_API_KEY`).
• **Экспериментальные параметры поиска:** базово подтверждены All Pick, Single Draft, Ranked All Pick, Turbo и регионы EU West, Russia, EU East. Остальные режимы, роли и регионы — экспериментальные и включаются флагом `JARVIS_EXPERIMENTAL_QUEUE=1`.
• **Безопасность и отказ от ответственности:** `JarvisVoice.exe` не подписан, поэтому SmartScreen/антивирусы могут предупреждать (сверяйте хэш с `SHA256SUMS.txt`). Проект не связан с Valve; Umbrella — сторонняя платформа, использование на свой риск.

Меню в Umbrella: **`Скрипты -> Jarvis Voice`** (`Settings` и `Updates and Logs`).

---

## English Version

### Message 1 (EN)

Download (JarvisVoice.exe and jarvis_voice.lua): https://github.com/TheBlazikensOPS/jarvis-dota/releases/latest
Guide and source: https://github.com/TheBlazikensOPS/jarvis-dota

Released **J.A.R.V.I.S. Voice Assistant for Dota 2 v1.0.0** for Umbrella (Windows 10/11 x64). No Python installation and no personal API keys are required to start: just run `JarvisVoice.exe`—it locates your Umbrella scripts folder, installs `jarvis_voice.lua`, and downloads the voice models automatically.

• **Two activation modes & bilingual (EN / RU):** hands-free wake word **"Jarvis"** (offline Vosk, adjustable end-of-speech pause `0.8–2.6 s`) or **Push-to-Talk** (`V`). Switch languages anytime in the Umbrella menu.
• **Live meta data & match telemetry:** tracks your hero, allies, enemies, items, abilities, and match time. Builds, winrates, and counter-picks are powered by **OpenDota** and **STRATZ** (Dotabuff and dota2protracker are not used), with an offline fallback when there is no internet.
• **On-demand draft & counter-pick advice:** no automatic pop-ups—just name the heroes by voice and Jarvis suggests 1–3 meta-backed picks, bans, and key items.
• **Voice matchmaking control:** *"find a match"*, *"queue turbo on EU West"*, *"queue like last time"*, *"cancel the search"*, *"accept the match"*. Includes **Auto-accept match** (off by default) and **Confirm before Ranked** (on by default).
• **Honest action reporting:** Jarvis never claims it clicked a button or started a queue unless the command was actually sent and executed.

### Message 2 (EN)

• **In-game commands:** team/all chat messages, QuickBuy additions, and automatic **camp stacking** (pauses during TP/channeling; cancels on manual input, the **Cancel active stack** button, or saying *"stop"*).
• **Teammate voice buffer (16 s):** keeps the last 16 seconds of game audio (excluding Jarvis's own voice) to analyze what a teammate said and suggest a comeback.
• **Voices & HUD:** offline Turbo voices (Piper) and cloud Neural voices (Edge TTS) for English (6 voices) and Russian (8 voices), speed/pitch tuning, plus a draggable **Arc Reactor HUD**.
• **Auto-updates & diagnostics (`F8`):** both the Lua script and `JarvisVoice.exe` auto-update (verified via `SHA256SUMS.txt`). Press `F8` to save a 90s bug report with API keys automatically redacted.

**Good to know:**
• **Shared free key & privacy:** out of the box, requests go through the author's proxy to Groq and Gemini (voice audio passes through the proxy to Groq and is never saved or logged). The shared key has a daily limit—once reached, Jarvis asks you to paste your own free **Groq** or **Gemini** key (`GROQ_API_KEY` / `GEMINI_API_KEY`).
• **Experimental queue options:** verified defaults are All Pick, Single Draft, Ranked All Pick, Turbo, and regions EU West, Russia, EU East. Other modes, individual roles, and regions are experimental and require `JARVIS_EXPERIMENTAL_QUEUE=1`.
• **SmartScreen & disclaimer:** `JarvisVoice.exe` is unsigned, so SmartScreen/antivirus warnings may appear (verify against `SHA256SUMS.txt`). Not affiliated with Valve Corporation; Umbrella is a third-party platform—use at your own risk.

Umbrella menu: **`Scripts -> Jarvis Voice`** (`Settings` and `Updates and Logs`).
