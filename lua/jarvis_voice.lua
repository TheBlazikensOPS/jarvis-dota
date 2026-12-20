--[[
     ~ qLocalization
     ~ automatic localization wrapper for Lua menu interfaces

     ~ author: qfun (qfun_g9s)
]]

local qLocalization = (function()
	local lib = {}

	local a = function(...)
		return ...
	end

	local state = {
		lang = Menu.Find("SettingsHidden", "", "", "", "Main", "Language"),
		instances = {},
	}

	local setters = {
		ToolTip = "tooltip",
	}

	local helpers
	do
		helpers = {
			resolve = a(function(root, path)
				for key in path:gmatch("[^.]+") do
					if type(root) ~= "table" then
						return
					end

					root = root[key]
				end

				return root
			end),

			is_object = a(function(value)
				return type(value) == "table" or type(value) == "userdata"
			end),

			has_method = a(function(object, name)
				return helpers.is_object(object) and type(object[name]) == "function"
			end),

			is_menu_object = a(function(value)
				return helpers.has_method(value, "Name") and helpers.has_method(value, "Type")
			end),

			is_list = a(function(value)
				if type(value) ~= "table" or #value == 0 then
					return false
				end

				for i = 1, #value do
					if type(value[i]) ~= "string" then
						return false
					end
				end

				return true
			end),

			is_indexed_list = a(function(object)
				return helpers.has_method(object, "List") and not helpers.has_method(object, "ListEnabled")
			end),
		}
	end

	function lib.new(translations)
		local languages = {}

		for i, name in ipairs(state.lang and state.lang:List() or {}) do
			local code = name:match("%a+")

			if code and translations[code] then
				languages[i - 1] = code
			end
		end

		local localization = {
			translations = translations,
			languages = languages,
			objects = {},
		}

		local methods
		do
			methods = {
				get_language = a(function(language_index)
					if language_index == nil and state.lang then
						language_index = state.lang:Get()
					end

					return localization.languages[language_index] or "en"
				end),

				localize = a(function(path, language_index)
					if type(path) ~= "string" then
						return path
					end

					local language = methods.get_language(language_index)

					return helpers.resolve(localization.translations[language], path)
						or helpers.resolve(localization.translations.en, path)
						or path
				end),

				has = a(function(path)
					if type(path) ~= "string" then
						return false
					end

					return helpers.resolve(localization.translations.en, path) ~= nil
						or helpers.resolve(localization.translations[methods.get_language()], path) ~= nil
				end),

				localize_items = a(function(items, language_index)
					local result, localized = {}, false

					for i = 1, #items do
						local value = items[i]

						if methods.has(value) then
							result[i] = methods.localize(value, language_index)
							localized = true
						else
							result[i] = value
						end
					end

					return result, localized
				end),

				apply = a(function(object, kind, path, language_index)
					if kind == "label" then
						object:ForceLocalization(methods.localize(path, language_index))
					elseif kind == "tooltip" then
						object:ToolTip(methods.localize(path, language_index))
					elseif kind == "items" then
						local value = object:Get()

						object:Update((methods.localize_items(path, language_index)))
						object:Set(value)
					end
				end),

				track = a(function(object, kind, path, apply_now)
					local record = localization.objects[object]

					if record == nil then
						record = {}
						localization.objects[object] = record
					end

					record[kind] = path

					if apply_now then
						methods.apply(object, kind, path)
					end
				end),

				register = a(function(object, path)
					if not methods.has(path) or not helpers.has_method(object, "ForceLocalization") then
						return
					end

					methods.track(object, "label", path, true)
				end),

				update = a(function(language_index)
					for object, record in pairs(localization.objects) do
						for kind, path in pairs(record) do
							methods.apply(object, kind, path, language_index)
						end
					end
				end),

				wrap = a(function(target, bind_self)
					if not helpers.is_object(target) then
						return target
					end

					local proxy

					proxy = setmetatable({}, {
						__index = function(_, key)
							local member = target[key]

							if type(member) ~= "function" then
								return member
							end

							return function(...)
								local args = table.pack(...)

								if bind_self and args[1] == proxy then
									table.remove(args, 1)
									args.n = args.n - 1
								end

								if key == "Switch" and args.n < 2 then
									args[2] = false
									args.n = 2
								end

								local name_path, item_paths

								if setters[key] then
									if methods.has(args[1]) then
										methods.track(target, setters[key], args[1], false)

										args[1] = methods.localize(args[1])
									end
								else
									local name_index = bind_self and 1 or args.n

									if methods.has(args[name_index]) then
										name_path = args[name_index]
									end

									local items_index

									if key == "Combo" then
										items_index = 2
									elseif key == "Update" and helpers.is_indexed_list(target) then
										items_index = 1
									end

									if items_index ~= nil and helpers.is_list(args[items_index]) then
										local items, localized = methods.localize_items(args[items_index])

										if localized then
											item_paths = args[items_index]
											args[items_index] = items
										end
									end
								end

								local results

								if bind_self then
									results = table.pack(member(target, table.unpack(args, 1, args.n)))
								else
									results = table.pack(member(table.unpack(args, 1, args.n)))
								end

								for i = 1, results.n do
									local result = results[i]

									if helpers.is_menu_object(result) then
										if name_path then
											methods.register(result, name_path)
										end

										if item_paths then
											methods.track(result, "items", item_paths, false)
											item_paths = nil
										end

										results[i] = methods.wrap(result, true)
									end
								end

								if item_paths then
									methods.track(target, "items", item_paths, false)
								end

								return table.unpack(results, 1, results.n)
							end
						end,

						__newindex = function(_, key, value)
							target[key] = value
						end,
					})

					return proxy
				end),
			}
		end

		state.instances[methods] = true

		return {
			GetLanguage = methods.get_language,

			Get = methods.localize,
			Localize = methods.localize,

			Update = methods.update,
			Register = methods.register,

			Wrap = methods.wrap,

			WrapLibrary = function(library)
				return methods.wrap(library, false)
			end,
		}
	end

	if state.lang then
		state.lang:SetCallback(function(this)
			local language_index = this:Get()

			for methods in pairs(state.instances) do
				methods.update(language_index)
			end
		end, true)
	else
		Log.Write("[qLocalization] Language widget not found, using English fallback")
	end

	return lib
end)()

