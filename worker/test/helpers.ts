import { MemoryCache, handle, type Deps, type EnvLike } from "../src/app";
import { MemoryLimiter, type Limiter } from "../src/limits";

export const INSTALL = "123e4567-e89b-42d3-a456-426614174000";
export const SECRETS = {
  GROQ_API_KEY: "gsk_SECRET_GROQ_0123456789",
  GEMINI_API_KEY: "AIza_SECRET_GEMINI_0123456789",
  STRATZ_TOKEN: "eyJ_SECRET_STRATZ_0123456789",
};

export function uuid(n: number): string {
  return `123e4567-e89b-42d3-a456-${String(n).padStart(12, "0")}`;
}

export interface Harness {
  call: (path: string, init?: RequestInit & { headers?: Record<string, string> }, env?: EnvLike) => Promise<Response>;
  fetchMock: ReturnType<typeof makeFetch>;
  cache: MemoryCache;
  limiter: Limiter;
  clock: { t: number };
}

export function makeFetch(impl?: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: { url: string; init: RequestInit }[] = [];
  const fn = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init: init ?? {} });
    if (impl) return impl(url, init ?? {});
    return new Response(JSON.stringify({ ok: 1 }), { status: 200, headers: { "content-type": "application/json" } });
  }) as typeof fetch & { calls: typeof calls };
  fn.calls = calls;
  return fn;
}

export function harness(opts: { fetchImpl?: Parameters<typeof makeFetch>[0]; config?: unknown } = {}): Harness {
  const fetchMock = makeFetch(opts.fetchImpl);
  const cache = new MemoryCache();
  const limiter = new MemoryLimiter();
  const clock = { t: 1_800_000_000 };
  const deps: Deps = { limiter, cache, fetch: fetchMock, now: () => clock.t };
  const baseEnv: EnvLike = { ...SECRETS, CONFIG_JSON: opts.config ? JSON.stringify(opts.config) : undefined };
  return {
    fetchMock,
    cache,
    limiter,
    clock,
    call: (path, init = {}, env) => {
      const headers: Record<string, string> = {
        "x-jarvis-install": INSTALL,
        "x-jarvis-version": "1.0.0",
        "cf-connecting-ip": "1.2.3.4",
        ...(init.headers ?? {}),
      };
      return handle(new Request("https://w.example" + path, { ...init, headers }), env ?? baseEnv, deps);
    },
  };
}

export function post(path: string, body: unknown, h: Harness, headers: Record<string, string> = {}) {
  return h.call(path, { method: "POST", body: JSON.stringify(body), headers: { "content-type": "application/json", ...headers } });
}

export function wavForm(bytes = 1000, extra: Record<string, string> = {}): FormData {
  const f = new FormData();
  f.append("file", new File([new Uint8Array(bytes)], "a.wav", { type: "audio/wav" }));
  for (const [k, v] of Object.entries(extra)) f.append(k, v);
  return f;
}
