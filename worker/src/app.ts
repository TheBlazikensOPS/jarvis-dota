import { loadConfig, parseSemver, semverLess, type Config } from "./config";
import { nextUtcMidnight, utcDay, type Category, type Limiter } from "./limits";
import { GROQ_STT_URL, buildChatBody, chatUrl, findModel, parseRetryAfter } from "./providers";
import { cacheKey, fetchStratz, validateParams } from "./stratz";

export interface EnvLike {
  GROQ_API_KEY?: string;
  GEMINI_API_KEY?: string;
  STRATZ_TOKEN?: string;
  CONFIG_JSON?: string;
}

export interface CacheValue {
  data: Record<string, unknown>;
  fetched_at: number;
}

export interface ResponseCache {
  get(key: string): Promise<CacheValue | null>;
  put(key: string, value: CacheValue, ttlSec: number): Promise<void>;
}

export interface Deps {
  limiter: Limiter;
  cache: ResponseCache;
  fetch: typeof fetch;
  now: () => number; // epoch seconds
}

const UUID4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

const ROUTES: Record<string, string> = {
  "/health": "GET",
  "/v1/config": "GET",
  "/v1/chat": "POST",
  "/v1/stt": "POST",
  "/v1/meta/stratz": "POST",
};

function json(status: number, body: unknown, extra: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
      ...extra,
    },
  });
}

function err(status: number, code: string, extra: Record<string, unknown> = {}, headers: Record<string, string> = {}) {
  return json(status, { ok: false, code, ...extra }, headers);
}

function log(evt: Record<string, unknown>): void {
  // Only counters and codes. Never bodies, audio, headers or secrets.
  console.log(JSON.stringify(evt));
}

function redact(text: string, env: EnvLike): string {
  let t = text;
  for (const raw of [env.GROQ_API_KEY, env.GEMINI_API_KEY, env.STRATZ_TOKEN]) {
    const s = raw?.trim().replace(/^Bearer\s+/i, "");
    if (s) t = t.split(s).join("[redacted]");
  }
  return t;
}

const LOG_CODES = new Set([
  "forbidden", "not_found", "method_not_allowed", "bad_request", "client_too_old", "kill_switch",
  "quota_exceeded", "payload_too_large", "model_not_allowed", "upstream_error", "upstream_rate_limited",
  "stratz_disabled", "query_not_allowed",
]);

export async function handle(req: Request, env: EnvLike, deps: Deps): Promise<Response> {
  const url = new URL(req.url);
  const route = url.pathname;
  const res = await dispatch(req, env, deps, url);
  let code: string | undefined;
  if (res.status >= 400) {
    try {
      const value = ((await res.clone().json()) as { code?: unknown }).code;
      code = typeof value === "string" && LOG_CODES.has(value) ? value : "upstream_error";
    } catch {
      /* ignore */
    }
  }
  log({ evt: "req", route: route in ROUTES ? route : "other", status: res.status, code });
  return res;
}

async function dispatch(req: Request, env: EnvLike, deps: Deps, url: URL): Promise<Response> {
  if (req.headers.has("origin")) return err(403, "forbidden");
  const route = url.pathname;
  const method = ROUTES[route];
  if (!method) return err(404, "not_found");
  if (req.method !== method) return err(405, "method_not_allowed", {}, { allow: method });

  const { config: cfg, valid } = loadConfig(env.CONFIG_JSON);
  if (!valid) log({ evt: "config_invalid" });
  const now = deps.now();

  if (route === "/health") return json(200, { ok: true });
  if (route === "/v1/config") {
    return json(200, {
      ok: true,
      min_client_version: cfg.min_client_version,
      models: cfg.models.map((m) => ({ name: m.name, provider: m.provider })),
      stt_model: cfg.stt_model,
      limits: cfg.limits,
      flags: cfg.flags,
      server_time: now,
    });
  }

  // Protected routes
  const install = req.headers.get("x-jarvis-install") ?? "";
  const version = req.headers.get("x-jarvis-version") ?? "";
  if (!UUID4.test(install)) return err(400, "bad_request", { detail: "install_id" });
  const ver = parseSemver(version);
  if (!ver) return err(400, "bad_request", { detail: "version" });
  const min = parseSemver(cfg.min_client_version)!;
  if (semverLess(ver, min)) return err(426, "client_too_old", { min_client_version: cfg.min_client_version });
  if (cfg.flags.kill_switch) return err(503, "kill_switch");

  const ip = req.headers.get("cf-connecting-ip") ?? "unknown";
  const ctx: Ctx = { req, env, deps, cfg, install: install.toLowerCase(), ip, now };
  if (route === "/v1/chat") return chat(ctx);
  if (route === "/v1/stt") return stt(ctx);
  return stratz(ctx);
}