local localization = qLocalization.new({
	en = {
		jv_group_main = "Main",
		jv_group_feat = "Behavior",
		jv_enable = "Enable",
		jv_enable_tip = "Turns on the Jarvis voice assistant",
		jv_gear_extra = "Connection and debug",
		jv_port = "Server port",
		jv_port_tip = "Local Python server port (default 8765)",
		jv_sound_fx = "Sound clicks",
		jv_sound_fx_tip = "Plays a soft Dota click when pressing Push-to-Talk",
		jv_debug = "Debug log",
		jv_debug_tip = "Writes status changes and errors to debug log",
		jv_ptt_key = "Push-to-Talk",
		jv_ptt_key_tip = "Hold to talk to Jarvis directly",
		jv_bind_name = "Jarvis Push-to-Talk",
		jv_wake_word = "Wake word Jarvis",
		jv_wake_word_tip = "Listen for the phrase Jarvis without holding a key",
		jv_gear_wake = "Wake recognition",
		jv_wake_pause = "End-of-speech pause",
		jv_wake_pause_tip = "How long Jarvis waits for silence before finishing a phrase",
		jv_voice = "Voice",
		jv_voice_tip = "Turbo voices reply in 0.1s offline, Neural voices via cloud",
		jv_voices_dmitri_turbo = "Dmitry Turbo (0.1s)",
		jv_voices_dmitry_edge = "Dmitry Jarvis (Neural)",
		jv_voices_ultron_edge = "Dmitry Deep (Ultron)",
		jv_voices_ruslan_turbo = "Ruslan Turbo (0.1s)",
		jv_voices_denis_turbo = "Denis Turbo (0.1s)",
		jv_voices_andrew_edge = "Andrew Baritone (Neural)",
		jv_voices_svetlana_edge = "Svetlana Friday (Neural)",
		jv_voices_irina_turbo = "Irina Turbo (0.1s)",
		jv_gear_voice = "Voice tuning",
		jv_voice_speed = "Speech speed",
		jv_voice_pitch = "Voice pitch (Neural)",
		jv_voice_test = "Test voice",
		jv_hud = "Arc Reactor HUD",
		jv_hud_tip = "Shows the animated Jarvis core and dialogue card",
		jv_gear_hud = "Appearance",
		jv_hud_scale = "Scale",
		jv_hud_blur = "Background blur",
		jv_hud_match_only = "Only in match",
		jv_hud_reset = "Reset position",
		jv_voice_spy = "Teammate voice buffer",
		jv_voice_spy_tip = "Keeps the last 16s of game audio for voice comebacks",
		jv_allow_chat = "Allow chat commands",
		jv_allow_chat_tip = "Lets Jarvis write messages to team or all chat",
		jv_allow_stack = "Allow camp stacking",
		jv_allow_stack_tip = "Lets Jarvis stack the nearest neutral camp by voice",
		jv_gear_stack = "Stack settings",
		jv_stack_sec = "Pull second",
		jv_stack_sec_tip = "In-game second to attack the camp",
		jv_cancel_btn = "Cancel active stack",
		jv_allow_match = "Match search control",
		jv_allow_match_tip = "Lets Jarvis start, cancel and accept match search by voice",
		jv_gear_match = "Match settings",
		jv_auto_accept = "Auto-accept match",
		jv_auto_accept_tip = "Accepts the found match automatically",
		jv_confirm_ranked = "Confirm before Ranked",
		jv_confirm_ranked_tip = "Jarvis asks yes or no before starting a Ranked search by voice",
		jv_client_version = "Client version (advanced)",
		jv_client_version_tip = "Dota client version for GC search with mode and region. Leave empty for auto detection",
		jv_lang = "Jarvis language",
		jv_lang_tip = "Language of speech recognition, replies and wake word",
		jv_lang_ru = "Russian",
		jv_lang_en = "English",
		jv_voice_en = "Voice (English)",
		jv_voice_en_tip = "Used when Jarvis language is English",
		jv_voices_ryan_turbo = "Ryan Turbo (0.1s)",
		jv_voices_lessac_turbo = "Lessac Turbo (0.1s)",
		jv_voices_alan_turbo = "Alan British Turbo (0.1s)",
		jv_voices_guy_edge = "Guy (Neural)",
		jv_voices_ryan_edge = "Ryan British (Neural)",
		jv_voices_aria_edge = "Aria (Neural)",
		jv_update_needed = "Update needed: Lua and server versions differ",
		jv_st_offline = "Server offline",
		jv_st_offline_sub = "Run JarvisVoice.exe (Start Jarvis.cmd)",
		jv_st_idle = "J.A.R.V.I.S.",
		jv_st_listening = "Listening...",
		jv_st_analyzing = "Voice analysis",
		jv_st_thinking = "Thinking...",
		jv_st_speaking = "J.A.R.V.I.S.",
		jv_st_stacking = "Stacking camp",
		jv_stack_world = "Stack :%d",
		jv_stack_sub = "Moving to camp - pull at %02d:%02d",
		jv_stack_done = "Camp stacked",
		jv_stack_nocamp = "No neutral camp found",
		jv_group_upd = "Script Updates",
		jv_group_bug = "Diagnostics and Logs",
		jv_upd_auto = "Auto update",
		jv_upd_auto_tip = "Checks GitHub and jsDelivr mirrors once per hour and updates automatically",
		jv_upd_status_idle = "Checks GitHub every hour",
		jv_upd_btn_check = "Check for updates",
		jv_bug_key = "Save bug report",
		jv_bug_key_tip = "Saves a 90s diagnostic log and hero snapshot into logs folder",
		jv_bug_bind_name = "Jarvis Bug Report",
		jv_gear_bug = "Report options",
		jv_bug_reveal = "Open report in Explorer",
		jv_bug_reveal_tip = "Highlights the saved bug report file in Windows Explorer",
		jv_bug_note = "Comment (optional)",
		jv_bug_note_tip = "Short note attached to the next bug report",
		jv_bug_btn = "Save bug report now",
		jv_open_logs_btn = "Open logs folder",
		jv_diag_ready = "Flight recorder: 90s buffer ready",
		jv_diag_saved = "Report saved: %s",
		jv_upd_checking = "Checking mirrors...",
		jv_upd_latest = "Up to date (v%s)",
		jv_upd_avail = "Update available: v%s",
		jv_upd_loading = "Downloading v%s...",
		jv_upd_done = "Updated to v%s, reload scripts",
		jv_upd_err_net = "GitHub did not respond",
		jv_upd_err_file = "Downloaded file failed check",
		jv_upd_err_write = "Cannot write script file",
		jv_upd_err_path = "Script path not found",
		jv_upd_install = "Install update",
		jv_upd_reload = "Reload scripts",
	},
	ru = {
		jv_group_main = "Основное",
		jv_group_feat = "Поведение",
		jv_enable = "Включить",
		jv_enable_tip = "Включает голосового ассистента Джарвис",
		jv_gear_extra = "Связь и отладка",
		jv_port = "Порт сервера",
		jv_port_tip = "Порт локального Python-сервера (по умолчанию 8765)",
		jv_sound_fx = "Звуковой отклик",
		jv_sound_fx_tip = "Мягкий клик Доты при нажатии Push-to-Talk",
		jv_debug = "Отладка в лог",
		jv_debug_tip = "Пишет смену состояний и команды в debug log",
		jv_ptt_key = "Клавиша голоса",
		jv_ptt_key_tip = "Удерживайте, чтобы говорить с Джарвисом напрямую",
		jv_bind_name = "Голос Джарвис",
		jv_wake_word = "Отклик на Джарвис",
		jv_wake_word_tip = "Реагировать на слово Джарвис без нажатия кнопки",
		jv_gear_wake = "Настройка отклика",
		jv_wake_pause = "Пауза конца фразы",
		jv_wake_pause_tip = "Сколько секунд тишины ждать после речи, чтобы не обрывать на полуслове",
		jv_voice = "Голос Джарвиса",
		jv_voice_tip = "Турбо голоса отвечают за 0.1с офлайн, Neural через облако",
		jv_voices_dmitri_turbo = "Дмитрий Турбо (0.1с)",
		jv_voices_dmitry_edge = "Дмитрий Джарвис (Neural)",
		jv_voices_ultron_edge = "Дмитрий Глубокий (Альтрон)",
		jv_voices_ruslan_turbo = "Руслан Турбо (0.1с)",
		jv_voices_denis_turbo = "Денис Турбо (0.1с)",
		jv_voices_andrew_edge = "Эндрю Баритон (Neural)",
		jv_voices_svetlana_edge = "Светлана Пятница (Neural)",
		jv_voices_irina_turbo = "Ирина Турбо (0.1с)",
		jv_gear_voice = "Настройка голоса",
		jv_voice_speed = "Скорость речи",
		jv_voice_pitch = "Тон голоса (Neural)",
		jv_voice_test = "Прослушать голос",
		jv_hud = "Ядро J.A.R.V.I.S.",
		jv_hud_tip = "Рисует анимированное ядро и карточку диалога",
		jv_gear_hud = "Оформление",
		jv_hud_scale = "Размер",
		jv_hud_blur = "Размытие фона",
		jv_hud_match_only = "Только в матче",
		jv_hud_reset = "Сбросить позицию",
		jv_voice_spy = "Буфер войса тиммейтов",
		jv_voice_spy_tip = "Запоминает 16 секунд звука игры для ответов тиммейтам",
		jv_allow_chat = "Команды в чат",
		jv_allow_chat_tip = "Разрешить Джарвису писать в командный и общий чат",
		jv_allow_stack = "Стак кемпов",
		jv_allow_stack_tip = "Разрешить Джарвису стакать ближайший кемп по голосу",
		jv_gear_stack = "Настройка стака",
		jv_stack_sec = "Секунда удара",
		jv_stack_sec_tip = "На какой секунде минуты ударить нейтралов",
		jv_cancel_btn = "Отменить стак",
		jv_allow_match = "Управление поиском игры",
		jv_allow_match_tip = "Разрешить Джарвису запускать, отменять и принимать поиск игры по голосу",
		jv_gear_match = "Настройка поиска",
		jv_auto_accept = "Авто-принятие игры",
		jv_auto_accept_tip = "Автоматически принимать найденную игру",
		jv_confirm_ranked = "Спрашивать перед Ranked",
		jv_confirm_ranked_tip = "Джарвис переспросит да или нет перед запуском рейтингового поиска голосом",
		jv_client_version = "Версия клиента (для опытных)",
		jv_client_version_tip = "Версия клиента Доты для поиска через GC с режимом и регионом. Пусто: определяется само",
		jv_lang = "Язык Джарвиса",
		jv_lang_tip = "Язык распознавания речи, ответов и слова активации",
		jv_lang_ru = "Русский",
		jv_lang_en = "English",
		jv_voice_en = "Голос (английский)",
		jv_voice_en_tip = "Используется, когда язык Джарвиса английский",
		jv_voices_ryan_turbo = "Райан Турбо (0.1с)",
		jv_voices_lessac_turbo = "Лессак Турбо (0.1с)",
		jv_voices_alan_turbo = "Алан Британец Турбо (0.1с)",
		jv_voices_guy_edge = "Гай (Neural)",
		jv_voices_ryan_edge = "Райан Британец (Neural)",
		jv_voices_aria_edge = "Ария (Neural)",
		jv_update_needed = "Нужно обновление: версии Lua и сервера не совпадают",
		jv_st_offline = "Сервер не запущен",
		jv_st_offline_sub = "Запустите JarvisVoice.exe",
		jv_st_idle = "J.A.R.V.I.S.",
		jv_st_listening = "Слушаю...",
		jv_st_analyzing = "Анализ войса",
		jv_st_thinking = "Думаю...",
		jv_st_speaking = "J.A.R.V.I.S.",
		jv_st_stacking = "Стак кемпа",
		jv_stack_world = "Стак :%d",
		jv_stack_sub = "Веду к кемпу - удар в %02d:%02d",
		jv_stack_done = "Кемп застакан",
		jv_stack_nocamp = "Нейтральный кемп не найден",
		jv_group_upd = "Обновления скрипта",
		jv_group_bug = "Диагностика и логи",
		jv_upd_auto = "Автообновление",
		jv_upd_auto_tip = "Проверяет GitHub и зеркала jsDelivr раз в час и обновляет скрипт",
		jv_upd_status_idle = "Проверка GitHub раз в час",
		jv_upd_btn_check = "Проверить обновления",
		jv_bug_key = "Сохранить баг-репорт",
		jv_bug_key_tip = "Сохраняет снимок героя, модификаторов и 90с логов в папку logs",
		jv_bug_bind_name = "Джарвис Баг-репорт",
		jv_gear_bug = "Настройки отчёта",
		jv_bug_reveal = "Открывать файл в Проводнике",
		jv_bug_reveal_tip = "Сразу подсвечивает сохранённый отчёт в папке logs",
		jv_bug_note = "Комментарий (опц.)",
		jv_bug_note_tip = "Короткое описание ошибки перед сохранением отчёта",
		jv_bug_btn = "Сохранить баг-репорт",
		jv_open_logs_btn = "Открыть папку логов",
		jv_diag_ready = "Чёрный ящик: буфер 90с активен",
		jv_diag_saved = "Отчёт: %s",
		jv_upd_checking = "Проверяю зеркала...",
		jv_upd_latest = "Актуальная версия (v%s)",
		jv_upd_avail = "Доступна версия v%s",
		jv_upd_loading = "Скачиваю v%s...",
		jv_upd_done = "Обновлено до v%s, перезагрузите скрипты",
		jv_upd_err_net = "GitHub не ответил",
		jv_upd_err_file = "Скачанный файл повреждён",
		jv_upd_err_write = "Не удалось записать файл",
		jv_upd_err_path = "Файл скрипта не найден",
		jv_upd_install = "Установить обновление",
		jv_upd_reload = "Перезагрузить скрипты",
	},
})

local JV_VERSION = "1.0.0"

local UI = localization.WrapLibrary(Menu)
local L = localization.Get

local ok_json, JSON = pcall(require, "assets.JSON")
if not ok_json then JSON = nil end
local ok_pb, protobuf = pcall(require, "protobuf")
if not ok_pb then protobuf = nil end

local function j_encode(tbl)
	if not (JSON and JSON.encode) then return nil end
	local ok, res = pcall(JSON.encode, JSON, tbl)
	if ok and type(res) == "string" then return res end
	local ok2, res2 = pcall(JSON.encode, tbl)
	return ok2 and type(res2) == "string" and res2 or nil
end

local function j_decode(str)
	if not (JSON and JSON.decode and type(str) == "string" and str ~= "") then return nil end
	local ok, res = pcall(JSON.decode, JSON, str)
	if ok and type(res) == "table" then return res end
	local ok2, res2 = pcall(JSON.decode, str)
	return ok2 and type(res2) == "table" and res2 or nil
end

local K = {
	SYNC_INTERVAL = 0.24,
	TELEMETRY_INTERVAL = 1.0,
	REQUEST_TIMEOUT = 3.0,
	STACK_TICK = 0.20,
	STACK_TIMEOUT = 75.0,
	MM_TICK_ACTIVE = 0.05,
	MM_TICK_IDLE = 0.25,
	MM_POLL_CACHE = 0.25,
	MM_FIND_TIMEOUT = 9.0,
	MM_MAX_CLICKS = 4,
	MM_CLICK_GAP = 0.4,
	MM_TAB_WAIT = 1.2,
	MM_RETRY_GAP = 1.2,
	MM_FIND_GRACE = 4.0,
	MM_CANCEL_TIMEOUT = 4.0,
	MM_CANCEL_UI_WAIT = 1.2,
	MM_ACCEPT_WINDOW = 2.0,
	MM_ACCEPT_TIMEOUT = 4.0,
	MM_ACCEPT_GAP = 1.5,
	MM_HELLO_WAIT = 3.0,
	MM_GC_WAIT = 4.0,
	GC_SEARCH_MAX = 1800.0,
	UNVERIFIED_PB_DECODERS = { "decodeToJSON", "decode" },
	JS_CLICK = "(function(){var b=$('#%s');if(b&&b.IsValid&&b.IsValid()&&b.visible!==false&&b.enabled!==false){$.DispatchEvent('Activated',b,'mouse');return;}var c=$.GetContextPanel();if(c&&c.FindChildTraverse){var p=c.FindChildTraverse('%s');if(p&&p.IsValid&&p.IsValid()&&p.visible!==false&&p.enabled!==false){$.DispatchEvent('Activated',p,'mouse');}}})();",
	IDLE_COLLAPSE_SEC = 9.0,
	CARD_TIME = 0.16,
	LOG_WINDOW_SEC = 90.0,
	LOG_MAX_ENTRIES = 250,
	CONFIG_SECTION = "jarvis_voice",
	UPD_SECTION = "jarvis_updater",
	HUD_DEFAULT_X = 24,
	HUD_DEFAULT_Y = 68,
	VOICE_IDS = {
		"piper_dmitri",
		"edge_dmitry",
		"edge_ultron",
		"piper_ruslan",
		"piper_denis",
		"edge_andrew",
		"edge_svetlana",
		"piper_irina",
	},
	VOICE_IDS_EN = {
		"piper_ryan",
		"piper_lessac",
		"piper_alan",
		"edge_guy",
		"edge_ryan",
		"edge_aria",
	},
	LANGS = { "ru", "en" },
}

local ui = {}

local state = {
	connected = false,
	status = "offline",
	title = "",
	subtitle = "",
	audio_level = 0.0,
	smooth_level = 0.0,
	last_ptt = false,
	test_voice_seq = 0,
	open_logs_seq = 0,
	bug_seq = 0,
	last_bug_at = -10.0,
	last_bug_file = "",
	shown_bug_file = "",
	pending_bug_report = nil,
	flight_logs = {},
	pending_logs = {},
	think_mem = {},
	force_sync = false,
	sync_inflight = false,
	sync_sent_at = 0.0,
	next_sync_at = 0.0,
	last_ok_at = 0.0,
	last_active_at = 0.0,
	last_ack_id = 0,
	next_telemetry_at = 0.0,
	telemetry = {},
	recent_chat = {},
	draw_error = nil,
	hud_x = nil,
	hud_y = nil,
	dragging = false,
	drag_dx = 0,
	drag_dy = 0,
	card_w = 0.0,
	card_from = 0.0,
	card_to = 0.0,
	card_t = 1.0,
	card_box_x1 = 0,
	card_box_y1 = 0,
	card_box_x2 = 0,
	card_box_y2 = 0,
	color_r = 130.0,
	color_g = 140.0,
	color_b = 155.0,
	angle_outer = 0.0,
	angle_inner = 0.0,
	stack = {
		active = false,
		phase = "idle",
		unit = nil,
		center = nil,
		wait_pos = nil,
		retreat_pos = nil,
		box_radius = 250.0,
		target_min = 0,
		target_sec = 53,
		started_at = 0.0,
		next_tick = 0.0,
		passed_55 = false,
		last_order_at = 0.0,
		last_cmd_at = 0.0,
	},
}

