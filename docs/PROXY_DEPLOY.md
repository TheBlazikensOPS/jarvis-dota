# Прокси J.A.R.V.I.S. на Cloudflare Workers: развёртывание

Worker хранит общие ключи Groq, Gemini и токен STRATZ в секретах, клиент их не видит. Код: `worker/`. Бесплатный тариф Cloudflare.

## Что делает прокси

| Метод и путь | Назначение |
|---|---|
| GET /health | проверка живости |
| GET /v1/config | список моделей (name, provider), лимиты, флаги, min_client_version |
| POST /v1/chat | чат (OpenAI-совместимое тело), модель только из белого списка |
| POST /v1/stt | распознавание речи (Groq Whisper) |
| POST /v1/meta/stratz | именованные запросы STRATZ с нормализованным ответом и кэшем |

Клиент обязан слать `X-Jarvis-Install` (UUID v4) и `X-Jarvis-Version` (semver). Заголовок `Origin` приводит к 403, CORS не отдаётся.

## 1. Подготовка с нуля

1. Зарегистрируйтесь на https://dash.cloudflare.com (бесплатный аккаунт, карта не нужна).
2. Установите Node.js 20+ (https://nodejs.org).
3. Получите ключи:
   - Groq: https://console.groq.com/keys
   - Gemini: https://aistudio.google.com/apikey
   - STRATZ: https://stratz.com/api (токен нужно создать в личном кабинете)
4. В каталоге проекта:

```
cd worker
npm install
npm test
npm run typecheck
```

5. Войдите в Cloudflare:

```
npx wrangler login
```

Откроется браузер, нажмите Allow.

## 2. Секреты

Три команды, значение вводится в ответ на запрос (в файлы и историю оно не попадает):

```
npx wrangler secret put GROQ_API_KEY
npx wrangler secret put GEMINI_API_KEY
npx wrangler secret put STRATZ_TOKEN
```

Для локальной отладки скопируйте `.dev.vars.example` в `.dev.vars` (файл в .gitignore) и запустите `npm run dev`.

## 3. Деплой

```
npm run deploy
```

Wrangler применит миграцию Durable Object (`new_sqlite_classes = ["Limiter"]`) и выведет адрес вида `https://jarvis-proxy.<ваш-поддомен>.workers.dev`. Этот адрес вписывается в клиент как URL прокси.

Проверка:

```
curl https://jarvis-proxy.<поддомен>.workers.dev/health
curl https://jarvis-proxy.<поддомен>.workers.dev/v1/config
```

## 4. Смена конфигурации (CONFIG_JSON)

Всё, что можно менять без релиза клиента, лежит в `worker/wrangler.toml`, секция `[vars]`, переменная `CONFIG_JSON` (JSON). Отсутствующие ключи берутся из значений по умолчанию в `src/config.ts`. При синтаксической ошибке в JSON используются значения по умолчанию (в логе появится `config_invalid`), поэтому после правки проверяйте `/v1/config`.

Ключи:

- `min_client_version` - клиенты ниже этой версии получают 426 `client_too_old`.
- `models` - список `{name, provider, id}`. Порядок = приоритет для клиента. `name` - логическое имя (его видит клиент), `id` - реальный ID модели у провайдера (остаётся на сервере). Провайдер `groq` или `gemini`.
- `stt_model`, `max_tokens_cap` (потолок max_tokens, 1200), `stt_max_bytes` (1 МБ), `chat_max_body_bytes`, `stratz_cache_ttl_s` (21600 = 6 ч; допустимо 6-12 ч).
- `limits` - см. ниже.
- `flags.stratz` - выключить STRATZ (503 `stratz_disabled`), `flags.kill_switch`.

После правки: `npm run deploy`.

### Как поднять лимиты

Измените числа в `limits`: `stt_per_install_day`, `chat_per_install_day`, `stratz_per_install_day`, `stt_per_ip_day`, `chat_per_ip_day`, `stratz_per_ip_day` (лимит на IP), `stt_global_per_day`, `chat_global_per_day`, `stratz_global_per_day` (отдельный общий суточный потолок на каждую категорию). Деплой. Клиент читает актуальные значения из `/v1/config`.

### Аварийный выключатель

В `CONFIG_JSON` поставьте `"flags": {"stratz": true, "kill_switch": true}` и `npm run deploy`. Все защищённые маршруты отвечают 503 `kill_switch`, `/health` и `/v1/config` продолжают работать. Обратно: `false` и деплой. Быстрее всего: в панели Cloudflare, Workers, jarvis-proxy, Settings, Variables, поправить CONFIG_JSON (следующий `wrangler deploy` перезапишет значение из файла, поэтому потом синхронизируйте файл).

## 5. Счётчики лимитов: выбранное решение

Выбрано: один Durable Object с SQLite-хранилищем на каждые сутки UTC (`idFromName("YYYY-MM-DD")`). Внутри таблица `c(k, n)` с ключами `chat:i:<install>`, `chat:p:<ip>`, `chat:g` и аналогично для stt и stratz. Проверка и инкремент трёх счётчиков категории идут в одной синхронной транзакции, поэтому гонок нет, а отклонённый запрос квоту не расходует. Возврат (`refund`) работает так же, отдельным вызовом DO. Через 48 часов сработает alarm и очистит таблицу.

Обоснование:

- Durable Objects с SQLite доступны на бесплатном тарифе (классы с `new_sqlite_classes`); KV для счётчиков не подходит: нет атомарного инкремента, а лимит записей в KV на free очень мал.
- Один объект на сутки проще шардирования и обрабатывает сотни запросов в секунду, что для проекта с запасом.
- Сутки сбрасываются сами (новый ID = новый пустой объект), логика сброса не нужна.

Ограничение: при исчерпании возвращается 429 `quota_exceeded` со `scope` = `install`, `ip` или `global` и `reset_at` (следующая полночь UTC, epoch секунды). Если превышено несколько лимитов, приоритет install, ip, global. Запросы, не прошедшие валидацию (плохая модель, размер, параметры), квоту не тратят. Запрос, обслуженный из кэша STRATZ, квоту тратит. Если обращение к провайдеру закончилось исключением, ответом 429 или статусом 500 и выше, единица квоты (install, ip и global той же категории, не ниже нуля) возвращается. Для STRATZ возврата нет только при ошибках 4xx кроме 429.

Квоты бесплатного тарифа, которые я знаю на момент написания (ПЕРЕПРОВЕРЬТЕ на https://developers.cloudflare.com/workers/platform/limits/ и https://developers.cloudflare.com/durable-objects/platform/pricing/ перед деплоем, цифры меняются):

- Workers: порядка 100 000 запросов в сутки, около 10 мс CPU на запрос, 50 подзапросов на запрос.
- Durable Objects (SQLite): порядка 100 000 запросов в сутки и 100 000 записанных строк в сутки, 5 ГБ хранилища.

Каждый защищённый запрос = 1 вызов DO и до 3 записей строк. Сумма глобальных потолков по умолчанию 1800 + 1200 + 2000 = 5000 запросов в сутки, это около 15 000 записей строк, с большим запасом под лимит 100 000. Не поднимайте сумму глобальных потолков выше примерно трети от суточного лимита записей. Когда лимит Cloudflare исчерпан, Worker начнёт отдавать ошибки Cloudflare до конца суток: это естественный предохранитель, но клиенты получат сбои, а не аккуратный 429.

CPU: разбор multipart на 1 МБ укладывается в бесплатные 10 мс не всегда уверенно. Если в логах Cloudflare появятся ошибки превышения CPU на /v1/stt, уменьшите `stt_max_bytes` (клиент должен сжимать/обрезать запись) или перейдите на платный план Workers.

## 6. Стартовые лимиты и подбор под квоты провайдеров

По умолчанию на установку в сутки: stt 40, chat 200, stratz 300. На IP в сутки: stt 60, chat 600, stratz 900. Глобально в сутки (отдельный счётчик на каждую категорию): stt 1800, chat 1200, stratz 2000.

Лимиты Groq (бесплатный тариф, на всю организацию): whisper-large-v3-turbo даёт 20 запросов в минуту и 2000 в сутки, поэтому глобальный потолок STT стоит 1800 с запасом. Чат-модели Groq (gpt-oss-20b, gpt-oss-120b, qwen/qwen3.8-27b) имеют на каждую модель 30 запросов в минуту (RPM), 1000 в сутки (RPD), 8K токенов в минуту (TPM) и 200K токенов в сутки (TPD). Durable Objects на бесплатном тарифе: 100000 запросов и 100000 записанных строк в сутки.

Клиент для gemini-4-hydrogen передаёт `reasoning_effort: low`, а при ответе 400 повторяет запрос без этого параметра.

Подбор: возьмите бесплатные дневные квоты Groq и Gemini (смотрите актуальные цифры в консолях провайдеров, Groq: https://console.groq.com/settings/limits, Gemini: https://ai.google.dev/gemini-api/docs/rate-limits) и разделите на ожидаемое число активных установок. Пример: если по Whisper у Groq доступно N секунд аудио в сутки, а средняя реплика 5 секунд, то `stt_per_install_day` x число установок x 5 с должно быть не больше N. Аналогично для чата: учитывайте, что запасные модели в `models` имеют собственные квоты (клиент при 429 переходит на следующую модель), а глобальные потолки категорий ограничивают сумму. Начинайте строже, поднимайте по логам: в логах Cloudflare видны только коды (`quota_exceeded`, `upstream_rate_limited`), по их частоте понятно, что упирается.

## 7. STRATZ: проверка схемы через introspection

Запросы к STRATZ написаны без доступа к сети и помечены константой `UNVERIFIED_STRATZ_SCHEMA` в `src/stratz.ts`. Имена полей (`heroStats.winDay`, `heroStats.matchUp`, `itemStartingPurchase`, `itemFullPurchase`, `constants.gameVersions`, значения enum `POSITION_n`, `DIVINE`, `IMMORTAL` и т.д.) и смысл `winCount` в `matchUp` нужно сверить.

Способ 1: открыть https://api.stratz.com/graphiql, авторизоваться токеном и изучить вкладку Docs.

Способ 2: introspection запросом (User-Agent обязательно `STRATZ_API`):

```
curl -s https://api.stratz.com/graphql \
  -H "Authorization: Bearer $STRATZ_TOKEN" \
  -H "User-Agent: STRATZ_API" \
  -H "Content-Type: application/json" \
  -d '{"query":"{ __type(name: \"HeroStatsType\") { fields { name args { name type { name kind ofType { name } } } } } }"}'
```

Названия типов тоже могут отличаться: сначала `{ __schema { queryType { fields { name } } } }`, затем `__type` для найденного типа `heroStats`. Затем:

1. Исправьте `buildQuery` в `src/stratz.ts` под реальные имена и аргументы.
2. Выполните реальный запрос, сохраните ответ в `worker/test/fixtures/stratz_raw.json` (сейчас там рукописные данные в предполагаемой форме) и поправьте `normalize`, пока тест нормализации не пройдёт на настоящем ответе.
3. Нормализованные формы ответа (контракт для клиента) менять нельзя.

Пока схема не сверена, `/v1/meta/stratz` может отвечать 502 `upstream_error`. Временно отключить: `"flags": {"stratz": false}`.

## 8. Приватность

- Аудио голосовых команд проходит через ваш Worker и далее уходит в Groq. Worker его не сохраняет и не логирует; в логах только маршрут, HTTP-код и код ошибки (без install_id, IP, текста запросов, аудио).
- Тексты чата и запросы к моделям также проходят через сервер (владельца прокси), как и провайдер-сторона обработки у Groq и Gemini. Если вы владелец прокси, технически вы можете включить логирование, поэтому честно скажите об этом пользователям.
- Cloudflare сам хранит стандартные метаданные запросов (IP, URL) по своим правилам. Включённая в `wrangler.toml` observability записывает логи Worker; в них попадают только строки из `console.log` Worker.
- Счётчики в Durable Object содержат install_id и IP на период до 48 часов.
- Секреты хранятся только в Cloudflare secrets; ответы Worker и логи секретов не содержат (покрыто тестами), а если провайдер вдруг отдаст ключ в тексте ошибки чата, он заменяется на `[redacted]`.

## 9. Коды ошибок

400 `bad_request`, `model_not_allowed`, `query_not_allowed`; 403 `forbidden` (Origin); 404 `not_found`; 405 `method_not_allowed`; 413 `payload_too_large`; 426 `client_too_old`; 429 `quota_exceeded` (scope, reset_at) или `upstream_rate_limited` (retry_after); 502 `upstream_error`; 503 `kill_switch`, `stratz_disabled`.