interface Ctx {
  req: Request;
  env: EnvLike;
  deps: Deps;
  cfg: Config;
  install: string;
  ip: string;
  now: number;
  refundFn?: () => Promise<void>;
}

async function refund(c: Ctx): Promise<void> {
  const fn = c.refundFn;
  c.refundFn = undefined;
  if (!fn) return;
  try {
    await fn();
  } catch {
    /* a failed refund must not break the response */
  }
}

async function quota(c: Ctx, category: Category): Promise<Response | null> {
  const perInstall = c.cfg.limits[`${category}_per_install_day` as const];
  const req = {
    day: utcDay(c.now),
    category,
    installId: c.install,
    ip: c.ip,
    perInstall,
    perIp: c.cfg.limits[`${category}_per_ip_day` as const],
    global: c.cfg.limits[`${category}_global_per_day` as const],
  };
  const r = await c.deps.limiter.consume(req);
  if (r.ok) {
    c.refundFn = () => c.deps.limiter.refund(req);
    return null;
  }
  return err(429, "quota_exceeded", { scope: r.scope, reset_at: nextUtcMidnight(c.now) });
}

async function readBody(req: Request, max: number): Promise<ArrayBuffer | null> {
  const cl = req.headers.get("content-length");
  if (cl !== null && Number(cl) > max) return null;
  const buf = await req.arrayBuffer();
  return buf.byteLength > max ? null : buf;
}

