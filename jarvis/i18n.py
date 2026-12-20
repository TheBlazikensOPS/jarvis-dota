from __future__ import annotations

from jarvis.config import DEFAULT_LANG, normalize_lang

_TEXTS: dict[str, dict[str, str]] = {
    "installer_lua_install": {"ru": "[J.A.R.V.I.S.] Скрипт установлен: {path}", "en": "[J.A.R.V.I.S.] Script installed: {path}"},
    "installer_lua_update": {"ru": "[J.A.R.V.I.S.] Скрипт обновлён: {path} (резервная копия: .backup)", "en": "[J.A.R.V.I.S.] Script updated: {path} (backup saved as .backup)"},
    "installer_lua_current": {"ru": "[J.A.R.V.I.S.] Скрипт jarvis_voice.lua в Umbrella актуален.", "en": "[J.A.R.V.I.S.] jarvis_voice.lua in Umbrella is up to date."},
    "installer_lua_no_src": {"ru": "[J.A.R.V.I.S.] Файл jarvis_voice.lua не найден рядом с программой.", "en": "[J.A.R.V.I.S.] jarvis_voice.lua was not found next to the program."},
    "installer_lua_no_dir": {"ru": "[J.A.R.V.I.S.] Папка скриптов Umbrella не найдена. Скопируйте {name} в неё вручную.", "en": "[J.A.R.V.I.S.] Umbrella scripts folder not found. Copy {name} into it manually."},
    "installer_lua_fail": {"ru": "[J.A.R.V.I.S.] Не удалось скопировать скрипт: {err}", "en": "[J.A.R.V.I.S.] Could not copy the script: {err}"},
    "installer_enable": {"ru": "[J.A.R.V.I.S.] Включите скрипт в Umbrella: Scripts, Jarvis Voice (Reload Scripts, если Дота уже открыта).", "en": "[J.A.R.V.I.S.] Enable the script in Umbrella: Scripts, Jarvis Voice (Reload Scripts if Dota is already open)."},
    "installer_ask_dir": {"ru": "[J.A.R.V.I.S.] Укажите путь к папке scripts Umbrella (Enter = пропустить): ", "en": "[J.A.R.V.I.S.] Enter the Umbrella scripts folder path (Enter = skip): "},
    "installer_pick_dir": {"ru": "[J.A.R.V.I.S.] Найдено несколько папок Umbrella, введите номер: ", "en": "[J.A.R.V.I.S.] Several Umbrella folders found, enter a number: "},
    "installer_model_dl": {"ru": "[J.A.R.V.I.S.] Скачиваю {what}...", "en": "[J.A.R.V.I.S.] Downloading {what}..."},
    "installer_model_fail": {"ru": "[J.A.R.V.I.S.] Не удалось скачать {what}: {err}", "en": "[J.A.R.V.I.S.] Could not download {what}: {err}"},
    "installer_vosk": {"ru": "модель слова-активации", "en": "wake word model"},
    "installer_voice": {"ru": "голос", "en": "voice"},
    "updater_source": {"ru": "[J.A.R.V.I.S.] Доступна версия {ver}. Режим исходников: обновите репозиторий вручную (git pull).", "en": "[J.A.R.V.I.S.] Version {ver} is available. Source mode: update the repository manually (git pull)."},
    "updater_staged": {"ru": "[J.A.R.V.I.S.] Версия {ver} загружена и проверена. Она установится при выходе из Jarvis.", "en": "[J.A.R.V.I.S.] Version {ver} downloaded and verified. It will be installed when Jarvis exits."},
    "updater_in_game": {"ru": "[J.A.R.V.I.S.] Обновление {ver} отложено: идёт матч.", "en": "[J.A.R.V.I.S.] Update {ver} postponed: a match is in progress."},
    "updater_failed": {"ru": "[J.A.R.V.I.S.] Не удалось обновиться: {err}", "en": "[J.A.R.V.I.S.] Update failed: {err}"},
    "updater_deferred": {"ru": "Файл занят. После выхода помощник повторит установку версии {ver}.", "en": "File in use. The helper will retry installing version {ver} after exit."},
    "updater_swapped": {"ru": "[J.A.R.V.I.S.] Обновление {ver} установлено, запустите Jarvis снова.", "en": "[J.A.R.V.I.S.] Update {ver} installed, start Jarvis again."},
    "audio_io_mic_search": {"ru": "Поиск микрофона...", "en": "Searching for microphone..."},
    "audio_io_mic_default": {"ru": "Микрофон по умолчанию", "en": "Default microphone"},
    "audio_io_mic_error": {"ru": "Ошибка микрофона", "en": "Microphone error"},
    "audio_io_listening": {"ru": "Слушаю вас, сэр...", "en": "Listening, sir..."},
    "tts_test": {"ru": "Системы в норме, сэр. Голос {label} готов к бою.", "en": "All systems nominal, sir. Voice {label} is ready for battle."},
    "tts_test_title": {"ru": "Тест голоса", "en": "Voice test"},
    "tts_loading": {"ru": "Загрузка голоса", "en": "Loading voice"},
    "tts_downloading": {"ru": "Скачиваю {label}...", "en": "Downloading {label}..."},
    "tts_warmup": {"ru": "Готов.", "en": "Ready."},
    "see_logs": {"ru": "см. журнал", "en": "see logs"},
    "audio_search": {"ru": "Поиск WASAPI Loopback...", "en": "Looking for WASAPI Loopback..."},
    "audio_missing": {"ru": "Аудиовыход не найден", "en": "Audio output not found"},
    "audio_wait": {"ru": "Ожидание аудиовыхода", "en": "Waiting for audio output"},
    "report_saved": {"ru": "Отчёт сохранён в файл {name}, сэр.", "en": "Report saved to {name}, sir."},
    "report_title": {"ru": "Отчёт об ошибке", "en": "Bug report"},
    "checksum_error": {"ru": "Не совпала контрольная сумма файла.", "en": "File checksum mismatch."},
    "bind_error": {"ru": "Не удалось открыть порт {port}. Проверьте, не запущена ли другая копия Jarvis.", "en": "Could not open port {port}. Check whether another copy of Jarvis is running."},
    "startup": {"ru": "Голосовой ассистент для Dota 2", "en": "Voice assistant for Dota 2"},
    "console_info": {"ru": "Язык: {language}\\nГолос выбирается в Umbrella.\\nЖурналы и отчёты: {logs}\\nДля выхода закройте окно или нажмите Ctrl+C.", "en": "Language: {language}\\nSelect the voice in Umbrella.\\nLogs and reports: {logs}\\nClose the window or press Ctrl+C to exit."},
    "own_keys": {"ru": "ИИ: собственные ключи", "en": "AI: personal keys"},
    "shared_keys": {"ru": "ИИ: общий прокси", "en": "AI: shared proxy"},
    "shutdown": {"ru": "Отключение систем...", "en": "Shutting down..."},
    "lua_wait": {"ru": "Жду подключения Lua в Dota 2. Микрофон и захват звука выключены.", "en": "Waiting for Lua in Dota 2. Microphone and audio capture are off."},
    "lua_connected": {"ru": "Получаю данные от скрипта Umbrella в Dota 2.", "en": "I am receiving data from the Umbrella script in Dota 2."},
    "press_enter": {"ru": "Нажмите Enter, чтобы закрыть окно...", "en": "Press Enter to close..."},
    "mm_start": {"ru": "Запускаю поиск, сэр.", "en": "Starting the search, sir."},
    "mm_start_params": {"ru": "Запускаю поиск: {desc}, сэр.", "en": "Starting the search: {desc}, sir."},
    "mm_cancel": {"ru": "Отменяю поиск, сэр.", "en": "Cancelling the search, sir."},
    "mm_accept": {"ru": "Принимаю игру, сэр.", "en": "Accepting the match, sir."},
    "mm_block_in_game": {"ru": "Сэр, вы уже в матче, поиск сейчас недоступен.", "en": "Sir, you are already in a match, search is unavailable."},
    "mm_block_searching": {"ru": "Сэр, поиск игры уже идёт.", "en": "Sir, the search is already running."},
    "mm_block_can_accept": {"ru": "Сэр, игра уже найдена, её нужно принять.", "en": "Sir, a match is already found, it needs to be accepted."},
    "mm_block_reconnect": {"ru": "Сэр, у вас есть незавершённая игра, поиск недоступен.", "en": "Sir, you have an unfinished game, search is unavailable."},
    "mm_block_not_searching": {"ru": "Сэр, поиск игры сейчас не идёт.", "en": "Sir, no search is running right now."},
    "mm_block_nothing_to_accept": {"ru": "Сэр, принимать нечего: игра ещё не найдена.", "en": "Sir, nothing to accept: no match found yet."},
    "mm_voice_disabled": {"ru": "Сэр, управление поиском выключено в меню Umbrella.", "en": "Sir, match control is turned off in the Umbrella menu."},
    "mm_no_previous": {"ru": "Сэр, прошлых параметров поиска у меня нет.", "en": "Sir, I have no previous search parameters."},
    "mm_unknown_value": {"ru": "Сэр, не знаю {kind} «{value}», угадывать не буду.", "en": "Sir, I do not know the {kind} \"{value}\", I will not guess."},
    "mm_unsupported": {"ru": "Сэр, {what} пока не поддерживается. Доступно: {available}.", "en": "Sir, {what} is not supported yet. Available: {available}."},
    "mm_need_mode": {"ru": "Сэр, какой режим искать? Доступно: {available}.", "en": "Sir, which mode should I queue? Available: {available}."},
    "mm_need_region": {"ru": "Сэр, на каком сервере искать? Доступно: {available}.", "en": "Sir, which server should I use? Available: {available}."},
    "mm_ranked_confirm": {"ru": "Запустить рейтинговый поиск, сэр? Скажите: да или нет.", "en": "Start a ranked search, sir? Say yes or no."},
    "mm_confirm_no": {"ru": "Хорошо, сэр, поиск не запускаю.", "en": "Understood, sir, I will not start the search."},
    "mm_confirm_expired": {"ru": "Ответа не было, сэр, рейтинговый поиск не запущен.", "en": "No answer, sir, the ranked search was not started."},
    "mm_gc_rejected": {"ru": "Дота отклонила запрос на поиск. Проверьте условия в меню игры.", "en": "Dota rejected the search request. Check the requirements in the game menu."},
    "mm_gc_unconfirmed": {"ru": "Не получил подтверждения поиска. Проверьте его статус в Доте.", "en": "I could not confirm the search. Check its status in Dota."},
    "mm_res_find_failed": {"ru": "Сэр, поиск запустить не удалось: кнопка не сработала.", "en": "Sir, the search did not start: the button did not respond."},
    "mm_res_find_no_panel": {"ru": "Сэр, не вижу кнопку поиска в интерфейсе Доты. Откройте главное меню.", "en": "Sir, I cannot see the search button in the Dota UI. Open the main menu."},
    "mm_res_find_params_not_applied": {"ru": "Поиск идёт, сэр, но режим и регион применить не удалось: взяты те, что выбраны в Доте.", "en": "The search is running, sir, but I could not apply mode and region: the ones selected in Dota are used."},
    "mm_res_cancel_failed": {"ru": "Сэр, отменить поиск не удалось, отмените его кнопкой в Доте.", "en": "Sir, I could not cancel the search, please cancel it with the button in Dota."},
    "mm_res_accept_failed": {"ru": "Сэр, принять игру не удалось, нажмите кнопку вручную.", "en": "Sir, I could not accept the match, please press the button manually."},
    "mm_res_blocked": {"ru": "Сэр, действие сейчас невозможно.", "en": "Sir, that action is not possible right now."},
    "dispatch_say_chat": {"ru": "Отправляю сообщение в чат.", "en": "Sending the chat message."},
    "dispatch_quickbuy": {"ru": "Добавляю предмет в быструю покупку.", "en": "Adding the item to Quick Buy."},
    "dispatch_stack_camp": {"ru": "Запускаю стак лагеря.", "en": "Starting the camp stack."},
    "dispatch_bug_report": {"ru": "Запрашиваю отчёт об ошибке.", "en": "Requesting a bug report."},
    "no_action": {"ru": "Сэр, я не отправил эту команду, так что действие не выполнено.", "en": "Sir, I did not send that command, so nothing was done."},
    "offline_info": {"ru": "Данные из локальной базы могут быть устаревшими. {info}", "en": "Local data may be outdated. {info}"},
    "offline_build": {"ru": "Для {name} типичная сборка: {items}.", "en": "A typical build for {name} is {items}."},
    "offline_skills": {"ru": "Способности {name}: {skills}.", "en": "Abilities for {name}: {skills}."},
    "offline_cost": {"ru": "{name} стоит {cost} золота.", "en": "{name} costs {cost} gold."},
    "offline_recipe": {"ru": "Компоненты: {items}.", "en": "Components: {items}."},
    "key_input": {"ru": "Вставьте ключ Groq или Gemini. 2 открывает Gemini, Enter пропускает ввод. ", "en": "Paste your Groq or Gemini key. 2 opens Gemini, Enter skips setup. "},
    "gemini_input": {"ru": "Ключ Gemini или Enter для отмены. ", "en": "Gemini key or Enter to skip. "},
    "key_saved": {"ru": "Ключ сохранён в .env. Он будет использован при следующем запросе.", "en": "Key saved to .env for the next request."},
    "key_failed": {"ru": "Не удалось сохранить ключ. Проверьте формат и доступ к .env.", "en": "Could not save the key. Check its format and access to .env."},
    "proxy_key": {"ru": "Общий сервер недоступен. Можно ввести свой ключ Groq или Gemini в консоли.", "en": "The shared server is unavailable. You can enter a Groq or Gemini key in the console."},
    "llm_quota": {"ru": "Сэр, дневной лимит общего ключа исчерпан. Вставьте свой бесплатный ключ Groq или Gemini в консоли, и я продолжу.", "en": "Sir, the daily limit of the shared key is used up. Put your own free Groq or Gemini key in the console and I will carry on."},
    "llm_rate": {"ru": "Сэр, лимиты моделей на минуту исчерпаны. Повторите запрос через несколько секунд.", "en": "Sir, the model limits are exhausted for a minute. Please repeat in a few seconds."},
    "llm_down": {"ru": "Прошу прощения, сэр, облачные серверы сейчас недоступны.", "en": "My apologies, sir, the cloud servers are unavailable right now."},
    "llm_too_old": {"ru": "Сэр, эта версия Джарвиса устарела, обновитесь.", "en": "Sir, this version of Jarvis is outdated, please update."},
    "llm_kill": {"ru": "Сэр, облачный сервис временно отключён автором.", "en": "Sir, the cloud service is temporarily switched off by the author."},
    "stt_down": {"ru": "Сэр, не удалось распознать речь: сервер недоступен.", "en": "Sir, speech recognition failed: the server is unavailable."},
    "hud_recognizing": {"ru": "Распознаю речь...", "en": "Recognizing speech..."},
    "hud_not_heard": {"ru": "Не расслышал, сэр.", "en": "I did not catch that, sir."},
    "say_yes_sir": {"ru": "Да, сэр?", "en": "Yes, sir?"},
    "say_listening": {"ru": "Слушаю вас, сэр.", "en": "I am listening, sir."},
    "hud_cancelled": {"ru": "Отменено, сэр.", "en": "Cancelled, sir."},
    "hud_you": {"ru": "Вы: «{text}»", "en": "You: \"{text}\""},
    "wake_unavailable": {"ru": "Слово активации пока недоступно, работает только Push-to-Talk, сэр.", "en": "The wake word is not available yet, only Push-to-Talk works, sir."},
    "wake_ready": {"ru": "Слово активации готово, сэр.", "en": "The wake word is ready, sir."},
    "title_find": {"ru": "Команда: Поиск игры", "en": "Command: Find match"},
    "title_cancel_match": {"ru": "Команда: Отмена поиска", "en": "Command: Cancel search"},
    "title_accept": {"ru": "Команда: Принятие игры", "en": "Command: Accept match"},
    "title_stack": {"ru": "Команда: Стак", "en": "Command: Stack"},
    "roles_available": {"ru": "поиск без выбора роли", "en": "search without role selection"},
    "kind_mode": {"ru": "режим", "en": "mode"},
    "kind_region": {"ru": "регион", "en": "region"},
    "mm_roles_ranked_only": {"ru": "Выбор ролей доступен только в рейтинговом режиме.", "en": "Role selection is only available in Ranked."},
    "what_role": {"ru": "выбор роли", "en": "role selection"},
    "what_mode": {"ru": "режим «{value}»", "en": "mode \"{value}\""},
    "what_region": {"ru": "регион «{value}»", "en": "region \"{value}\""},
    "draft_nodata": {"ru": "Сэр, свежих данных по драфту нет, не буду выдумывать.", "en": "Sir, there is no fresh draft data, I will not make things up."},
}


def tr(key: str, lang: str | None = None, **kwargs: object) -> str:
    entry = _TEXTS.get(key)
    if entry is None:
        return key
    text = entry.get(normalize_lang(lang or DEFAULT_LANG)) or entry[DEFAULT_LANG]
    return text.format(**kwargs) if kwargs else text


def join_list(items: list[str], lang: str | None = None) -> str:
    if not items:
        return ""
    word = " или " if normalize_lang(lang or DEFAULT_LANG) == "ru" else " or "
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + word + items[-1]


def keys() -> list[str]:
    return sorted(_TEXTS)
