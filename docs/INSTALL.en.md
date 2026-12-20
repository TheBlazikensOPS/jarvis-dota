# Installing J.A.R.V.I.S. Voice Assistant for Dota 2 (v1.0.0)

[Русская версия (INSTALL.ru.md)](INSTALL.ru.md)

**No Python installation** is required, and **no personal API keys** are needed to get started (until the shared daily limit is reached).

---

## Requirements

- Windows 10 or Windows 11 (x64).
- **Umbrella** scripting platform installed for Dota 2.
- A working microphone.

---

## Step 1. Download the Release

1. Go to [GitHub Releases](https://github.com/TheBlazikensOPS/jarvis-dota/releases/latest).
2. Download **`JarvisVoice.exe`** and place it in any convenient folder (for example, `C:\JarvisVoice\`).
3. Optionally, download `SHA256SUMS.txt` from the same release to verify the file in PowerShell:
   ```powershell
   Get-FileHash .\JarvisVoice.exe -Algorithm SHA256
   ```

> **SmartScreen & Antivirus Warning:** `JarvisVoice.exe` is not code-signed, so Windows SmartScreen or third-party antivirus software may flag it. Release binaries are built via GitHub Actions without UPX packing; verify the hash against `SHA256SUMS.txt` and allow execution ("More info" -> "Run anyway") if you trust the file.

---

## Step 2. First Launch of `JarvisVoice.exe`

Run `JarvisVoice.exe`. On first launch, it automatically handles setup:

1. **Creates the data folder** `%LOCALAPPDATA%\JarvisVoice\` (stores `.env`, `install.json`, `models`, `meta`, and `logs`).
2. **Installs the Lua script into Umbrella:** automatically locates your Umbrella scripts folder (you can also set the `JARVIS_UMBRELLA_DIR` environment variable) and copies `jarvis_voice.lua` there. If it cannot find the folder automatically, it asks for the path once in the console and remembers it.
3. **Downloads voice models:** fetches the small **Vosk** wake-word model for your selected language and offline **Piper** voice models (with progress bar, resume support, and SHA256 verification).
4. **Starts the local server** on `127.0.0.1:8765`.

[screenshot: JarvisVoice.exe console after successful startup]

> Keep the `JarvisVoice.exe` console window open while playing—it displays logs and lets you enter your own API key if needed. Windows autostart is not enabled by default.

---

## Step 3. Enable the Script in Dota 2 (Umbrella)

1. Launch Dota 2 with Umbrella and reload scripts. If `Jarvis Voice` does not appear in the menu, restart Dota 2.
2. Open the Umbrella menu: **`Scripts -> Jarvis Voice`**.
3. On the **`Settings`** page, turn on **`Enable`**.
4. Test it:
   - Click **`Test voice`** (inside the **`Voice tuning`** gear).
   - Hold **`Push-to-Talk`** (default `V`) or say **"Jarvis, hello"**.

[screenshot: Jarvis Voice menu in Umbrella]

---

## Switching Language (English / Russian)

1. In Umbrella, go to **`Scripts -> Jarvis Voice -> Settings -> Jarvis language`** and choose **`English`** or **`Russian`**.
2. The Vosk wake-word model for the new language downloads in the background automatically.
3. While it is downloading, wake-word detection is paused—use **Push-to-Talk** (`V`) in the meantime (Jarvis will let you know).

---

## Shared Free Key & Switching to Your Own Groq / Gemini Keys

- Out of the box, Jarvis uses the author's Cloudflare Workers proxy with shared free **Groq** and **Gemini** keys and a **STRATZ** token (**OpenDota** is queried directly from your PC; Dotabuff and dota2protracker are not used).
- When using the shared key, your recorded voice phrase (WAV) passes through the author's proxy server on its way to Groq for speech-to-text. Audio is never saved or logged on the proxy.
- The shared key has a daily limit. If the daily quota is exhausted or the proxy is unavailable, Jarvis asks you by voice and in the HUD to insert your own free **Groq** or **Gemini** key:
  1. The `JarvisVoice.exe` console opens the key registration page in your browser.
  2. Copy your key and paste it into the console—it is saved locally in `%LOCALAPPDATA%\JarvisVoice\.env`.
  3. From then on, the client connects directly to the provider, bypassing the proxy.

---

## Optional Settings (`.env`)

The configuration file is located at `%LOCALAPPDATA%\JarvisVoice\.env`. Useful options:

- `JARVIS_UMBRELLA_DIR` — manual path to your Umbrella scripts folder.
- `JARVIS_EXPERIMENTAL_QUEUE=1` — enables experimental (unverified) game modes, roles, and regions for voice matchmaking via GC.
- `AUTO_UPDATE_EXE=0` — disables automatic updates for `JarvisVoice.exe`.
- `GROQ_API_KEY` and `GEMINI_API_KEY` — your own keys, if you want to set them manually instead of through the console.
- `META_DAYS` — how many recent days of meta data to use (from `1` to `30`, default `7`).
- `META_BRACKET` — rank slice of the meta: `DIVINE_IMMORTAL` (default), `LEGEND_ANCIENT`, or `ALL`.
- `META_TTL_HOURS` — how many hours to keep the meta cache (default `12`).

---

## Updating & Uninstalling

- **Lua script updates:** checked automatically once per hour via GitHub and jsDelivr mirrors, or manually on the **`Updates and Logs`** page using **`Check for updates`**, **`Install update`**, and **`Reload scripts`**.
- **`JarvisVoice.exe` updates:** checked on startup and hourly, verified against `SHA256SUMS.txt`, and applied on exit (never updates mid-match).
- **Uninstalling:**
  1. Close `JarvisVoice.exe`.
  2. Delete `JarvisVoice.exe`.
  3. Remove `jarvis_voice.lua` from your Umbrella scripts folder.
  4. Delete `%LOCALAPPDATA%\JarvisVoice\`.

---

## Troubleshooting

- **HUD shows "Server offline":** make sure `JarvisVoice.exe` is running and **`Connection and debug -> Server port`** matches (default `8765`).
- **"Port already in use" on startup:** close any duplicate `JarvisVoice.exe` instance or free port `8765`.
- **"Update needed: Lua and server versions differ":** update the Lua script on **`Updates and Logs`** and make sure you are running the latest `JarvisVoice.exe`.
- **Collecting diagnostics:** press **`F8`** (or click **`Save bug report now`** on **`Updates and Logs`**) to save a report in `%LOCALAPPDATA%\JarvisVoice\logs\` with API keys automatically redacted.

---

## Disclaimer

This project is not affiliated with or endorsed by Valve Corporation. Umbrella is a third-party scripting platform; you use this software at your own risk and are solely responsible for complying with Valve's and Umbrella's rules.
