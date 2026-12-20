# J.A.R.V.I.S. — Voice Assistant for Dota 2 (Umbrella)

[Русская версия (README.md)](README.md)

[screenshot: J.A.R.V.I.S. Arc Reactor HUD in game]

**J.A.R.V.I.S.** is an in-game voice assistant for Dota 2 running on the Umbrella scripting platform (Windows 10/11 x64). Say "Jarvis, ..." or hold Push-to-Talk: the assistant listens, checks live match telemetry and up-to-date meta data (OpenDota and STRATZ), replies by voice, and executes commands both in-game and in the main menu.

No Python installation is required, and you do not need your own API keys to get started—until the shared daily limit is reached.

---

## Features

- **Two ways to talk:** hands-free offline wake word **"Jarvis"** (powered by Vosk, with an adjustable end-of-speech pause from `0.8` to `2.6 s`) or **Push-to-Talk** (default key `V`).
- **Bilingual (English & Russian):** switch languages directly in the Umbrella menu to change speech recognition, wake word, replies, and available voices.
- **Live meta data & match telemetry:** tracks your hero, allies, enemies, items, abilities, and match time. Build, winrate, and counter-pick answers are grounded in **OpenDota** and **STRATZ** data, with a built-in offline fallback (`dota_kb_data.json`) when there is no internet connection.
- **On-demand draft & counter-pick advice:** triggered only when you ask by voice (no automatic pop-ups). Suggests 1–3 hero picks backed by meta data, notes heroes to ban or avoid, and recommends key items against the enemy lineup.
- **Voice matchmaking control:** start or cancel search, accept matches, queue with specific mode, roles, and region, repeat your previous setup ("queue like last time"), toggle **Auto-accept match**, and guard against accidental Ranked queues with **Confirm before Ranked**.
- **Honest action reporting:** Jarvis never claims it clicked a button, started a queue, or sent a message unless the command was actually dispatched and executed. If an action fails or is blocked, it tells you why.
- **In-game commands:** send messages to team or all chat, add items to QuickBuy, and automatically stack the nearest neutral camp (pauses during teleport or channeling, cancels immediately on manual player input, menu button, or saying "stop").
- **Teammate voice buffer (16 s):** keeps the last 16 seconds of game audio (excluding Jarvis's own voice) so you can ask Jarvis what a teammate said and how to reply.
- **Choice of voices:** offline Turbo voices (Piper) and cloud Neural voices (Edge TTS) for both English (6 voices) and Russian (8 voices), with speech speed, pitch tuning, and a voice preview button.
- **Arc Reactor HUD:** animated status core and dialogue card that auto-collapses when idle, supports `80–150%` scaling, background blur, and drag-and-drop positioning.
- **Diagnostics & auto-updates:** 90-second flight recorder (up to 250 entries) with `F8` bug reports, plus automatic updates for both the Lua script and `JarvisVoice.exe` with SHA256 verification.

---

## 3-Step Installation

See [docs/INSTALL.en.md](docs/INSTALL.en.md) for a detailed walkthrough.

1. **Download the release** from [GitHub Releases](https://github.com/TheBlazikensOPS/jarvis-dota/releases/latest): grab `JarvisVoice.exe` (`SHA256SUMS.txt` and standalone `jarvis_voice.lua` are available in the same release).
2. **Run `JarvisVoice.exe`:** on first launch, it creates `%LOCALAPPDATA%\JarvisVoice\`, locates your Umbrella scripts folder, and copies `jarvis_voice.lua` there (if not found automatically, it asks for the path once and remembers it; you can also set `JARVIS_UMBRELLA_DIR`). It then downloads the Vosk and Piper voice models automatically.
3. **Enable the script in Dota 2:** reload scripts in Umbrella and turn on **`Scripts -> Jarvis Voice`** (`Enable`).

Keep the `JarvisVoice.exe` console window open while playing—it displays logs and is used if you ever need to enter your own API key.

---

## Voice Commands

| Category | Action / command | Example phrases |
| --- | --- | --- |
| Match search | Start search with your current Dota UI settings (`find_match`) | "Jarvis, find a match" |
| Queue with options | Start search with mode, region, and roles (`find_match`) | "queue turbo on EU West", "queue ranked mid" |
| Repeat last queue | Reuse your last successful queue settings | "queue like last time" |
| Cancel & accept | Cancel search (`cancel_match`) or accept match (`accept_match`) | "cancel the search", "accept the match" |
| Draft & meta | Counter-picks, draft advice, builds, and hero stats | "enemies have Axe, Lion, Terrorblade, Sniper and Jakiro — who should I pick?" |
| Chat | Send a message to team or all chat (`say_chat`) | "tell the team I'm going mid" |
| Camp stacking | Stack the nearest neutral camp (`stack_camp`) | "stack the camp" |
| QuickBuy | Add an item to QuickBuy (`quickbuy`) | "add BKB to quickbuy" |
| Teammate voice | Analyze the last 16 seconds of teammate voice chat | "what should I reply to that guy in voice?" |
| Interrupt | Stops Jarvis from speaking and cancels active stacking (`cancel`); **does not cancel match search** | "Jarvis, stop" |
| Bug report | Save a diagnostic snapshot (`bug_report`) | "save a bug report" |

**Confirm before Ranked:** when **Confirm before Ranked** is enabled (on by default) and you explicitly ask for a Ranked queue, Jarvis asks for confirmation and waits 15 seconds for "yes" or "no" (for the first 6 seconds you can answer without saying "Jarvis"). A plain "find a match" without parameters does not ask for confirmation because you already chose the mode in the Dota 2 UI.

---

## Umbrella Menu

Menu path: **`Scripts -> Jarvis Voice`**. It contains two pages: **`Settings`** and **`Updates and Logs`**.

[screenshot: Jarvis Voice menu in Umbrella]

### `Settings` Page

**Main**

- **Enable** — turns on the Jarvis voice assistant.
  - Gear **Connection and debug**: **Server port** (default `8765`), **Sound clicks** (plays a soft Dota click on Push-to-Talk), **Debug log**.
- **Push-to-Talk** (bind **Jarvis Push-to-Talk**, default `V`) — hold to talk to Jarvis directly.
- **Wake word Jarvis** — listen for the wake word without holding a key.
  - Gear **Wake recognition**: **End-of-speech pause** (`0.8–2.6 s`).
- **Jarvis language** — language for speech recognition, replies, and wake word (`Russian` / `English`).
- **Voice** — 8 Russian voices:
  - Offline (Piper): *Dmitry Turbo (0.1s)*, *Ruslan Turbo (0.1s)*, *Denis Turbo (0.1s)*, *Irina Turbo (0.1s)*.
  - Cloud (Edge TTS): *Dmitry Jarvis (Neural)*, *Dmitry Deep (Ultron)*, *Andrew Baritone (Neural)*, *Svetlana Friday (Neural)*.
- **Voice (English)** — 6 English voices (used when **Jarvis language** is set to `English`):
  - Offline (Piper): *Ryan Turbo (0.1s)*, *Lessac Turbo (0.1s)*, *Alan British Turbo (0.1s)*.
  - Cloud (Edge TTS): *Guy (Neural)*, *Ryan British (Neural)*, *Aria (Neural)*.
  - Gear **Voice tuning**: **Speech speed**, **Voice pitch (Neural)**, **Test voice**.
- **Arc Reactor HUD** — shows the animated Jarvis core and dialogue card.
  - Gear **Appearance**: **Scale** (`80–150%`), **Background blur**, **Only in match**, **Reset position**.

**Behavior**

- **Teammate voice buffer** — keeps the last 16 seconds of game audio for voice comebacks.
- **Allow chat commands** — lets Jarvis write messages to team or all chat.
- **Allow camp stacking** — lets Jarvis stack the nearest neutral camp by voice.
  - Gear **Stack settings**: **Pull second** (`51–55`, default `53`).
- **Cancel active stack** — button to stop an ongoing camp stack immediately.
- **Match search control** — lets Jarvis start, cancel, and accept match search by voice.
  - Gear **Match settings**:
    - **Auto-accept match** (off by default; runs entirely in Lua even without the Python server).
    - **Confirm before Ranked** (on by default).
    - **Client version (advanced)** — manual Dota 2 client version for GC searches with mode and region (leave empty for auto-detection).

### `Updates and Logs` Page

**Script Updates**

- **Auto update** — checks GitHub and jsDelivr mirrors once per hour and updates the Lua script automatically.
- **Check for updates**, plus **Install update** and **Reload scripts** buttons.

**Diagnostics and Logs**

- **Save bug report** (bind **Jarvis Bug Report**, default `F8`) — saves a 90-second diagnostic log along with hero, modifier, menu, and queue snapshots.
  - Gear **Report options**: **Open report in Explorer**.
- **Comment (optional)** — short note attached to the next bug report.
- **Save bug report now** and **Open logs folder** buttons.

---

## Shared Free Key & Privacy

Out of the box, Jarvis routes requests through the author's Cloudflare Workers proxy, which holds the shared **Groq**, **Gemini**, and **STRATZ** keys. This lets you try the assistant without signing up for API keys first.

What you should know:

- **Audio handling:** when using the shared key, your recorded voice phrase (WAV) passes through the author's proxy server on its way to Groq (Whisper) for speech-to-text. Audio is never saved or logged on the proxy—only request counters and error codes are logged.
- **Daily limits & installation ID:** on first launch, the client generates a local `install_id` (`%LOCALAPPDATA%\JarvisVoice\install.json`). The proxy enforces daily limits per installation, per IP, and a global daily cap.
- **When the limit runs out:** if the shared daily quota is exhausted or the proxy is unavailable, Jarvis tells you by voice and in the HUD to insert your own free **Groq** or **Gemini** key.
- **Local components:** wake-word detection (Vosk), the teammate voice buffer, and communication between Lua and `JarvisVoice.exe` run strictly locally on `127.0.0.1:8765`. API keys are automatically redacted in logs and bug reports.

---

## Using Your Own Groq or Gemini Keys

You can switch to your own free **Groq** and/or **Gemini** API key at any time, or whenever the shared daily quota runs out:

- When the quota limit is hit, the `JarvisVoice.exe` console opens the key registration page and prompts you to paste your key—it is saved locally to `%LOCALAPPDATA%\JarvisVoice\.env`.
- With your own key configured, the client talks directly to the provider, bypassing the author's proxy while keeping the same model fallback chain and safeguards.
- OpenDota meta requests continue to run directly from your PC independently.
- If you are completely offline, Jarvis falls back to the local `dota_kb_data.json` knowledge base and lets you know the data is not live.

---

## Meta Data Sources & Credits

Hero winrates, matchups, synergies, and item builds come from two open Dota 2 data sources:

- **[OpenDota](https://www.opendota.com/)** — queried directly from your PC with no API key (hero stats, matchups, item popularity, and reference data).
- **[STRATZ](https://stratz.com/)** — queried via the proxy (position/bracket winrates, matchups, synergies, and builds).

Big thanks to the **OpenDota** and **STRATZ** teams for making rich Dota 2 analytics accessible.

- **Dotabuff and dota2protracker are not used** (they do not offer a public API and enforce bot protection).
- Default meta slice: **last 7 days, Divine rank and above** (configurable in `.env`).
- Meta responses are cached locally in `%LOCALAPPDATA%\JarvisVoice\meta\` (12-hour default TTL, cleared on patch change). If the network is unavailable or too slow, Jarvis falls back to `dota_kb_data.json`.

---

## Experimental Modes, Roles, and Regions

When you request a specific game mode, role, or region by voice, Jarvis starts the search directly via the Game Coordinator. Verified options work out of the box; unverified ones are marked as experimental:

| Parameter | Verified (enabled by default) | Experimental (`JARVIS_EXPERIMENTAL_QUEUE=1`) |
| --- | --- | --- |
| **Mode** | All Pick, Single Draft, Ranked All Pick, Turbo | Captains Mode, Random Draft, All Random, Mid Only, Ability Draft, and other modes |
| **Roles** | All 5 roles selected for Ranked; no role filter for other modes | Selecting specific individual lane roles |
| **Region** | EU West, Russia, EU East | All other regions |

To enable experimental queue options, add the following to `%LOCALAPPDATA%\JarvisVoice\.env` (or your Windows environment variables):

```env
JARVIS_EXPERIMENTAL_QUEUE=1
```

Without this flag, Jarvis will not guess unverified parameters—it tells you honestly that the requested mode, role, or region is not supported yet and suggests verified options.

---

## Updating & Uninstalling

- **Lua auto-update:** checks `latest.txt` hourly across GitHub and jsDelivr mirrors, creates a `.backup`, and updates right from the `Updates and Logs` page.
- **`JarvisVoice.exe` auto-update:** checks on startup and every hour, verifies the download against `SHA256SUMS.txt`, and swaps the binary on exit (never updates mid-match). Set `AUTO_UPDATE_EXE=0` in `.env` to disable it.
- **Uninstall:** close `JarvisVoice.exe`, delete `JarvisVoice.exe`, remove `jarvis_voice.lua` from your Umbrella scripts folder, and delete `%LOCALAPPDATA%\JarvisVoice\`. Windows autostart is not enabled by default.

---

## Troubleshooting

- **HUD shows "Server offline":** make sure `JarvisVoice.exe` is running and that `Connection and debug -> Server port` matches (default `8765`).
- **Port already in use on startup:** another instance of `JarvisVoice.exe` is already running or another app is using port `8765`. Close the duplicate instance or change the port.
- **Wake word stops working right after switching language:** the Vosk model for the new language downloads in the background. Use Push-to-Talk (`V`) until it finishes.
- **"Update needed: Lua and server versions differ":** update the Lua script in `Updates and Logs` or download the latest `JarvisVoice.exe` from GitHub Releases.
- **Queue with mode/region starts without applying parameters:** Dota 2's client version could not be detected automatically for the GC request, so Jarvis fell back to clicking Play in the Dota UI. Try again once the menu state refreshes, or set the version manually in `Match settings -> Client version (advanced)`.
- **Draft isn't read automatically:** automatic draft-screen telemetry is not confirmed in the current API, so name the heroes by voice during drafting. Once the match starts, allies and enemies are read automatically.

---

## SmartScreen & Antivirus Warning

- `JarvisVoice.exe` is not code-signed, so Windows SmartScreen or third-party antivirus software may show a warning on download or first run.
- Release binaries are built transparently via GitHub Actions without UPX packing.
- You can verify the executable's integrity against the official `SHA256SUMS.txt` file attached to each GitHub Release.

---

## Disclaimer

J.A.R.V.I.S. Voice Assistant for Dota 2 is not affiliated with or endorsed by Valve Corporation. Dota 2 is a registered trademark of Valve Corporation.

Umbrella is a third-party scripting platform also unrelated to Valve. Use this project at your own risk; complying with Valve's and Umbrella's rules is solely the user's responsibility.