async function chat(c: Ctx): Promise<Response> {
  const buf = await readBody(c.req, c.cfg.chat_max_body_bytes);
  if (!buf) return err(413, "payload_too_large");
  let body: unknown;
  try {
    body = JSON.parse(new TextDecoder().decode(buf));
  } catch {
    return err(400, "bad_request", { detail: "json" });
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) return err(400, "bad_request", { detail: "json" });
  const b = body as Record<string, unknown>;
  const model = findModel(c.cfg, b.model);
  if (!model) return err(400, "model_not_allowed");
  const built = buildChatBody(c.cfg, model, b);
  if (!built.ok) return err(400, "bad_request", { detail: built.error });
  const key = model.provider === "groq" ? c.env.GROQ_API_KEY : c.env.GEMINI_API_KEY;
  if (!key) return err(502, "upstream_error");

  const q = await quota(c, "chat");
  if (q) return q;

  let up: Response;
  try {
    up = await c.deps.fetch(chatUrl(model), {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${key}` },
      body: JSON.stringify(built.body),
    });
  } catch {
    await refund(c);
    return err(502, "upstream_error");
  }
  if (up.status === 429) {
    await refund(c);
    const ra = parseRetryAfter(up.headers.get("retry-after"));
    return err(429, "upstream_rate_limited", { retry_after: ra }, { "retry-after": String(ra) });
  }
  if (up.status >= 500) await refund(c);
  const text = redact(await up.text(), c.env);
  return new Response(text, {
    status: up.status,
    headers: {
      "content-type": up.headers.get("content-type") ?? "application/json",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
    },
  });
}

async function stt(c: Ctx): Promise<Response> {
  const max = c.cfg.stt_max_bytes;
  const cl = c.req.headers.get("content-length");
  if (cl !== null && Number(cl) > max + 65536) return err(413, "payload_too_large");
  const ct = c.req.headers.get("content-type") ?? "";
  if (!ct.toLowerCase().startsWith("multipart/form-data")) return err(400, "bad_request", { detail: "content_type" });
  let form: FormData;
  try {
    form = await c.req.formData();
  } catch {
    return err(400, "bad_request", { detail: "multipart" });
  }
  const file = form.get("file");
  if (!file || typeof file === "string") return err(400, "bad_request", { detail: "file" });
  if (file.size > max) return err(413, "payload_too_large");
  if (file.size === 0) return err(400, "bad_request", { detail: "file" });
  const langRaw = form.get("lang");
  const lang = langRaw === null ? "ru" : langRaw;
  if (lang !== "ru" && lang !== "en") return err(400, "bad_request", { detail: "lang" });
  const promptRaw = form.get("prompt");
  const prompt = typeof promptRaw === "string" ? promptRaw.slice(0, 600) : "";
  if (!c.env.GROQ_API_KEY) return err(502, "upstream_error");

  const q = await quota(c, "stt");
  if (q) return q;

  const out = new FormData();
  out.append("file", file, "audio.wav");
  out.append("model", c.cfg.stt_model);
  out.append("response_format", "json");
  out.append("temperature", "0");
  out.append("language", lang);
  if (prompt) out.append("prompt", prompt);
  let up: Response;
  try {
    up = await c.deps.fetch(GROQ_STT_URL, {
      method: "POST",
      headers: { authorization: `Bearer ${c.env.GROQ_API_KEY}` },
      body: out,
    });
  } catch {
    await refund(c);
    return err(502, "upstream_error");
  }
  if (up.status === 429) {
    await refund(c);
    const ra = parseRetryAfter(up.headers.get("retry-after"));
    return err(429, "upstream_rate_limited", { retry_after: ra }, { "retry-after": String(ra) });
  }
  if (up.status >= 500) await refund(c);
  if (!up.ok) return err(502, "upstream_error");
  try {
    const j = (await up.json()) as { text?: unknown };
    return json(200, { text: typeof j.text === "string" ? redact(j.text, c.env) : "" });
  } catch {
    return err(502, "upstream_error");
  }
}

async function stratz(c: Ctx): Promise<Response> {
  if (!c.cfg.flags.stratz) return err(503, "stratz_disabled");
  const buf = await readBody(c.req, 8192);
  if (!buf) return err(413, "payload_too_large");
  let body: unknown;
  try {
    body = JSON.parse(new TextDecoder().decode(buf));
  } catch {
    return err(400, "bad_request", { detail: "json" });
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) return err(400, "bad_request", { detail: "json" });
  const b = body as Record<string, unknown>;
  const keys = Object.keys(b).filter((k) => k !== "query" && k !== "params");
  if (typeof b.query !== "string" || keys.length) return err(400, "bad_request", { detail: "body" });
  const v = validateParams(b.query, b.params);
  if (!v.ok) return err(400, v.error === "unknown_query" ? "query_not_allowed" : "bad_request", { detail: v.error });
  if (!c.env.STRATZ_TOKEN) return err(502, "upstream_error");

  const q = await quota(c, "stratz");
  if (q) return q;

  const key = cacheKey(v.name, v.params);
  try {
    const hit = await c.deps.cache.get(key);
    if (hit) return json(200, { ok: true, data: hit.data, cached: true, fetched_at: hit.fetched_at });
  } catch {
    /* cache failure is not fatal */
  }
  let data: Record<string, unknown>;
  try {
    data = await fetchStratz(c.deps.fetch, c.env.STRATZ_TOKEN, v.name, v.params);
  } catch (e) {
    const m = e instanceof Error ? e.message : "unknown";
    log({ evt: "stratz_err", query: v.name, reason: /^stratz_(http_\d{3}|graphql_error)$/.test(m) ? m : "unknown" });
    if (!/^stratz_http_(?!429)[1-4]\d\d$/.test(m)) await refund(c);
    return err(502, "upstream_error");
  }
  const fetched_at = c.now;
  try {
    await c.deps.cache.put(key, { data, fetched_at }, c.cfg.stratz_cache_ttl_s);
  } catch {
    /* ignore */
  }
  return json(200, { ok: true, data, cached: false, fetched_at });
}

/** In-memory cache for tests. */
export class MemoryCache implements ResponseCache {
  store = new Map<string, CacheValue>();
  async get(key: string) {
    return this.store.get(key) ?? null;
  }
  async put(key: string, value: CacheValue) {
    this.store.set(key, value);
  }
}