local function engine_value(fn, ...)
	local ok, value = pcall(fn, ...)
	if ok then return value end
	return nil
end

local function dbg_log(text)
	if ui.debug and ui.debug:Get() then
		Log.Write("[Jarvis Voice] " .. tostring(text))
	end
end

local function push_log(cat, text)
	local now_c = os.clock()
	local gt = engine_value(Engine.IsInGame) and GameRules.GetGameTime() or 0.0
	local line = string.format("[%.1fs][%s] %s", gt, tostring(cat), tostring(text))
	local buf = state.flight_logs
	buf[#buf + 1] = { t = now_c, s = line }
	while #buf > K.LOG_MAX_ENTRIES or (#buf > 0 and (now_c - buf[1].t) > K.LOG_WINDOW_SEC) do
		table.remove(buf, 1)
	end
	local pend = state.pending_logs
	pend[#pend + 1] = line
	if #pend > 60 then
		table.remove(pend, 1)
	end
	dbg_log("[" .. tostring(cat) .. "] " .. tostring(text))
end

local function think_log(cat, sig, text, min_dt)
	local now_c = os.clock()
	local prev = state.think_mem[cat]
	local dt = prev and (now_c - prev.t) or 999.0
	local same = prev and (prev.sig == sig)
	local lim = same and (min_dt or 3.0) or 0.25
	if dt < lim then return false end
	state.think_mem[cat] = { t = now_c, sig = sig }
	push_log(cat, text)
	return true
end

local function load_hud_pos()
	if state.hud_x == nil then
		state.hud_x = Config.ReadInt(K.CONFIG_SECTION, "hud_x", K.HUD_DEFAULT_X)
		state.hud_y = Config.ReadInt(K.CONFIG_SECTION, "hud_y", K.HUD_DEFAULT_Y)
	end
end

local function save_hud_pos()
	if state.hud_x ~= nil and state.hud_y ~= nil then
		Config.WriteInt(K.CONFIG_SECTION, "hud_x", math.floor(state.hud_x))
		Config.WriteInt(K.CONFIG_SECTION, "hud_y", math.floor(state.hud_y))
	end
end

do
	local tab = UI.Create("Scripts", "Scripts", "Jarvis Voice")
	tab:Icon("\u{f130}")

	local page = tab:Create("Settings")
	local g_main = page:Create("jv_group_main", Enum.GroupSide.Left)
	local g_feat = page:Create("jv_group_feat", Enum.GroupSide.Right)

	ui.enable = g_main:Switch("jv_enable", true, "\u{f011}")
	ui.enable:ToolTip("jv_enable_tip")
	local g_extra = ui.enable:Gear("jv_gear_extra")
	ui.port = g_extra:Slider("jv_port", 1024, 65535, 8765, "%d")
	ui.port:Icon("\u{f1de}")
	ui.port:ToolTip("jv_port_tip")
	ui.sound_fx = g_extra:Switch("jv_sound_fx", true, "\u{f028}")
	ui.sound_fx:ToolTip("jv_sound_fx_tip")
	ui.debug = g_extra:Switch("jv_debug", false, "\u{f188}")
	ui.debug:ToolTip("jv_debug_tip")

	ui.ptt_key = g_main:Bind("jv_ptt_key", Enum.ButtonCode.KEY_V, "\u{f11c}")
	ui.ptt_key:ToolTip("jv_ptt_key_tip")
	ui.ptt_key:Properties(L("jv_bind_name"))

	ui.wake_word = g_main:Switch("jv_wake_word", true, "\u{f001}")
	ui.wake_word:ToolTip("jv_wake_word_tip")
	local g_wake = ui.wake_word:Gear("jv_gear_wake")
	ui.wake_pause = g_wake:Slider("jv_wake_pause", 0.8, 2.6, 1.4, "%.1f s")
	ui.wake_pause:Icon("\u{f017}")
	ui.wake_pause:ToolTip("jv_wake_pause_tip")

	ui.voice = g_main:Combo("jv_voice", {
		"jv_voices_dmitri_turbo",
		"jv_voices_dmitry_edge",
		"jv_voices_ultron_edge",
		"jv_voices_ruslan_turbo",
		"jv_voices_denis_turbo",
		"jv_voices_andrew_edge",
		"jv_voices_svetlana_edge",
		"jv_voices_irina_turbo",
	}, 0)
	ui.voice:Icon("\u{f028}")
	ui.voice_en = g_main:Combo("jv_voice_en", {
		"jv_voices_ryan_turbo",
		"jv_voices_lessac_turbo",
		"jv_voices_alan_turbo",
		"jv_voices_guy_edge",
		"jv_voices_ryan_edge",
		"jv_voices_aria_edge",
	}, 0)
	ui.voice_en:Icon("\u{f028}")
	ui.voice_en:ToolTip("jv_voice_en_tip")
	ui.lang = g_main:Combo("jv_lang", { "jv_lang_ru", "jv_lang_en" }, 0)
	ui.lang:Icon("\u{f1ab}")
	ui.lang:ToolTip("jv_lang_tip")
	ui.voice:ToolTip("jv_voice_tip")
	local g_voice = ui.voice:Gear("jv_gear_voice")
	ui.voice_speed = g_voice:Slider("jv_voice_speed", -20, 40, 10, "%+d%%")
	ui.voice_speed:Icon("\u{f0e7}")
	ui.voice_pitch = g_voice:Slider("jv_voice_pitch", -15, 15, -4, "%+d Hz")
	ui.voice_pitch:Icon("\u{f1de}")
	ui.voice_test = g_voice:Button("jv_voice_test", function()
		state.test_voice_seq = state.test_voice_seq + 1
		state.force_sync = true
	end)
	ui.voice_test:Icon("\u{f144}")

	ui.hud = g_main:Switch("jv_hud", true, "\u{f06e}")
	ui.hud:ToolTip("jv_hud_tip")
	local g_hud = ui.hud:Gear("jv_gear_hud")
	ui.hud_scale = g_hud:Slider("jv_hud_scale", 80, 150, 100, "%d%%")
	ui.hud_scale:Icon("\u{f065}")
	ui.hud_blur = g_hud:Switch("jv_hud_blur", true, "\u{f042}")
	ui.hud_match_only = g_hud:Switch("jv_hud_match_only", false, "\u{f11b}")
	ui.hud_reset = g_hud:Button("jv_hud_reset", function()
		state.hud_x = K.HUD_DEFAULT_X
		state.hud_y = K.HUD_DEFAULT_Y
		save_hud_pos()
	end)
	ui.hud_reset:Icon("\u{f0e2}")

	ui.voice_spy = g_feat:Switch("jv_voice_spy", true, "\u{f0f3}")
	ui.voice_spy:ToolTip("jv_voice_spy_tip")

	ui.allow_chat = g_feat:Switch("jv_allow_chat", true, "\u{f036}")
	ui.allow_chat:ToolTip("jv_allow_chat_tip")

	ui.allow_stack = g_feat:Switch("jv_allow_stack", true, "\u{f4d7}")
	ui.allow_stack:ToolTip("jv_allow_stack_tip")
	local g_stack = ui.allow_stack:Gear("jv_gear_stack")
	ui.stack_sec = g_stack:Slider("jv_stack_sec", 51, 55, 53, ":%d")
	ui.stack_sec:Icon("\u{f017}")
	ui.stack_sec:ToolTip("jv_stack_sec_tip")

	ui.cancel_btn = g_feat:Button("jv_cancel_btn", function()
		state.stack.active = false
		state.stack.phase = "idle"
		push_log("STACK", "Canceled from menu button")
	end)
	ui.cancel_btn:Icon("\u{f11e}")

	ui.allow_match = g_feat:Switch("jv_allow_match", true, "\u{f002}")
	ui.allow_match:ToolTip("jv_allow_match_tip")
	local g_match = ui.allow_match:Gear("jv_gear_match")
	ui.auto_accept = g_match:Switch("jv_auto_accept", false, "\u{f00c}")
	ui.auto_accept:ToolTip("jv_auto_accept_tip")
	ui.confirm_ranked = g_match:Switch("jv_confirm_ranked", true, "\u{f071}")
	ui.confirm_ranked:ToolTip("jv_confirm_ranked_tip")
	ui.client_version = g_match:Input("jv_client_version", "", "\u{f129}")
	ui.client_version:ToolTip("jv_client_version_tip")

	local page_upd = tab:Create("Updates and Logs")
	local g_upd = page_upd:Create("jv_group_upd", Enum.GroupSide.Left)
	local g_bug = page_upd:Create("jv_group_bug", Enum.GroupSide.Right)

	ui.upd_auto = g_upd:Switch("jv_upd_auto", true, "\u{f021}")
	ui.upd_auto:ToolTip("jv_upd_auto_tip")
	ui.upd_status = g_upd:Label("jv_upd_status_idle", "\u{f05a}")
	ui.upd_btn = g_upd:Button("jv_upd_btn_check", function() end)
	ui.upd_btn:Icon("\u{f019}")

	ui.bug_key = g_bug:Bind("jv_bug_key", Enum.ButtonCode.KEY_F8, "\u{f188}")
	ui.bug_key:ToolTip("jv_bug_key_tip")
	ui.bug_key:Properties(L("jv_bug_bind_name"))
	local g_bug_gear = ui.bug_key:Gear("jv_gear_bug")
	ui.bug_reveal = g_bug_gear:Switch("jv_bug_reveal", true, "\u{f07c}")
	ui.bug_reveal:ToolTip("jv_bug_reveal_tip")

	ui.bug_note = g_bug:Input("jv_bug_note", "", "\u{f036}")
	ui.bug_note:ToolTip("jv_bug_note_tip")

	ui.bug_btn = g_bug:Button("jv_bug_btn", function() end)
	ui.bug_btn:Icon("\u{f188}")

	ui.open_logs_btn = g_bug:Button("jv_open_logs_btn", function()
		state.open_logs_seq = state.open_logs_seq + 1
		state.force_sync = true
		push_log("DIAG", "Requested Explorer open for logs folder")
	end)
	ui.open_logs_btn:Icon("\u{f07c}")

	ui.diag_status = g_bug:Label("jv_diag_ready", "\u{f05a}")
end

local function refresh_disabled()
	local on = ui.enable:Get()
	local hud_on = on and ui.hud:Get()
	local stack_on = on and ui.allow_stack:Get()
	local match_on = on and ui.allow_match:Get()
	ui.port:Disabled(not on)
	ui.sound_fx:Disabled(not on)
	ui.debug:Disabled(not on)
	ui.ptt_key:Disabled(not on)
	ui.wake_word:Disabled(not on)
	ui.wake_pause:Disabled(not (on and ui.wake_word:Get()))
	local lang_en = ui.lang:Get() == 1
	ui.voice:Disabled(not on or lang_en)
	ui.voice_en:Disabled(not on or not lang_en)
	ui.lang:Disabled(not on)
	ui.voice_speed:Disabled(not on)
	ui.voice_pitch:Disabled(not on)
	ui.voice_test:Disabled(not on)
	ui.hud:Disabled(not on)
	ui.hud_scale:Disabled(not hud_on)
	ui.hud_blur:Disabled(not hud_on)
	ui.hud_match_only:Disabled(not hud_on)
	ui.hud_reset:Disabled(not hud_on)
	ui.voice_spy:Disabled(not on)
	ui.allow_chat:Disabled(not on)
	ui.allow_stack:Disabled(not on)
	ui.stack_sec:Disabled(not stack_on)
	ui.cancel_btn:Disabled(not stack_on)
	ui.allow_match:Disabled(not on)
	ui.auto_accept:Disabled(not on)
	ui.confirm_ranked:Disabled(not match_on)
	ui.client_version:Disabled(not match_on)
	ui.bug_key:Disabled(not on)
	ui.bug_reveal:Disabled(not on)
	ui.bug_note:Disabled(not on)
	ui.bug_btn:Disabled(not on)
	ui.open_logs_btn:Disabled(not on)
end

ui.enable:SetCallback(refresh_disabled, true)
ui.wake_word:SetCallback(refresh_disabled)
ui.hud:SetCallback(refresh_disabled)
ui.allow_stack:SetCallback(refresh_disabled)
ui.allow_match:SetCallback(refresh_disabled)
ui.lang:SetCallback(refresh_disabled)

local fonts = {
	title = Render.LoadFont("Inter", Enum.FontCreate.FONTFLAG_ANTIALIAS, Enum.FontWeight.BOLD),
	body = Render.LoadFont("Inter", Enum.FontCreate.FONTFLAG_ANTIALIAS, Enum.FontWeight.MEDIUM),
}

local function get_dota_clock()
	if not engine_value(Engine.IsInGame) then return 0.0 end
	local t = GameRules.GetDOTATime(false, false)
	if type(t) ~= "number" or t < 0 then return 0.0 end
	return t
end

local function collect_items(npc)
	local out = {}
	for i = 0, 8 do
		local item = NPC.GetItemByIndex(npc, i)
		if item then
			local name = Ability.GetName(item)
			if name and name ~= "" then
				out[#out + 1] = name:gsub("^item_", "")
			end
		end
	end
	local neut = NPC.GetItemByIndex(npc, 16)
	if neut then
		local nname = Ability.GetName(neut)
		if nname and nname ~= "" then
			out[#out + 1] = nname:gsub("^item_", "")
		end
	end
	return out
end

local function build_telemetry()
	if not engine_value(Engine.IsInGame) then
		return {}
	end
	local me = Heroes.GetLocal()
	local my_player = Players.GetLocal()
	if not me or not my_player then
		return {}
	end

	local my_team = Entity.GetTeamNum(me)
	local my_data = Player.GetTeamData(my_player)
	local my_tp = Player.GetTeamPlayer(my_player)
	local my_unit = NPC.GetUnitName(me)
	local my_name = engine_value(Engine.GetDisplayNameByUnitName, my_unit) or my_unit

	local ab_list = {}
	for i = 0, 5 do
		local ab = NPC.GetAbilityByIndex(me, i)
		if ab then
			local aname = Ability.GetName(ab)
			local lvl = Ability.GetLevel(ab) or 0
			if aname and aname ~= "" and lvl > 0 and aname ~= "generic_hidden" then
				local cd = Ability.GetCooldown(ab) or 0
				ab_list[#ab_list + 1] = {
					name = aname,
					lvl = lvl,
					cd = math.floor(cd * 10) / 10,
				}
			end
		end
	end

	local t_dota = get_dota_clock()
	local info = {
		dota_time = string.format("%d:%02d", math.floor(t_dota / 60), math.floor(t_dota % 60)),
		me = {
			hero = my_name,
			level = NPC.GetCurrentLevel(me),
			hp = Entity.GetHealth(me),
			max_hp = Entity.GetMaxHealth(me),
			mana = math.floor(NPC.GetMana(me)),
			max_mana = math.floor(NPC.GetMaxMana(me)),
			alive = Entity.IsAlive(me),
			gold = Player.GetTotalGold(my_player),
			networth = my_tp and my_tp.networth or 0,
			lasthits = my_tp and my_tp.lasthit_count or 0,
			has_scepter = NPC.HasScepter(me),
			has_shard = NPC.HasShard(me),
			kills = my_data and my_data.kills or 0,
			deaths = my_data and my_data.deaths or 0,
			assists = my_data and my_data.assists or 0,
			items = collect_items(me),
			abilities = ab_list,
		},
		allies = {},
		enemies = {},
		recent_chat = state.recent_chat,
		stack_status = state.stack.active and state.stack.phase or "idle",
	}

	for _, p in ipairs(Players.GetAll()) do
		if p ~= my_player and Entity.GetTeamNum(p) == my_team then
			local h = Player.GetAssignedHero(p)
			local td = Player.GetTeamData(p)
			local uname = h and NPC.GetUnitName(h) or ""
			local dname = (uname ~= "" and engine_value(Engine.GetDisplayNameByUnitName, uname)) or uname
			local pname = Player.GetName(p) or ""
			info.allies[#info.allies + 1] = {
				player = pname,
				hero = dname,
				level = h and NPC.GetCurrentLevel(h) or 1,
				alive = h and Entity.IsAlive(h) or false,
				kills = td and td.kills or 0,
				deaths = td and td.deaths or 0,
				assists = td and td.assists or 0,
				items = h and collect_items(h) or {},
			}
		end
	end

	for _, h in ipairs(Heroes.GetAll()) do
		if Entity.GetTeamNum(h) ~= my_team and not NPC.IsIllusion(h) then
			local uname = NPC.GetUnitName(h)
			local dname = engine_value(Engine.GetDisplayNameByUnitName, uname) or uname
			local vis = not Entity.IsDormant(h)
			info.enemies[#info.enemies + 1] = {
				hero = dname,
				level = NPC.GetCurrentLevel(h),
				alive = Entity.IsAlive(h),
				visible = vis,
				items = vis and collect_items(h) or {},
			}
		end
	end

	return info
end

local function sanitize_chat(text)
	local s = tostring(text or "")
	s = s:gsub("[\r\n\"]", " ")
	s = s:gsub(";", ",")
	s = s:gsub("%s+", " ")
	return s:match("^%s*(.-)%s*$") or ""
end

local function find_nearest_camp(unit_pos)
	local best_camp = nil
	local best_center = nil
	local best_radius = 250.0
	local best_dist = math.huge
	for _, camp in ipairs(Camps.GetAll()) do
		local box = Camp.GetCampBox(camp)
		if box and box.min and box.max then
			local center = (box.min + box.max) * 0.5
			center:SetGroundZ()
			local d = unit_pos:Distance2D(center)
			if d < best_dist then
				best_dist = d
				best_camp = camp
				best_center = center
				local half_diag = box.min:Distance2D(box.max) * 0.5
				best_radius = math.max(180.0, math.min(420.0, half_diag))
			end
		end
	end
	return best_camp, best_center, best_radius
end

local function start_camp_stack()
	if not engine_value(Engine.IsInGame) or not ui.allow_stack:Get() then return end
	local local_player = Players.GetLocal()
	local unit = nil
	if local_player then
		local sel = Player.GetSelectedUnits(local_player)
		if sel and sel[1] and Entity.IsAlive(sel[1]) and Entity.IsControllableByPlayer(sel[1], Player.GetPlayerID(local_player)) then
			unit = sel[1]
		end
	end
	if not unit then
		unit = Heroes.GetLocal()
	end
	if not unit or not Entity.IsAlive(unit) then return end

	local u_pos = Entity.GetAbsOrigin(unit)
	local camp, center, radius = find_nearest_camp(u_pos)
	if not camp or not center then
		state.subtitle = L("jv_stack_nocamp")
		state.last_active_at = os.clock()
		return
	end

	local dir_from_center = center:DirectionTo(Vector(0, 0, 0), 1.0)
	if dir_from_center:Length2D() < 0.05 then
		dir_from_center = Vector(1, 0, 0)
	end
	local wait_pos = (center + dir_from_center * (radius + 260.0)):SetGroundZ()
	local retreat_pos = (center + dir_from_center * (radius + 950.0)):SetGroundZ()

	local dota_time = get_dota_clock()
	local cur_min = math.floor(dota_time / 60)
	local cur_sec = dota_time % 60
	local hit_sec = ui.stack_sec:Get()
	local target_min = cur_sec < (hit_sec - 1.5) and cur_min or (cur_min + 1)

	state.stack.active = true
	state.stack.phase = "approach"
	state.stack.unit = unit
	state.stack.center = center
	state.stack.wait_pos = wait_pos
	state.stack.retreat_pos = retreat_pos
	state.stack.box_radius = radius
	state.stack.target_min = target_min
	state.stack.target_sec = hit_sec
	state.stack.started_at = os.clock()
	state.stack.next_tick = 0.0
	state.stack.passed_55 = false
	state.stack.last_order_at = 0.0
	state.stack.last_cmd_at = 0.0
	state.last_active_at = os.clock()
	push_log("STACK", string.format("Started camp stack: target %02d:%02d dist=%.0f", target_min, hit_sec, u_pos:Distance2D(center)))
end

local function process_stack()
	local st = state.stack
	if not st.active then return end
	if not engine_value(Engine.IsInGame) or not ui.allow_stack:Get() then
		st.active = false
		return
	end

	local now_clock = os.clock()
	if (now_clock - st.started_at) > K.STACK_TIMEOUT or not st.unit or not Entity.IsEntity(st.unit) or not Entity.IsAlive(st.unit) then
		st.active = false
		st.phase = "idle"
		push_log("STACK", "Stopped (timeout or unit dead)")
		return
	end

	if NPC.IsChannellingAbility(st.unit) or NPC.HasModifier(st.unit, "modifier_teleporting") then
		think_log("STACK", "channel", "Paused stack orders while channeling or teleporting", 3.0)
		return
	end

	if now_clock < st.next_tick then return end
	st.next_tick = now_clock + K.STACK_TICK

	local dota_time = get_dota_clock()
	local target_time = st.target_min * 60 + st.target_sec
	local dt_to_hit = target_time - dota_time
	local cur_sec = dota_time % 60
	local u_pos = Entity.GetAbsOrigin(st.unit)

	if st.phase == "approach" then
		if dt_to_hit <= 1.6 then
			st.phase = "aggro"
			think_log("STACK", "phase_aggro", "Switching to aggro phase", 1.0)
		elseif u_pos:Distance2D(st.wait_pos) > 150.0 then
			st.last_order_at = now_clock
			NPC.MoveTo(st.unit, st.wait_pos, false, true, false)
			think_log("STACK", "approach", string.format("Moving to wait spot (dt=%.1fs)", dt_to_hit), 3.0)
		else
			st.phase = "wait"
			think_log("STACK", "phase_wait", string.format("Waiting outside box (dt=%.1fs)", dt_to_hit), 1.0)
		end
	elseif st.phase == "wait" then
		local atk_range = math.max(150, NPC.GetAttackRange(st.unit) + NPC.GetAttackRangeBonus(st.unit))
		local ms = math.max(250, NPC.GetMoveSpeed(st.unit))
		local travel_lead = math.max(0.4, (st.wait_pos:Distance2D(st.center) - atk_range) / ms) + 0.45
		if dt_to_hit <= math.min(3.0, travel_lead) then
			st.phase = "aggro"
			think_log("STACK", "phase_aggro2", string.format("Starting aggro (dt=%.2fs lead=%.2fs)", dt_to_hit, travel_lead), 1.0)
		end
	elseif st.phase == "aggro" then
		local neutrals = NPCs.InRadius(st.center, st.box_radius + 360.0, Entity.GetTeamNum(st.unit), Enum.TeamType.TEAM_ENEMY, true, true)
		local target_creep = nil
		local min_d = math.huge
		for _, c in ipairs(neutrals) do
			if Entity.IsAlive(c) and NPC.IsNeutral(c) then
				local d = u_pos:Distance2D(Entity.GetAbsOrigin(c))
				if d < min_d then
					min_d = d
					target_creep = c
				end
			end
		end

		if target_creep then
			local local_player = Players.GetLocal()
			if local_player then
				st.last_order_at = now_clock
				Player.AttackTarget(local_player, st.unit, target_creep, false, false, false)
			end
			if dt_to_hit <= -1.4 or NPC.IsAttacking(st.unit) then
				st.phase = "pull"
				think_log("STACK", "phase_pull", "Attacked neutral, pulling out", 1.0)
			end
		else
			if dt_to_hit <= -1.2 then
				st.phase = "pull"
				think_log("STACK", "phase_pull_empty", "No creep in sight past pull time, pulling out", 1.0)
			elseif u_pos:Distance2D(st.center) > 160.0 then
				st.last_order_at = now_clock
				NPC.MoveTo(st.unit, st.center, false, true, false)
			end
		end
	elseif st.phase == "pull" then
		if cur_sec >= 55.0 then
			st.passed_55 = true
		end
		if st.passed_55 and cur_sec < 3.0 then
			st.active = false
			st.phase = "idle"
			state.subtitle = L("jv_stack_done")
			state.last_active_at = now_clock
			push_log("STACK", "Camp stack completed")
			return
		end
		st.last_order_at = now_clock
		NPC.MoveTo(st.unit, st.retreat_pos, false, true, false)
	end
end

local function trigger_bug_report(trigger, custom_note)
	local now_c = os.clock()
	if (now_c - state.last_bug_at) < 3.0 then return end
	state.last_bug_at = now_c
	state.bug_seq = state.bug_seq + 1

	local in_game = engine_value(Engine.IsInGame)
	local hero = in_game and Heroes.GetLocal() or nil
	local snap = {
		seq = state.bug_seq,
		trigger = tostring(trigger or "keybind"),
		comment = tostring(custom_note or ui.bug_note:Get() or ""),
		reveal = ui.bug_reveal:Get(),
		lua_version = JV_VERSION,
		in_game = in_game,
		map = in_game and engine_value(Engine.GetLevelNameShort) or "dashboard",
		dota_time = state.telemetry.dota_time or "0:00",
		hero = "menu",
		level = 0,
		hp = "-",
		mp = "-",
		pos = "-",
		alive = false,
		channeling = false,
		items = {},
		modifiers = {},
		stack = {
			active = state.stack.active,
			phase = state.stack.phase,
			target_min = state.stack.target_min,
			target_sec = state.stack.target_sec,
		},
		menu = {
			voice_idx = ui.voice:Get(),
			speed = ui.voice_speed:Get(),
			pitch = ui.voice_pitch:Get(),
			wake_word = ui.wake_word:Get(),
			voice_spy = ui.voice_spy:Get(),
			allow_chat = ui.allow_chat:Get(),
			allow_stack = ui.allow_stack:Get(),
		},
		flight_logs = {},
	}

	if hero and Entity.IsEntity(hero) then
		snap.hero = NPC.GetUnitName(hero) or "unknown"
		snap.level = NPC.GetCurrentLevel(hero) or 0
		snap.alive = Entity.IsAlive(hero)
		snap.channeling = NPC.IsChannellingAbility(hero)
		snap.hp = string.format("%d/%d", Entity.GetHealth(hero), Entity.GetMaxHealth(hero))
		snap.mp = string.format("%d/%d", math.floor(NPC.GetMana(hero)), math.floor(NPC.GetMaxMana(hero)))
		local p = Entity.GetAbsOrigin(hero)
		if p then
			snap.pos = string.format("%.0f, %.0f, %.0f", p.x, p.y, p.z)
		end
		for slot = 0, 8 do
			local it = NPC.GetItemByIndex(hero, slot)
			if it and Entity.IsAbility(it) then
				local inm = Ability.GetName(it)
				if inm and inm ~= "" then
					snap.items[#snap.items + 1] = {
						name = inm:gsub("^item_", ""),
						cd = math.floor((Ability.GetCooldown(it) or 0) * 10) / 10,
					}
				end
			end
		end
		local gt = GameRules.GetGameTime()
		for _, m in ipairs(NPC.GetModifiers(hero) or {}) do
			local mn = Modifier.GetName(m)
			if mn and mn ~= "" then
				local dur = Modifier.GetDuration(m) or 0
				local die_t = Modifier.GetDieTime(m) or 0
				local rem = (dur > 0 and die_t > gt) and (math.floor((die_t - gt) * 10) / 10) or dur
				snap.modifiers[#snap.modifiers + 1] = {
					name = mn,
					rem = rem,
				}
			end
		end
	end

	for _, entry in ipairs(state.flight_logs) do
		snap.flight_logs[#snap.flight_logs + 1] = entry.s
	end

	state.pending_bug_report = snap
	state.force_sync = true
	if (ui.bug_note:Get() or "") ~= "" then
		pcall(ui.bug_note.Set, ui.bug_note, "")
	end
	push_log("DIAG", "Bug report queued (" .. snap.trigger .. ")")
end

ui.bug_btn:SetCallback(function()
	trigger_bug_report("menu_button")
end)

local mm = {
	task = nil,
	status = {},
	status_at = -10.0,
	next_tick = 0.0,
	last_action = "",
	last_result = "",
	last_reason = "",
	result_seq = 0,
	gc_searching = false,
	gc_search_at = 0.0,
	client_version = nil,
	hello_sent_at = -100.0,
	last_find_at = -100.0,
	last_accept_at = -10.0,
}

function mm.call_bool(fn)
	if type(fn) ~= "function" then return false end
	local ok, res = pcall(fn)
	return ok and res == true
end

function mm.play_panel()
	if not (Panorama and Panorama.GetPanelByName) then return nil end
	local ok, panel = pcall(Panorama.GetPanelByName, "DOTAPlay", true)
	if not ok or not panel then return nil end
	local ok_v, valid = pcall(panel.IsValid, panel)
	if not ok_v or not valid then return nil end
	return panel
end

function mm.has_class(panel, name)
	if not panel then return false end
	local ok, res = pcall(panel.HasClass, panel, name)
	return ok and res == true
end

function mm.poll()
	local now = os.clock()
	local play = mm.play_panel()
	local st = {
		in_game = mm.call_bool(Engine.IsInGame),
		in_lobby = mm.call_bool(Engine.IsInLobby),
		can_accept_match = mm.call_bool(Engine.CanAcceptMatch),
		panel_ready = play ~= nil,
		panel_searching = mm.has_class(play, "FindingMatch"),
		connecting = mm.has_class(play, "Connecting"),
		play_tab_visible = mm.has_class(play, "PlayTabVisible"),
		can_reconnect = mm.has_class(play, "CanReconnect"),
		can_disconnect = mm.has_class(play, "CanDisconnect"),
	}
	if st.in_game or st.can_accept_match then mm.gc_searching = false end
	if mm.gc_searching and (now - mm.gc_search_at) > K.GC_SEARCH_MAX then mm.gc_searching = false end
	st.gc_searching = mm.gc_searching
	st.is_searching = st.panel_searching or mm.gc_searching
	st.voice_queue = ui.allow_match:Get()
	st.auto_accept = ui.auto_accept:Get()
	st.confirm_ranked = ui.confirm_ranked:Get()
	st.busy = mm.task ~= nil
	st.client_version_known = mm.get_version() ~= nil
	st.result_seq = mm.result_seq
	st.last_action = mm.last_action
	st.last_result = mm.last_result
	st.last_reason = mm.last_reason
	mm.status = st
	mm.status_at = now
	return st, play
end

function mm.snapshot()
	if (os.clock() - mm.status_at) < K.MM_POLL_CACHE and mm.status.panel_ready ~= nil then
		mm.status.busy = mm.task ~= nil
		mm.status.result_seq = mm.result_seq
		mm.status.last_action = mm.last_action
		mm.status.last_result = mm.last_result
		mm.status.last_reason = mm.last_reason
		return mm.status
	end
	return (mm.poll())
end

function mm.get_version()
	local manual = tonumber(ui.client_version:Get())
	if manual and manual > 0 then return math.floor(manual) end
	return mm.client_version
end

function mm.finish(kind, result, reason)
	mm.task = nil
	mm.last_action = kind
	mm.last_result = result
	mm.last_reason = reason or ""
	mm.result_seq = mm.result_seq + 1
	state.force_sync = true
	push_log("MM", kind .. " " .. result .. " " .. mm.last_reason)
end

function mm.click(play, button_id)
	if not play then return false end
	local js = string.format(K.JS_CLICK, button_id, button_id)
	local ok = pcall(Engine.RunScript, js, play)
	return ok
end

function mm.send_gc(name, id, json_text)
	if not (protobuf and protobuf.encodeFromJSON and protobuf.free) then return false end
	if not (GC and GC.SendMessage) then return false end
	local ok, sent = pcall(function()
		local req = protobuf.encodeFromJSON(name, json_text)
		local success, result = pcall(GC.SendMessage, req.binary, id, req.size)
		protobuf.free(req.binary)
		return success and result ~= false
	end)
	return ok and sent
end

function mm.send_gc_stop()
	return mm.send_gc("CMsgStopFindingMatch", 7036, "{}")
end

function mm.send_hello()
	mm.hello_sent_at = os.clock()
	return mm.send_gc("CMsgClientHello", 4006, '{"engine":1}')
end

function mm.build_start_json(cmd, version)
	local modes = 0
	for _, id in ipairs(cmd.mode_ids or {}) do
		modes = modes | (1 << math.floor(tonumber(id) or 0))
	end
	local groups = 0
	for _, bit in ipairs(cmd.region_bits or {}) do
		groups = groups | (1 << math.floor(tonumber(bit) or 0))
	end
	return string.format(
		'{"matchgroups":%d,"game_modes":%d,"match_type":%d,"lane_selection_flags":%d,"client_version":%d}',
		groups,
		modes,
		math.floor(tonumber(cmd.match_type) or 0),
		math.floor(tonumber(cmd.lane_flags) or 0),
		version
	)
end

function mm.wants_gc(cmd)
	if type(cmd) ~= "table" then return false end
	return type(cmd.mode_ids) == "table" and #cmd.mode_ids > 0 and type(cmd.region_bits) == "table" and #cmd.region_bits > 0
end

function mm.decode_field(buf, size, msg_name, field)
	if not buf or not protobuf then return nil end
	for _, fn_name in ipairs(K.UNVERIFIED_PB_DECODERS) do
		local fn = protobuf[fn_name]
		if type(fn) == "function" then
			local ok, data = pcall(fn, msg_name, buf, size)
			if ok then
				if type(data) == "string" then data = j_decode(data) end
				if type(data) == "table" and data[field] ~= nil then return data[field] end
			end
		end
	end
	return nil
end

function mm.capture_version(buf, size, msg_name)
	local field = msg_name == "CMsgClientWelcome" and "version" or "client_version"
	local v = tonumber(mm.decode_field(buf, size, msg_name, field))
	if v and v > 0 then
		mm.client_version = math.floor(v)
		push_log("MM", "Client version captured " .. tostring(mm.client_version))
	end
end

function mm.on_gc(msg)
	if type(msg) ~= "table" then return end
	local id = tonumber(msg.msg_type) or 0
	if id == 8055 then
		local raw = mm.decode_field(msg.binary_buffer_recv, msg.size, "CMsgStartFindingMatchResult", "result")
		local code = tonumber(raw)
		if raw == "k_EStartFindingMatchResult_OK" then code = 1 end
		if raw == "k_EStartFindingMatchResult_AlreadySearching" then code = 2 end
		local rejected = (code and code >= 100) or (type(raw) == "string" and raw:match("^k_EStartFindingMatchResult_") and not code and raw ~= "k_EStartFindingMatchResult_Invalid")
		push_log("MM", "GC start result 8055 " .. tostring(code or (rejected and "rejected" or "unknown")))
		local task = mm.task
		if not task or (task.phase ~= "gc_wait" and not task.pending_gc) then return end
		if code == 1 or code == 2 then
			mm.gc_searching = true
			mm.gc_search_at = os.clock()
			mm.status_at = -1
			if not task.pending_gc then
				return mm.finish("find_match", "ok", code == 1 and "gc_started" or "already_searching")
			end
			task.pending_gc = false
		elseif rejected then
			if task.pending_gc then
				task.pending_gc = false
			else
				return mm.finish("find_match", "failed", "gc_rejected")
			end
		end
	elseif id == 4004 then
		mm.capture_version(msg.binary_buffer_recv, msg.size, "CMsgClientWelcome")
	elseif id == 7033 then
		mm.capture_version(msg.binary_buffer_send, msg.size, "CMsgStartFindingMatch")
	end
end

function mm.run_find(task, st, play, now)
	if st.in_game then return mm.finish("find_match", "blocked", "in_game") end
	if st.can_accept_match then return mm.finish("find_match", "blocked", "can_accept") end
	if st.can_reconnect then return mm.finish("find_match", "blocked", "can_reconnect") end
	if st.connecting then return mm.finish("find_match", "blocked", "connecting") end
	if task.phase == "start" then
		if st.is_searching then return mm.finish("find_match", "ok", "already_searching") end
		mm.last_find_at = now
		task.deadline = now + K.MM_FIND_TIMEOUT
		task.tab_open = st.play_tab_visible
		task.last_click_at = 0.0
		task.phase = "ui"
		if mm.wants_gc(task.cmd) then
			task.phase = "gc_prepare"
		elseif type(task.cmd) == "table" and (task.cmd.mode_ids or task.cmd.region_bits) then
			task.dropped = true
		end
	end
	if task.phase == "gc_prepare" then
		local version = mm.get_version()
		if version then
			task.version = version
			task.phase = "gc_send"
		else
			if not task.hello_at then
				task.hello_at = now
				mm.send_hello()
			end
			if (now - task.hello_at) < K.MM_HELLO_WAIT then return end
			task.dropped = true
			task.phase = "ui"
		end
	end
	if task.phase == "gc_send" then
		local json_text = mm.build_start_json(task.cmd, task.version)
		if mm.send_gc("CMsgStartFindingMatch", 7033, json_text) then
			task.phase = "gc_wait"
			task.gc_sent_at = now
			push_log("MM", "GC start sent " .. json_text)
			return
		end
		task.dropped = true
		task.phase = "ui"
	end
	if task.phase == "gc_wait" then
		if mm.gc_searching or st.panel_searching then return mm.finish("find_match", "ok", "gc_started") end
		if (now - task.gc_sent_at) >= K.MM_GC_WAIT then
			return mm.finish("find_match", "failed", "gc_unconfirmed")
		end
		return
	end
	if st.is_searching then
		return mm.finish("find_match", "ok", task.dropped and "params_not_applied" or "ui_started")
	end
	if not st.panel_ready then return mm.finish("find_match", "failed", "no_panel") end
	if now > task.deadline then
		return mm.finish("find_match", "failed", task.clicks > 0 and "no_effect" or "timeout")
	end
	if now < task.next_at or task.clicks >= K.MM_MAX_CLICKS then return end
	local due = task.clicks == 0
	if task.clicks == 1 and not task.tab_open then
		due = st.play_tab_visible or (now - task.first_click_at) > K.MM_TAB_WAIT
	elseif task.clicks >= 1 then
		due = (now - task.last_click_at) > K.MM_RETRY_GAP
	end
	if not due then return end
	local ok = mm.click(play, "PlayButton")
	task.clicks = task.clicks + 1
	task.last_click_at = now
	if task.clicks == 1 then task.first_click_at = now end
	task.next_at = now + K.MM_CLICK_GAP
	push_log("MM", "Play click " .. tostring(task.clicks) .. " ok=" .. tostring(ok))
	local st2 = mm.poll()
	if st2.is_searching then
		mm.finish("find_match", "ok", task.dropped and "params_not_applied" or "ui_started")
	end
end

function mm.run_cancel(task, st, play, now)
	if task.phase == "start" then
		if st.in_game then return mm.finish("cancel_match", "blocked", "in_game") end
		task.phase = "wait_search"
	end
	if task.phase == "wait_search" then
		if st.is_searching then
			task.phase = "cancel"
			task.deadline = now + K.MM_CANCEL_TIMEOUT
		elseif (now - mm.last_find_at) < K.MM_FIND_GRACE then
			return
		else
			if task.pending_gc then
				local sent = mm.send_gc_stop()
				return mm.finish("cancel_match", sent and "ok" or "failed", sent and "cancelled" or "cancel_failed")
			end
			return mm.finish("cancel_match", "ok", "not_searching")
		end
	end
	if not st.is_searching then
		mm.gc_searching = false
		return mm.finish("cancel_match", "ok", "cancelled")
	end
	if now > task.deadline then return mm.finish("cancel_match", "failed", "cancel_failed") end
	if st.panel_searching and st.panel_ready and not task.ui_at then
		mm.click(play, "CancelSearchButton")
		task.ui_at = now
		push_log("MM", "Cancel click")
		local after = mm.poll()
		if not after.is_searching then return mm.finish("cancel_match", "ok", "cancelled") end
		return
	end
	local ui_waited = task.ui_at and (now - task.ui_at) > K.MM_CANCEL_UI_WAIT
	if (ui_waited or not st.panel_searching) and not task.gc_at then
		task.gc_at = now
		local sent = mm.send_gc_stop()
		push_log("MM", "GC stop sent " .. tostring(sent))
		if sent and not st.panel_searching then
			mm.gc_searching = false
			mm.status_at = -1
			return mm.finish("cancel_match", "ok", "cancelled")
		end
	end
end

function mm.run_accept(task, st, now)
	if task.phase == "start" then
		if st.in_game then return mm.finish("accept_match", "blocked", "in_game") end
		task.phase = "wait"
		task.window_until = now + K.MM_ACCEPT_WINDOW
		task.deadline = now + K.MM_ACCEPT_TIMEOUT
	end
	if st.can_accept_match then
		if now >= task.next_at then
			local ok, accepted = pcall(Engine.AcceptMatch, 1)
			mm.last_accept_at = now
			task.next_at = now + 0.5
			if ok and accepted ~= false then
				mm.gc_searching = false
				return mm.finish("accept_match", "ok", "accepted")
			end
		end
	elseif now > task.window_until then
		return mm.finish("accept_match", "blocked", "nothing_to_accept")
	end
	if now > task.deadline then return mm.finish("accept_match", "failed", "accept_failed") end
end

function mm.run_task(now)
	local task = mm.task
	if not task then return end
	local st, play = mm.poll()
	if task.kind == "find_match" then
		mm.run_find(task, st, play, now)
	elseif task.kind == "cancel_match" then
		mm.run_cancel(task, st, play, now)
	elseif task.kind == "accept_match" then
		mm.run_accept(task, st, now)
	end
end

function mm.request(kind, cmd)
	local pending_gc = kind == "cancel_match" and mm.task and mm.task.phase == "gc_wait"
	if mm.task then push_log("MM", "Preempt " .. mm.task.kind) end
	local now = os.clock()
	mm.task = { kind = kind, cmd = cmd, pending_gc = pending_gc, phase = "start", started = now, next_at = now, clicks = 0, first_click_at = 0.0 }
	mm.next_tick = now + K.MM_TICK_ACTIVE
	mm.run_task(now)
end

function mm.tick()
	local now = os.clock()
	if now < mm.next_tick then return end
	if mm.task then
		mm.next_tick = now + K.MM_TICK_ACTIVE
		mm.run_task(now)
		return
	end
	if not ui.auto_accept:Get() then return end
	mm.next_tick = now + K.MM_TICK_IDLE
	if (now - mm.last_accept_at) < K.MM_ACCEPT_GAP then return end
	if not mm.call_bool(Engine.CanAcceptMatch) then return end
	mm.last_accept_at = now
	local ok, accepted = pcall(Engine.AcceptMatch, 1)
	ok = ok and accepted ~= false
	if ok then mm.gc_searching = false end
	mm.finish("accept_auto", ok and "ok" or "failed", ok and "auto" or "accept_failed")
end

local function handle_commands(cmds)
	if type(cmds) ~= "table" then return end
	for _, cmd in ipairs(cmds) do
		if type(cmd) == "table" then
			local id = tonumber(cmd.id) or 0
			if id > state.last_ack_id then
				state.last_ack_id = id
				local action = tostring(cmd.action or "")
				push_log("CMD", "#" .. tostring(id) .. " " .. action)
				if action == "say_chat" and ui.allow_chat:Get() then
					local clean = sanitize_chat(cmd.text)
					if clean ~= "" then
						if cmd.channel == "all" then
							engine_value(Engine.ExecuteCommand, 'say "' .. clean .. '"')
						else
							engine_value(Engine.ExecuteCommand, 'say_team "' .. clean .. '"')
						end
					end
				elseif action == "stack_camp" and ui.allow_stack:Get() then
					start_camp_stack()
				elseif action == "find_match" or action == "cancel_match" or action == "accept_match" then
					if ui.allow_match:Get() then
						mm.request(action, cmd)
					else
						mm.finish(action, "blocked", "voice_disabled")
					end

				elseif action == "cancel" then
					state.stack.active = false
					state.stack.phase = "idle"
				elseif action == "quickbuy" and cmd.item then
					engine_value(Engine.SetQuickBuy, tostring(cmd.item), true)
				elseif action == "bug_report" then
					trigger_bug_report("voice", cmd.comment)
				end
			end
		end
	end
end

local function send_sync(ptt_now, force)
	if not JSON then return end
	local now_clock = os.clock()
	if not force and state.sync_inflight and (now_clock - state.sync_sent_at) < K.REQUEST_TIMEOUT then
		return
	end

	if now_clock >= state.next_telemetry_at then
		state.next_telemetry_at = now_clock + K.TELEMETRY_INTERVAL
		state.telemetry = build_telemetry()
	end

	local logs_batch = nil
	if #state.pending_logs > 0 then
		logs_batch = state.pending_logs
		state.pending_logs = {}
	end

	local bug_payload = state.pending_bug_report
	state.pending_bug_report = nil

	local lang_code = K.LANGS[ui.lang:Get() + 1] or "ru"
	local voice_pool = lang_code == "en" and K.VOICE_IDS_EN or K.VOICE_IDS
	local voice_idx = (lang_code == "en" and ui.voice_en:Get() or ui.voice:Get()) + 1
	state.telemetry.menu = mm.snapshot()
	local body_tbl = {
		ptt = ptt_now,
		wake_enabled = ui.wake_word:Get(),
		wake_silence_sec = ui.wake_pause:Get(),
		voice_spy_enabled = ui.voice_spy:Get(),
		voice_id = voice_pool[voice_idx] or voice_pool[1],
		lang = lang_code,
		lua_version = JV_VERSION,
		voice_speed = ui.voice_speed:Get(),
		voice_pitch = ui.voice_pitch:Get(),
		test_voice_seq = state.test_voice_seq,
		open_logs_seq = state.open_logs_seq,
		in_game = engine_value(Engine.IsInGame) == true,
		last_ack_id = state.last_ack_id,
		game = state.telemetry,
		lua_logs = logs_batch,
		bug_report = bug_payload,
	}

	local body_json = j_encode(body_tbl)
	if not body_json then return end

	state.sync_inflight = true
	state.sync_sent_at = now_clock
	state.next_sync_at = now_clock + K.SYNC_INTERVAL

	local url = string.format("http://127.0.0.1:%d/sync", ui.port:Get())
	local sent = HTTP.Request("POST", url, {
		headers = { ["Content-Type"] = "application/json" },
		data = body_json,
		timeout = 2,
	}, function(res)
		state.sync_inflight = false
		if not res or tonumber(res.code) ~= 200 or not res.response then
			if (os.clock() - state.last_ok_at) > 2.5 then
				if state.connected then
					push_log("HTTP", "Disconnected from local voice server")
				end
				state.connected = false
				state.status = "offline"
			end
			return
		end
		local data = j_decode(res.response)
		if not data then return end

		if not state.connected then
			push_log("HTTP", "Connected to Jarvis server v" .. tostring(data.server_version or "?"))
		end
		state.connected = true
		state.last_ok_at = os.clock()
		state.status = tostring(data.status or "idle")
		state.title = tostring(data.title or "")
		state.subtitle = tostring(data.subtitle or "")
		local server_major = tostring(data.server_version or ""):match("^(%d+)")
		state.version_mismatch = server_major ~= nil and server_major ~= JV_VERSION:match("^(%d+)")
		if state.version_mismatch then
			state.title = "J.A.R.V.I.S."
			state.subtitle = L("jv_update_needed")
		end
		state.audio_level = tonumber(data.audio_level) or 0.0
		if data.last_bug_file and data.last_bug_file ~= "" and data.last_bug_file ~= state.shown_bug_file then
			state.shown_bug_file = tostring(data.last_bug_file)
			pcall(ui.diag_status.ForceLocalization, ui.diag_status, string.format(L("jv_diag_saved"), state.shown_bug_file))
		end
		if state.status ~= "idle" then
			state.last_active_at = os.clock()
		end
		if type(data.commands) == "table" and #data.commands > 0 then
			handle_commands(data.commands)
		end
	end, "sync")

	if not sent then
		state.sync_inflight = false
	end
end

local function wrap_lines(font, size, text, max_w)
	local lines = {}
	local line = ""
	for word in tostring(text):gmatch("%S+") do
		local test = line == "" and word or (line .. " " .. word)
		if Render.TextSize(font, size, test).x > max_w and line ~= "" then
			lines[#lines + 1] = line
			line = word
		else
			line = test
		end
	end
	if line ~= "" then
		lines[#lines + 1] = line
	end
	return lines
end

local function get_target_accent()
	if not state.connected or state.status == "offline" then
		return 130, 140, 155
	elseif state.stack.active then
		return 251, 146, 60
	elseif state.status == "listening" then
		return 74, 222, 128
	elseif state.status == "analyzing" or state.status == "thinking" then
		return 250, 204, 21
	end
	return 56, 189, 248
end

local function resolve_display_strings()
	if not state.connected or state.status == "offline" then
		return L("jv_st_offline"), L("jv_st_offline_sub")
	end
	if state.stack.active then
		return L("jv_st_stacking"), string.format(L("jv_stack_sub"), state.stack.target_min, state.stack.target_sec)
	end
	local title = state.title ~= "" and state.title or L("jv_st_idle")
	if state.status == "listening" then
		return L("jv_st_listening"), state.subtitle
	elseif state.status == "analyzing" then
		return L("jv_st_analyzing"), state.subtitle
	elseif state.status == "thinking" then
		return L("jv_st_thinking"), state.subtitle
	elseif state.status == "speaking" then
		return L("jv_st_speaking"), state.subtitle
	end
	return title, state.subtitle
end

local function tween_card_width(dt, target)
	if math.abs(state.card_to - target) > 0.5 then
		state.card_from = state.card_w
		state.card_to = target
		state.card_t = 0.0
	end
	if state.card_t < 1.0 then
		state.card_t = math.min(1.0, state.card_t + dt / K.CARD_TIME)
		local inv = 1.0 - state.card_t
		state.card_w = state.card_from + (state.card_to - state.card_from) * (1.0 - inv * inv * inv)
	else
		state.card_w = state.card_to
	end
end

local function draw_arc_reactor_hud()
	if not ui.hud:Get() then return end
	if ui.hud_match_only:Get() and not engine_value(Engine.IsInGame) then return end

	load_hud_pos()
	local dt = math.min(0.1, GlobalVars.GetAbsFrameTime())
	if dt <= 0 then dt = 0.016 end

	local screen = Render.ScreenSize()
	local scale = ui.hud_scale:Get() / 100.0
	local core_r = 23.0 * scale
	local core_d = core_r * 2.0

	state.hud_x = math.max(8, math.min(screen.x - core_d - 8, state.hud_x))
	state.hud_y = math.max(8, math.min(screen.y - core_d - 8, state.hud_y))

	local cx = math.floor(state.hud_x + core_r)
	local cy = math.floor(state.hud_y + core_r)
	local center = Vec2(cx, cy)

	local tr, tg, tb = get_target_accent()
	local lerp_k = 1.0 - math.exp(-dt * 10.0)
	state.color_r = state.color_r + (tr - state.color_r) * lerp_k
	state.color_g = state.color_g + (tg - state.color_g) * lerp_k
	state.color_b = state.color_b + (tb - state.color_b) * lerp_k

	local r = math.floor(state.color_r)
	local g = math.floor(state.color_g)
	local b = math.floor(state.color_b)

	state.smooth_level = state.smooth_level + (state.audio_level - state.smooth_level) * (1.0 - math.exp(-dt * 24.0))

	local speed = 38.0
	if state.status == "analyzing" or state.status == "thinking" then
		speed = 180.0
	elseif state.status == "speaking" or state.status == "listening" then
		speed = 95.0
	elseif state.stack.active then
		speed = 120.0
	end
	state.angle_outer = (state.angle_outer + dt * speed) % 360.0
	state.angle_inner = (state.angle_inner - dt * speed * 1.45) % 360.0

	local cur_x, cur_y = Input.GetCursorPos()
	local dx_cur, dy_cur = cur_x - cx, cur_y - cy
	local hovered_core = (dx_cur * dx_cur + dy_cur * dy_cur) <= ((core_r + 6) * (core_r + 6))
	local hovered_card = state.card_w > 40.0
		and cur_x >= state.card_box_x1
		and cur_x <= state.card_box_x2
		and cur_y >= state.card_box_y1
		and cur_y <= state.card_box_y2

	local now_clock = os.clock()
	local show_card = state.stack.active
		or state.status ~= "idle"
		or hovered_core
		or hovered_card
		or state.dragging
		or (now_clock - state.last_active_at) < K.IDLE_COLLAPSE_SEC

	local max_card_w = math.min(435.0 * scale, screen.x - (cx + core_r) - 16.0)
	local target_card_w = (show_card and max_card_w > 120.0) and max_card_w or 0.0
	tween_card_width(dt, target_card_w)

	if state.card_w > 8.0 then
		local title_str, sub_str = resolve_display_strings()
		local title_sz = math.max(10, math.floor(11 * scale))
		local body_sz = math.max(11, math.floor(12 * scale))
		local text_x = cx + core_r + 10.0 * scale
		local card_x = cx + 8.0 * scale
		local card_w = state.card_w + (core_r - 8.0 * scale)
		local avail_text_w = math.max(60.0, card_x + card_w - text_x - 12.0 * scale)
		local lines = sub_str ~= "" and wrap_lines(fonts.body, body_sz, sub_str, avail_text_w) or {}
		local max_lines = 10
		local line_count = math.min(max_lines, #lines)
		if #lines > max_lines then
			lines[max_lines] = lines[max_lines] .. "..."
		end
		local card_h = line_count >= 2 and math.floor((26.0 + line_count * 14.5) * scale) or math.floor(42.0 * scale)
		local card_y = line_count <= 2 and math.floor(cy - card_h * 0.5) or math.floor(cy - core_r - 2.0 * scale)
		card_y = math.max(6, math.min(math.floor(screen.y - card_h - 6), card_y))
		state.card_box_x1 = card_x
		state.card_box_y1 = card_y
		state.card_box_x2 = card_x + card_w
		state.card_box_y2 = card_y + card_h
		local p1 = Vec2(card_x, card_y)
		local p2 = Vec2(card_x + card_w, card_y + card_h)
		local card_alpha = math.min(1.0, state.card_w / math.max(40.0, max_card_w * 0.4))
		local rounding = 10.0 * scale

		if ui.hud_blur:Get() then
			Render.Blur(p1, p2, card_alpha, card_alpha, rounding, Enum.DrawFlags.RoundCornersAll)
		end
		Render.FilledRect(p1, p2, Color(13, 17, 23, math.floor(218 * card_alpha)), rounding, Enum.DrawFlags.RoundCornersAll)
		Render.Rect(p1, p2, Color(r, g, b, math.floor(90 * card_alpha)), rounding, Enum.DrawFlags.RoundCornersAll, 1.0)

		Render.PushClip(p1, p2, false)
		Render.Text(fonts.title, title_sz, title_str:upper(), Vec2(text_x, card_y + 7.0 * scale), Color(r, g, b, math.floor(245 * card_alpha)))

		if state.status == "listening" or state.status == "speaking" or state.status == "analyzing" then
			local bar_w = 2.0 * scale
			local bar_gap = 2.5 * scale
			local bars_x = card_x + card_w - 32.0 * scale
			local bars_cy = card_y + 13.0 * scale
			for i = 0, 4 do
				local wave = 0.3 + 0.7 * math.abs(math.sin(now_clock * 11.0 + i * 0.9))
				local bh = (3.0 + wave * 9.0 * math.max(0.25, state.smooth_level)) * scale
				local bx = bars_x + i * (bar_w + bar_gap)
				Render.FilledRect(Vec2(bx, bars_cy - bh * 0.5), Vec2(bx + bar_w, bars_cy + bh * 0.5), Color(r, g, b, math.floor(235 * card_alpha)), bar_w * 0.5, Enum.DrawFlags.RoundCornersAll)
			end
		end

		for i = 1, line_count do
			Render.Text(fonts.body, body_sz, lines[i], Vec2(text_x, card_y + (22.0 + (i - 1) * 14.5) * scale), Color(235, 240, 245, math.floor(235 * card_alpha)))
		end
		Render.PopClip()
	end

	local pulse = 0.65 + 0.35 * math.sin(now_clock * 6.0) + state.smooth_level * 0.45
	Render.CircleGradient(center, core_r + 9.0 * scale, Color(r, g, b, 0), Color(r, g, b, math.min(130, math.floor(70 * pulse))))
	Render.FilledCircle(center, core_r, Color(12, 16, 22, 242), 0.0, 1.0, 36)

	for i = 0, 2 do
		Render.Circle(center, core_r - 3.0 * scale, Color(r, g, b, 215), 2.2 * scale, (state.angle_outer + i * 120.0) % 360.0, 0.22, true, 16)
	end
	for i = 0, 3 do
		Render.Circle(center, core_r - 8.0 * scale, Color(r, g, b, 145), 1.6 * scale, (state.angle_inner + i * 90.0) % 360.0, 0.15, true, 12)
	end

	local nuc_r = (5.5 + state.smooth_level * 3.2) * scale
	Render.FilledCircle(center, nuc_r, Color(r, g, b, 245), 0.0, 1.0, 24)

	if state.stack.active and engine_value(Engine.IsInGame) and state.stack.center then
		local sp, vis = Render.WorldToScreen(state.stack.center)
		if vis then
			local pill_txt = string.format(L("jv_stack_world"), state.stack.target_sec)
			local tsz = Render.TextSize(fonts.title, 12, pill_txt)
			local pw = tsz.x + 18
			local ph = 22
			local pp1 = Vec2(sp.x - pw * 0.5, sp.y - ph * 0.5)
			local pp2 = Vec2(sp.x + pw * 0.5, sp.y + ph * 0.5)
			Render.FilledRect(pp1, pp2, Color(14, 16, 18, 210), 11, Enum.DrawFlags.RoundCornersAll)
			Render.Rect(pp1, pp2, Color(251, 146, 60, 180), 11, Enum.DrawFlags.RoundCornersAll, 1.0)
			Render.Text(fonts.title, 12, pill_txt, Vec2(pp1.x + 9, pp1.y + 4), Color(251, 146, 60, 255))
		end
	end
end

local updater = {}

do
	local REPO = "TheBlazikensOPS/jarvis-dota"
	local LATEST_MIRRORS = {
		"https://raw.githubusercontent.com/" .. REPO .. "/main/latest.txt",
		"https://gcore.jsdelivr.net/gh/" .. REPO .. "@main/latest.txt",
		"https://fastly.jsdelivr.net/gh/" .. REPO .. "@main/latest.txt",
		"https://cdn.jsdelivr.net/gh/" .. REPO .. "@main/latest.txt",
	}
	local BODY_MIRRORS = {
		"https://github.com/" .. REPO .. "/releases/download/v%s/jarvis_voice.lua",
		"https://raw.githubusercontent.com/" .. REPO .. "/v%s/lua/jarvis_voice.lua",
		"https://gcore.jsdelivr.net/gh/" .. REPO .. "@v%s/lua/jarvis_voice.lua",
		"https://fastly.jsdelivr.net/gh/" .. REPO .. "@v%s/lua/jarvis_voice.lua",
		"https://cdn.jsdelivr.net/gh/" .. REPO .. "@v%s/lua/jarvis_voice.lua",
		"https://raw.githubusercontent.com/" .. REPO .. "/main/lua/jarvis_voice.lua",
	}
	local CHECK_DELAY = 6
	local CHECK_EVERY = 3600
	local NET_TIMEOUT = 10
	local BODY_MIN = 20000
	local clock0 = os.time()

	updater.state = "idle"
	updater.err = nil
	updater.latest = nil
	updater.path = nil
	updater.next_check = 0
	updater.loaded = false
	updater.first = true
	updater.reload_at = nil
	updater.check_deadline = nil
	updater.check_finish = nil
	updater.shown_status = ""
	updater.shown_btn = ""

	local function vnum(v)
		local s = tostring(v or "")
		local a, b, c = s:match("^(%d+)%.(%d+)%.(%d+)$")
		if not a then
			a, b = s:match("^(%d+)%.(%d+)$")
			c = "0"
		end
		if not a then return 0 end
		return tonumber(a) * 1000000 + tonumber(b) * 1000 + (tonumber(c) or 0)
	end

	local function find_script_path()
		if updater.path ~= nil then return updater.path or nil end
		local list = {}
		local ok_i, src = pcall(function()
			if type(debug) ~= "table" or not debug.getinfo then return nil end
			local inf = debug.getinfo(1, "S")
			return type(inf) == "table" and inf.source or nil
		end)
		if ok_i and type(src) == "string" then
			local s = src:match("^@%s*(.+%.lua)%s*$")
			if s and s:lower():match("([^/\\]+)$") == "jarvis_voice.lua" then
				list[#list + 1] = s
			end
		end
		local ok_d, raw_dir = pcall(function() return Engine.GetCheatDirectory() end)
		local dir = (ok_d and type(raw_dir) == "string") and raw_dir:gsub("[\\/]$", "") or ""
		if dir ~= "" then
			list[#list + 1] = dir .. "\\scripts\\jarvis_voice.lua"
			list[#list + 1] = dir .. "/scripts/jarvis_voice.lua"
		end
		list[#list + 1] = "scripts/jarvis_voice.lua"
		updater.path = false
		for _, p in ipairs(list) do
			local ok_f, f = pcall(io.open, p, "rb")
			if ok_f and f then
				f:close()
				updater.path = p
				break
			end
		end
		return updater.path or nil
	end

	local function write_file(path, body)
		local ok, f = pcall(io.open, path, "wb")
		if not ok or not f then return false end
		local w = f:write(body)
		f:close()
		return w ~= nil
	end

	local function read_file(path)
		local ok, f = pcall(io.open, path, "rb")
		if not ok or not f then return nil end
		local t = f:read("a") or ""
		f:close()
		return t
	end

	local function valid_body(body, want)
		if #body < BODY_MIN then return false end
		if not body:find('JV_VERSION = "' .. want .. '"', 1, true) then return false end
		if not body:match("return script%s*$") then return false end
		return true
	end

	function updater.render()
		local st, err = updater.state, updater.err
		local text, btn
		if st == "error" then
			text = L(err or "jv_upd_err_net")
			btn = L("jv_upd_btn_check")
		elseif st == "available" then
			text = string.format(L("jv_upd_avail"), tostring(updater.latest or "?"))
			btn = L("jv_upd_install")
		elseif st == "loading" then
			text = string.format(L("jv_upd_loading"), tostring(updater.latest or "?"))
			btn = nil
		elseif st == "done" then
			text = string.format(L("jv_upd_done"), tostring(updater.latest or "?"))
			btn = L("jv_upd_reload")
		elseif st == "latest" then
			text = string.format(L("jv_upd_latest"), JV_VERSION)
			btn = L("jv_upd_btn_check")
		elseif st == "checking" then
			text = L("jv_upd_checking")
			btn = nil
		else
			text = L("jv_upd_status_idle")
			btn = L("jv_upd_btn_check")
		end
		if text ~= updater.shown_status then
			updater.shown_status = text
			pcall(ui.upd_status.ForceLocalization, ui.upd_status, text)
		end
		if btn and btn ~= updater.shown_btn then
			updater.shown_btn = btn
			pcall(ui.upd_btn.ForceLocalization, ui.upd_btn, btn)
		end
	end

	function updater.install()
		local want = updater.latest
		if not want or vnum(want) <= vnum(JV_VERSION) then return end
		if updater.state == "loading" or updater.state == "done" then return end
		local path = find_script_path()
		if not path then
			updater.state, updater.err = "error", "jv_upd_err_path"
			updater.render()
			return
		end
		updater.state, updater.err = "loading", nil
		updater.render()

		local start = Config.ReadInt(K.UPD_SECTION, "body_mirror", 1)
		if not BODY_MIRRORS[start] then start = 1 end
		local tried = {}
		local function attempt(k)
			local idx = ((start - 1 + k) % #BODY_MIRRORS) + 1
			if tried[idx] then
				updater.state, updater.err = "error", "jv_upd_err_file"
				updater.render()
				return
			end
			tried[idx] = true
			local url = string.format(BODY_MIRRORS[idx], want)
			local sent = HTTP.Request("GET", url, { timeout = NET_TIMEOUT }, function(res)
				local body = tonumber(res and res.code) == 200 and type(res.response) == "string" and res.response or nil
				if not body or not valid_body(body, want) then
					if k + 1 < #BODY_MIRRORS then attempt(k + 1) else
						updater.state, updater.err = "error", "jv_upd_err_file"
						updater.render()
					end
					return
				end
				Config.WriteInt(K.UPD_SECTION, "body_mirror", idx)
				local old = read_file(path)
				if old then pcall(write_file, path .. ".backup", old) end
				local tmp = path .. ".tmp"
				if not write_file(tmp, body) then
					updater.state, updater.err = "error", "jv_upd_err_write"
					updater.render()
					return
				end
				pcall(os.remove, path)
				local okr, moved = pcall(os.rename, tmp, path)
				if not okr or not moved then
					if not write_file(path, body) then
						pcall(os.remove, tmp)
						updater.state, updater.err = "error", "jv_upd_err_write"
						updater.render()
						return
					end
					pcall(os.remove, tmp)
				end
				updater.state = "done"
				push_log("UPD", "Installed script v" .. want)
				updater.render()
			end, "jv_upd_body")
			if sent == false then
				if k + 1 < #BODY_MIRRORS then attempt(k + 1) else
					updater.state, updater.err = "error", "jv_upd_err_net"
					updater.render()
				end
			end
		end
		attempt(0)
	end

	function updater.check(manual)
		if updater.state == "checking" or updater.state == "loading" or updater.state == "done" then return end
		updater.state, updater.err = "checking", nil
		updater.render()

		local best, finalized = nil, false
		local idx = 0
		local function finish()
			if finalized then return end
			finalized = true
			updater.check_deadline = nil
			updater.check_finish = nil
			if not best then
				local cached = Config.ReadString(K.UPD_SECTION, "latest", "")
				if vnum(cached) > vnum(JV_VERSION) then
					Config.WriteInt(K.UPD_SECTION, "fails", 0)
					updater.latest, updater.state = cached, "available"
					updater.render()
					if ui.upd_auto:Get() then updater.install() end
					return
				end
				local fails = Config.ReadInt(K.UPD_SECTION, "fails", 0) + 1
				Config.WriteInt(K.UPD_SECTION, "fails", fails)
				updater.next_check = os.time() + math.min(600 * fails, 1800)
				if manual then
					updater.state, updater.err = "error", "jv_upd_err_net"
				else
					updater.state, updater.err = "idle", nil
				end
				updater.render()
				return
			end
			Config.WriteInt(K.UPD_SECTION, "fails", 0)
			Config.WriteInt(K.UPD_SECTION, "checked_at", os.time())
			Config.WriteString(K.UPD_SECTION, "latest", best)
			updater.latest = best
			if vnum(best) <= vnum(JV_VERSION) then
				updater.state = "latest"
				updater.render()
				return
			end
			updater.state = "available"
			updater.render()
			if ui.upd_auto:Get() then updater.install() end
		end

		local function next_attempt()
			idx = idx + 1
			if idx > #LATEST_MIRRORS then finish() return end
			local url = LATEST_MIRRORS[idx]
			local ok, sent = pcall(HTTP.Request, "GET", url, { timeout = NET_TIMEOUT }, function(res)
				local code = tonumber(res and res.code) or 0
				local body = code == 200 and type(res.response) == "string" and res.response:gsub("^\239\187\191", "") or nil
				local want = body and (body:match("^%s*(%d+%.%d+%.%d+)%s*$") or body:match("^%s*(%d+%.%d+)%s*$"))
				if want and (not best or vnum(want) > vnum(best)) then
					best = want
				end
				next_attempt()
			end, "jv_upd_check")
			if not ok or sent == false then
				next_attempt()
			end
		end

		next_attempt()
		updater.check_deadline = os.clock() + NET_TIMEOUT * #LATEST_MIRRORS + 8
		updater.check_finish = finish
	end

	function updater.tick()
		if updater.reload_at and os.time() >= updater.reload_at then
			updater.reload_at = nil
			pcall(Engine.ReloadScriptSystem)
			return
		end
		if updater.state == "checking" and updater.check_deadline and os.clock() > updater.check_deadline then
			if updater.check_finish then updater.check_finish() end
		end
		local t = os.time()
		if t < clock0 + CHECK_DELAY or t < (updater.next_check or 0) then return end
		updater.next_check = t + 30
		if not updater.loaded then
			updater.loaded = true
			local v = Config.ReadString(K.UPD_SECTION, "latest", "")
			if vnum(v) > vnum(JV_VERSION) then
				updater.latest, updater.state = v, "available"
				updater.render()
				if ui.upd_auto:Get() then updater.install() end
			end
		end
		if not updater.first and (t - Config.ReadInt(K.UPD_SECTION, "checked_at", 0)) < CHECK_EVERY then
			return
		end
		updater.first = false
		updater.check(false)
	end

	ui.upd_btn:SetCallback(function()
		if updater.state == "done" then
			updater.reload_at = os.time() + 1
		elseif updater.state == "available" then
			updater.install()
		elseif updater.state ~= "checking" and updater.state ~= "loading" then
			updater.check(true)
		end
	end)
end

local script = {}

function script.OnGCMessage(msg)
	pcall(mm.on_gc, msg)
	return true
end

function script.OnFrame()
	if not ui.enable:Get() then return end
	local ok_mm, err_mm = pcall(mm.tick)
	if not ok_mm and err_mm ~= state.tick_error then
		state.tick_error = err_mm
		push_log("ERR", "mm: " .. tostring(err_mm))
	end
	if state.dragging then
		local mx, my = Input.GetCursorPos()
		local screen = Render.ScreenSize()
		local core_d = 46.0 * (ui.hud_scale:Get() / 100.0)
		state.hud_x = math.max(8, math.min(screen.x - core_d - 8, mx - state.drag_dx))
		state.hud_y = math.max(8, math.min(screen.y - core_d - 8, my - state.drag_dy))
	end
	local ok, err = pcall(draw_arc_reactor_hud)
	if not ok and err ~= state.draw_error then
		state.draw_error = err
		push_log("ERR", "draw: " .. tostring(err))
		Log.Write("[Jarvis Voice] draw: " .. tostring(err))
	end
end

function script.OnUpdateEx()
	if not ui.enable:Get() then return end
	updater.tick()
	if ui.bug_key:IsPressed() and not Input.IsInputCaptured() then
		trigger_bug_report("hotkey_f8")
	end
	local now_clock = os.clock()
	local ptt_now = ui.ptt_key:IsDown() and not Input.IsInputCaptured()
	local ptt_changed = ptt_now ~= state.last_ptt
	if ptt_changed then
		state.last_ptt = ptt_now
		state.force_sync = false
		push_log("PTT", ptt_now and "down" or "up")
		if ui.sound_fx:Get() then
			engine_value(Engine.PlayVol, ptt_now and "sounds/ui/buttonclick.vsnd_c" or "sounds/ui/buttonclickrelease.vsnd_c", 0.14)
		end
		send_sync(ptt_now, true)
	elseif state.force_sync then
		state.force_sync = false
		send_sync(ptt_now, true)
	elseif now_clock >= state.next_sync_at then
		send_sync(ptt_now, false)
	end
end

function script.OnUpdate()
	if not ui.enable:Get() then return end
	process_stack()
end

function script.OnKeyEvent(data)
	if not ui.enable:Get() or not ui.hud:Get() then return true end
	if ui.hud_match_only:Get() and not engine_value(Engine.IsInGame) then return true end
	if data.key ~= Enum.ButtonCode.KEY_MOUSE1 then return true end

	load_hud_pos()
	local scale = ui.hud_scale:Get() / 100.0
	local core_r = 23.0 * scale
	local cx = state.hud_x + core_r
	local cy = state.hud_y + core_r
	local mx, my = Input.GetCursorPos()
	local inside = ((mx - cx) * (mx - cx) + (my - cy) * (my - cy)) <= ((core_r + 6) * (core_r + 6))

	if data.event == Enum.EKeyEvent.EKeyEvent_KEY_DOWN then
		if inside and not Input.IsInputCaptured() then
			state.dragging = true
			state.drag_dx = mx - state.hud_x
			state.drag_dy = my - state.hud_y
			state.last_active_at = os.clock()
			return false
		end
	elseif data.event == Enum.EKeyEvent.EKeyEvent_KEY_UP and state.dragging then
		state.dragging = false
		save_hud_pos()
		return false
	end
	return true
end

function script.OnPrepareUnitOrders(data)
	if not state.stack.active then return true end
	if data.npc == state.stack.unit and (os.clock() - state.stack.last_order_at) > 0.08 then
		state.stack.active = false
		state.stack.phase = "idle"
		push_log("STACK", "Canceled by manual order")
	end
	return true
end

function script.OnPostReceivedNetMessage(msg)
	if not protobuf or not JSON or not msg or msg.message_id ~= 612 then return true end
	local ok, tbl = pcall(function()
		return JSON:decode(protobuf.decodeToJSONfromObject(msg.msg_object))
	end)
	if ok and type(tbl) == "table" and tbl.message_text and tbl.message_text ~= "" then
		state.recent_chat[#state.recent_chat + 1] = {
			player_id = tbl.source_player_id or -1,
			text = tostring(tbl.message_text),
		}
		if #state.recent_chat > 6 then
			table.remove(state.recent_chat, 1)
		end
	end
	return true
end

function script.OnGameEnd()
	mm.task = nil
	mm.gc_searching = false
	state.stack.active = false
	state.stack.phase = "idle"
	state.recent_chat = {}
	state.telemetry = {}
end

return script
