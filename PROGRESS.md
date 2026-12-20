# PROGRESS (J.A.R.V.I.S. v1.0.0)

## Done
- Stage 8: fixed Lua callback scope, synchronized Gemini defaults, tested STRATZ cooldown, normalized Bearer and restricted Worker error logs to codes. STRATZ off in wrangler.toml. Local pytest -q 186 passed, npm test 46 passed, typecheck and source self-test passed.
- stage 0: skeleton, config, meta (OpenDota/STRATZ via proxy, cache, offline), drafts
- stage 2: Lua matchmaking (Way A/B), game.menu telemetry, language/voices, harness tests
- stage 3: matchmaking.py + queue_tables.json, i18n.py (ru/en parity), queue_prefs.py, llm_client.py (proxy and own-key chain, STT), tests
- stage 4: brain.py (deterministic find/cancel/accept intents, Ranked confirm gate 15 s + 6 s listen window, anti-lie guard, meta and draft context, result_seq speech), tests
- stage 5: documentation (user-provided, not to be rewritten)
- stage 6: worker per-category global limits (stt 1800, chat 1200, stratz 2000), per-IP limits (stt 60), docs/PROXY_DEPLOY.md numbers, .gitignore
- stage 6b: worker refunds one quota unit (install, ip, global of the category, never below zero) when the provider fetch throws, answers 429 or 5xx; chat, stt, stratz (46 worker tests)
- stage 7: installer, updater, CI, audio/tts languages
- main.py wired: first-time setup, LLMClient, MetaService + prefetch, ExeUpdater, wake-state announcements, listen window (MicListener.open_listen_window)

- Stage 9: computed SHA-256 for 16 primary downloads, updated installer fixtures to hash their own payloads. pytest -q 186 passed. Local Windows PyInstaller build and exe --self-test passed, embedded manifest matched. Live rename tested on a disposable Python executable.

- Stage 10: worker/test/limiter-smoke.mjs passed in local Miniflare (SQLite consume, rejection, refund and day isolation). Wrangler dry-run passed. Public config matched local models, flags, limits, STT and minimum version. Deployment was pending until stage 18.

- Stage 11: reviewed ТЗ.md sections 6.5 and 7. Recheck menu on Ranked confirmation, require an unambiguous answer, limit LLM output to one queue action, keep advice separate from action claims. Persist roles only on gc_started, validate saved settings against the experimental flag, handle immediate cancellation and reconnect during retries. Explicit API false is a failure.
- Checks: 197 pytest cases including Lua simulations, 46 Worker tests, TypeScript, version 1.0.0, all 11 intent examples from section 7.4. Windows exe self-test passed and embedded Python code and Lua matched source. No live Dota session.

- Stage 12: wait for a valid Lua menu and in_game heartbeat before opening microphone or loopback. Expire after 3.5 s of silence, clear commands, conversation, cached game state and Ranked confirmation. Discard delayed recognition and model results across reconnects. Answer Dota status questions using Lua connectivity only.
- Verified 203 Python tests (mock audio devices), 46 Worker tests, TypeScript, local HTTP timeout and reconnection, Windows EXE self-test and bundled modules. Live Dota, physical microphone and WASAPI device release UNVERIFIED.

- Stage 13: Validate and limit chat and Quick Buy payloads, replace unsupported completion claims, omit dialogue from timing logs. pytest -q 210 passed.

- Stage 14: Optional hidden console input, .env persistence, ten-minute notification throttle and bounded retries. Direct routing tested with synthetic credentials and MockTransport. pytest -q 213 passed.

- Stage 15: Vosk fallback and bilingual offline item and hero answers with a freshness warning. Gemini-only uses local STT instead of uploading audio to the shared proxy. pytest -q 216 passed.

- Stage 16: GC 8055 status decoded as OK, already searching, rejected or unknown. Unknown responses wait for panel evidence and never trigger a second UI search. Lua simulation and pytest -q 218 passed. Live GC still UNVERIFIED.

- Stage 17: Two checksum-verified Vosk mirrors. Windows Piper to Vosk in-memory recognition mapped Russian and English start-search phrases to find_match. One alternate RU sample was misheard. pytest -q 218 passed.

- Stage 18: Worker 48 tests, typecheck, SQLite and dry-run passed. Published with approval and preserved vars. Production HTTP 200 on health, config, Gemini Flash Lite, Groq gpt-oss-120b and synthetic Whisper via httpx. Public config matched, STRATZ still disabled. PowerShell multipart returned 400. Wrangler warning text not retained.

- Stage 19: Migrated installer, updater, audio and TTS messages to i18n, localized console status, port conflict and report confirmation. Checked ru/en placeholders. pytest -q 218 passed.

- Stage 20: Verified redirect handling for release manifests and downloads, repeated digest check before swap and portable cleanup path. pytest -q 220 passed.

- Stage 21: Added Windows build and self-test on branch pushes, release self-test and Node 24 for locked dependencies. Local pytest -q 220 passed. CI branch prepared from remote main without local commit history.

- Stage 22: Lua 5.4 and original localization hash, session reset and ACK tests, HTTP failure handling and install_id preservation. Model retry, region and whitelist integration tests. Local pytest -q 228 passed. Initial GitHub Actions run 50668049252 passed all five jobs including Windows.

- Stage 23: Reproduced WinError 32 with a running packaged copy and tested deferred replacement, post-lock SHA-256 verification, cleanup and old/new self-tests using real EXEs and a simulated release. Windows tests cover valid and changed bytes. Fresh RU and EN install with local model files passed. pytest -q 231 passed. GitHub run 50668309702 passed all five jobs before this change.

## UNVERIFIED
- Captains Mode, Random Draft, All Random, Mid Only, Ability Draft, bit mapping for positions 1-5, US East/West and SEA (no region bits configured) (JARVIS_EXPERIMENTAL_QUEUE), live GC 8055 result decoding, protobuf decode names, client_version detection
- Independent publisher checksums and update from a published GitHub release. Both Vosk mirrors matched the original hashes.
- STRATZ GraphQL schema (UNVERIFIED_STRATZ_SCHEMA), production quota boundary and alarm cleanup, Cloudflare/Groq quotas from the customer
- Public health 200 and config include gemini-3.5-flash-lite. Customer quota values UNVERIFIED.
- Live telemetry during draft, device wake-word accuracy, end-to-end voice latency and first-install time.

## Next
- Live Dota: compare UI search with a Turbo EU West search, cancel immediately, test Ranked decline and timeout, accept manually and automatically. Verify GC rejection and unknown response do not cause a second UI search.
- Verify voice, HUD, stack, team chat, Quick Buy and draft advice. Confirm STRATZ schema and quota values before enabling. No GitHub release or main update performed.
