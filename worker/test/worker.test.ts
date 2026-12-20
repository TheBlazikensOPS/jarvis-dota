import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryLimiter, consumeCore, refundCore, nextUtcMidnight } from "../src/limits";
import { loadConfig } from "../src/config";
import { UNVERIFIED_STRATZ_SCHEMA, normalize, validateParams } from "../src/stratz";
import raw from "./fixtures/stratz_raw.json";
import { INSTALL, SECRETS, harness, post, uuid, wavForm } from "./helpers";

const okChat = () =>
  new Response(JSON.stringify({ choices: [{ message: { content: "hi" } }] }), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
const chatBody = { model: "gpt-oss-120b", messages: [{ role: "user", content: "hi" }] };

afterEach(() => vi.restoreAllMocks());

describe("basic routes", () => {
  it("health and config", async () => {
    const h = harness();
    const r = await h.call("/health");
    expect(r.status).toBe(200);
    expect(await r.json()).toEqual({ ok: true });
    const c = (await (await h.call("/v1/config")).json()) as any;
    expect(c.ok).toBe(true);
    expect(c.min_client_version).toBe("1.0.0");
    expect(c.models[0]).toEqual({ name: "gemini-flash", provider: "gemini" });
    expect(c.models.every((m: any) => Object.keys(m).join() === "name,provider")).toBe(true);
    expect(c.stt_model).toBe("whisper-large-v3-turbo");
    expect(c.limits).toMatchObject({
      stt_per_install_day: 40,
      stt_per_ip_day: 60,
      stt_global_per_day: 1800,
      chat_global_per_day: 1200,
      stratz_global_per_day: 2000,
    });
    expect(c.limits.global_per_day).toBeUndefined();
    expect(c.flags).toEqual({ stratz: true, kill_switch: false });
    expect(c.server_time).toBe(1_800_000_000);
    expect(JSON.stringify(c)).not.toContain("gemini-3-flash-preview");
  });
  it("404 and 405", async () => {
    const h = harness();
    expect((await h.call("/nope")).status).toBe(404);
    expect((await h.call("/v1/chat")).status).toBe(405);
    expect((await h.call("/health", { method: "POST" })).status).toBe(405);
  });
  it("Origin is rejected and no CORS headers are sent", async () => {
    const h = harness();
    const r = await h.call("/health", { headers: { origin: "https://evil.example" } });
    expect(r.status).toBe(403);
    const ok = await h.call("/health");
    expect([...ok.headers.keys()].some((k) => k.startsWith("access-control"))).toBe(false);
  });
  it("bad config JSON falls back to defaults", () => {
    expect(loadConfig("{oops").valid).toBe(false);
    expect(loadConfig("{oops").config.models.length).toBe(5);
  });
});

describe("headers and versions", () => {
  it("missing or invalid install id / version gives 400", async () => {
    const h = harness();
    for (const hd of [{ "x-jarvis-install": "nope" }, { "x-jarvis-version": "abc" }] as Record<string, string>[]) {
      const r = await post("/v1/chat", chatBody, h, hd);
      expect(r.status).toBe(400);
      expect(((await r.json()) as any).code).toBe("bad_request");
    }
    const r = await h.call("/v1/chat", { method: "POST", body: "{}", headers: { "x-jarvis-install": "" } });
    expect(r.status).toBe(400);
  });
  it("client_too_old gives 426", async () => {
    const h = harness();
    const r = await post("/v1/chat", chatBody, h, { "x-jarvis-version": "0.9.9" });
    expect(r.status).toBe(426);
    expect(((await r.json()) as any).code).toBe("client_too_old");
    const cfg = await h.call("/v1/config", { headers: { "x-jarvis-version": "0.1.0" } });
    expect(cfg.status).toBe(200);
  });
});

describe("kill switch", () => {
  it("503 on protected routes, health still works", async () => {
    const h = harness({ config: { flags: { kill_switch: true } } });
    const r = await post("/v1/chat", chatBody, h);
    expect(r.status).toBe(503);
    expect(((await r.json()) as any).code).toBe("kill_switch");
    expect((await h.call("/health")).status).toBe(200);
    expect(h.fetchMock.calls.length).toBe(0);
  });
});

describe("chat", () => {
  it("whitelists models and maps to provider and id", async () => {
    const h = harness({ fetchImpl: okChat });
    expect(((await (await post("/v1/chat", { ...chatBody, model: "gpt-4" }, h)).json()) as any).code).toBe("model_not_allowed");
    expect((await post("/v1/chat", { ...chatBody, model: "openai/gpt-oss-120b" }, h)).status).toBe(400);

    let r = await post("/v1/chat", chatBody, h);
    expect(r.status).toBe(200);
    let call = h.fetchMock.calls[0];
    expect(call.url).toBe("https://api.groq.com/openai/v1/chat/completions");
    let sent = JSON.parse(call.init.body as string);
    expect(sent.model).toBe("openai/gpt-oss-120b");
    expect((call.init.headers as any).authorization).toBe("Bearer " + SECRETS.GROQ_API_KEY);

    r = await post("/v1/chat", { ...chatBody, model: "gemini-flash" }, h);
    call = h.fetchMock.calls[1];
    expect(call.url).toBe("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions");
    sent = JSON.parse(call.init.body as string);
    expect(sent.model).toBe("gemini-3-flash-preview");
    expect((call.init.headers as any).authorization).toBe("Bearer " + SECRETS.GEMINI_API_KEY);
  });
  it("caps max_tokens, strips unknown fields, rejects stream", async () => {
    const h = harness({ fetchImpl: okChat });
    await post("/v1/chat", { ...chatBody, max_tokens: 99999, tools: [1], temperature: 0.2, reasoning_effort: "low" }, h);
    const sent = JSON.parse(h.fetchMock.calls[0].init.body as string);
    expect(sent.max_tokens).toBe(1200);
    expect(sent.tools).toBeUndefined();
    expect(sent.temperature).toBe(0.2);
    expect(sent.reasoning_effort).toBe("low");
    expect((await post("/v1/chat", { ...chatBody, stream: true }, h)).status).toBe(400);
  });
  it("upstream 429 is mapped with retry-after", async () => {
    const h = harness({ fetchImpl: () => new Response("slow down", { status: 429, headers: { "retry-after": "7" } }) });
    const r = await post("/v1/chat", chatBody, h);
    expect(r.status).toBe(429);
    expect(r.headers.get("retry-after")).toBe("7");
    expect(await r.json()).toEqual({ ok: false, code: "upstream_rate_limited", retry_after: 7 });
  });
  it("passes upstream errors through as is", async () => {
    const h = harness({ fetchImpl: () => new Response('{"error":"bad"}', { status: 400, headers: { "content-type": "application/json" } }) });
    const r = await post("/v1/chat", chatBody, h);
    expect(r.status).toBe(400);
    expect(await r.text()).toBe('{"error":"bad"}');
  });
  it("rejects oversized body", async () => {
    const h = harness({ fetchImpl: okChat });
    const big = { ...chatBody, messages: [{ role: "user", content: "x".repeat(300_000) }] };
    const r = await post("/v1/chat", big, h);
    expect(r.status).toBe(413);
    expect(h.fetchMock.calls.length).toBe(0);
  });
  it("redacts a key echoed by upstream", async () => {
    const h = harness({ fetchImpl: () => new Response(`bad key ${SECRETS.GROQ_API_KEY}`, { status: 401 }) });
    const r = await post("/v1/chat", chatBody, h);
    expect(await r.text()).not.toContain(SECRETS.GROQ_API_KEY);
  });
});

describe("stt", () => {
  const sttCall = (h: ReturnType<typeof harness>, form: FormData, headers: Record<string, string> = {}) =>
    h.call("/v1/stt", { method: "POST", body: form, headers });
  const okStt = () => new Response(JSON.stringify({ text: "привет" }), { status: 200 });

  it("removes credentials echoed in successful transcripts", async () => {
    const h = harness({ fetchImpl: () => new Response(JSON.stringify({ text: SECRETS.GROQ_API_KEY })) });
    const response = await sttCall(h, wavForm());
    expect(await response.json()).toEqual({ text: "[redacted]" });
  });

  it("transcribes and sends the right fields", async () => {
    const h = harness({ fetchImpl: okStt });
    const r = await sttCall(h, wavForm(2000, { lang: "en", prompt: "p".repeat(900) }));
    expect(r.status).toBe(200);
    expect(await r.json()).toEqual({ text: "привет" });
    const c = h.fetchMock.calls[0];
    expect(c.url).toBe("https://api.groq.com/openai/v1/audio/transcriptions");
    const f = c.init.body as FormData;
    expect(f.get("model")).toBe("whisper-large-v3-turbo");
    expect(f.get("response_format")).toBe("json");
    expect(f.get("temperature")).toBe("0");
    expect(f.get("language")).toBe("en");
    expect((f.get("prompt") as string).length).toBe(600);
  });
  it("defaults lang to ru, rejects bad lang", async () => {
    const h = harness({ fetchImpl: okStt });
    await sttCall(h, wavForm());
    expect((h.fetchMock.calls[0].init.body as FormData).get("language")).toBe("ru");
    expect((await sttCall(h, wavForm(1000, { lang: "de" }))).status).toBe(400);
  });
  it("413 for files over the limit", async () => {
    const h = harness({ fetchImpl: okStt });
    const r = await sttCall(h, wavForm(1_048_577));
    expect(r.status).toBe(413);
    expect(((await r.json()) as any).code).toBe("payload_too_large");
    expect(h.fetchMock.calls.length).toBe(0);
  });
  it("400 without file", async () => {
    const h = harness({ fetchImpl: okStt });
    const f = new FormData();
    f.append("lang", "ru");
    expect((await sttCall(h, f)).status).toBe(400);
  });
});

describe("limits", () => {
  const cfg = { limits: { chat_per_install_day: 2, stt_per_install_day: 1, stratz_per_install_day: 1 } };

  it("install scope 429 with reset_at", async () => {
    const h = harness({ fetchImpl: okChat, config: cfg });
    expect((await post("/v1/chat", chatBody, h)).status).toBe(200);
    expect((await post("/v1/chat", chatBody, h)).status).toBe(200);
    const r = await post("/v1/chat", chatBody, h);
    expect(r.status).toBe(429);
    expect(await r.json()).toEqual({ ok: false, code: "quota_exceeded", scope: "install", reset_at: nextUtcMidnight(h.clock.t) });
    expect(h.fetchMock.calls.length).toBe(2);
  });
  it("counters are separate per category and reset next day", async () => {
    const h = harness({ fetchImpl: okChat, config: cfg });
    await post("/v1/chat", chatBody, h);
    await post("/v1/chat", chatBody, h);
    expect((await post("/v1/chat", chatBody, h)).status).toBe(429);
    const s = await h.call("/v1/stt", { method: "POST", body: wavForm() });
    expect(s.status).not.toBe(429);
    h.clock.t += 86400;
    expect((await post("/v1/chat", chatBody, h)).status).toBe(200);
  });
  it("stt and stratz quota exhaustion", async () => {
    const h = harness({ config: cfg, fetchImpl: (u) => (u.includes("stratz") ? new Response(JSON.stringify(raw.patch_info)) : new Response('{"text":"x"}')) });
    await h.call("/v1/stt", { method: "POST", body: wavForm() });
    const r = await h.call("/v1/stt", { method: "POST", body: wavForm() });
    expect(r.status).toBe(429);
    expect(((await r.json()) as any).scope).toBe("install");
    expect((await post("/v1/meta/stratz", { query: "patch_info" }, h)).status).toBe(200);
    const r2 = await post("/v1/meta/stratz", { query: "patch_info" }, h);
    expect(r2.status).toBe(429);
    expect(((await r2.json()) as any).scope).toBe("install");
  });
  it("many install ids from one IP hit the IP limit", async () => {
    const h = harness({ fetchImpl: okChat, config: { limits: { ...cfg.limits, chat_per_ip_day: 6 } } });
    let ok = 0;
    let last: any;
    for (let i = 1; i <= 10; i++) {
      const r = await post("/v1/chat", chatBody, h, { "x-jarvis-install": uuid(i) });
      if (r.status === 200) ok++;
      else last = await r.json();
    }
    expect(ok).toBe(6);
    expect(last.scope).toBe("ip");
    // another IP is not affected
    const r = await post("/v1/chat", chatBody, h, { "x-jarvis-install": uuid(99), "cf-connecting-ip": "9.9.9.9" });
    expect(r.status).toBe(200);
  });
  it("global cap", async () => {
    const h = harness({ fetchImpl: okChat, config: { limits: { chat_global_per_day: 3, chat_per_install_day: 100, chat_per_ip_day: 100 } } });
    let last: any;
    for (let i = 1; i <= 5; i++) {
      const r = await post("/v1/chat", chatBody, h, { "x-jarvis-install": uuid(i), "cf-connecting-ip": `5.5.5.${i}` });
      if (r.status === 429) last = await r.json();
    }
    expect(last.scope).toBe("global");
  });
  it("global counters are separate per category", async () => {
    const h = harness({
      fetchImpl: (u) => (u.includes("stratz") ? new Response(JSON.stringify(raw.patch_info)) : new Response('{"text":"x"}')),
      config: { limits: { stt_global_per_day: 1, chat_global_per_day: 100, stt_per_install_day: 100, stt_per_ip_day: 100 } },
    });
    expect((await h.call("/v1/stt", { method: "POST", body: wavForm() })).status).toBe(200);
    const r = await h.call("/v1/stt", { method: "POST", body: wavForm(), headers: { "x-jarvis-install": uuid(7) } });
    expect(r.status).toBe(429);
    expect(((await r.json()) as any).scope).toBe("global");
    expect((await post("/v1/meta/stratz", { query: "patch_info" }, h)).status).toBe(200);
  });
  it("rejected requests do not consume quota (core)", async () => {
    const l = new MemoryLimiter();
    const base = { day: "d", category: "chat" as const, installId: "a", ip: "i", perInstall: 1, perIp: 5, global: 5 };
    expect((await l.consume(base)).ok).toBe(true);
    expect((await l.consume({ ...base, installId: "b" })).ok).toBe(true);
    const store = new Map<string, number>();
    const s = { get: (k: string) => store.get(k) ?? 0, set: (k: string, v: number) => void store.set(k, v) };
    consumeCore(s, base);
    consumeCore(s, base);
    expect(store.get("chat:g")).toBe(1);
    expect(store.get("stt:g")).toBeUndefined();
  });
  it("invalid requests do not burn quota", async () => {
    const h = harness({ fetchImpl: okChat, config: cfg });
    for (let i = 0; i < 5; i++) await post("/v1/chat", { ...chatBody, model: "bad" }, h);
    expect((await post("/v1/chat", chatBody, h)).status).toBe(200);
  });
});

describe("refund on upstream failure", () => {
  const cfg = { limits: { chat_per_install_day: 3, stt_per_install_day: 3, stratz_per_install_day: 3 } };
  const failures: Record<string, () => Response> = {
    "429": () => new Response("{}", { status: 429, headers: { "retry-after": "1" } }),
    "500": () => new Response("{}", { status: 500 }),
    "503": () => new Response("{}", { status: 503 }),
  };
  for (const [name, mk] of Object.entries(failures)) {
    it(`chat: five ${name} responses never hit quota_exceeded`, async () => {
      const h = harness({ fetchImpl: mk, config: cfg });
      for (let i = 0; i < 5; i++) {
        const r = await post("/v1/chat", chatBody, h);
        const j = (await r.json()) as any;
        expect(j.code).not.toBe("quota_exceeded");
      }
    });
    it(`stt: five ${name} responses never hit quota_exceeded`, async () => {
      const h = harness({ fetchImpl: mk, config: cfg });
      for (let i = 0; i < 5; i++) {
        const j = (await (await h.call("/v1/stt", { method: "POST", body: wavForm() })).json()) as any;
        expect(j.code).not.toBe("quota_exceeded");
      }
    });
  }
  it("chat and stt: thrown fetch refunds", async () => {
    const h = harness({ fetchImpl: () => { throw new Error("net"); }, config: cfg });
    for (let i = 0; i < 5; i++) {
      expect(((await (await post("/v1/chat", chatBody, h)).json()) as any).code).toBe("upstream_error");
      expect(((await (await h.call("/v1/stt", { method: "POST", body: wavForm() })).json()) as any).code).toBe("upstream_error");
    }
  });
  it("stratz: failing upstream refunds", async () => {
    const h = harness({ fetchImpl: () => new Response("{}", { status: 500 }), config: cfg });
    for (let i = 0; i < 5; i++) {
      expect(((await (await post("/v1/meta/stratz", { query: "patch_info" }, h)).json()) as any).code).toBe("upstream_error");
    }
  });
  it("successful responses still spend quota", async () => {
    const h = harness({ fetchImpl: okChat, config: cfg });
    for (let i = 0; i < 3; i++) expect((await post("/v1/chat", chatBody, h)).status).toBe(200);
    expect((await post("/v1/chat", chatBody, h)).status).toBe(429);
  });
  it("a failure frees a unit for a later success", async () => {
    let fail = true;
    const h = harness({ fetchImpl: () => (fail ? new Response("{}", { status: 500 }) : okChat()), config: { limits: { chat_per_install_day: 1 } } });
    await post("/v1/chat", chatBody, h);
    fail = false;
    expect((await post("/v1/chat", chatBody, h)).status).toBe(200);
    expect((await post("/v1/chat", chatBody, h)).status).toBe(429);
  });
  it("refundCore never goes below zero", () => {
    const store = new Map<string, number>();
    const s = { get: (k: string) => store.get(k) ?? 0, set: (k: string, v: number) => void store.set(k, v) };
    const base = { day: "d", category: "chat" as const, installId: "a", ip: "i", perInstall: 1, perIp: 1, global: 1 };
    refundCore(s, base);
    expect([...store.values()].every((v) => v === 0)).toBe(true);
    consumeCore(s, base);
    refundCore(s, base);
    expect(store.get("chat:g")).toBe(0);
  });
});

describe("stratz", () => {
  const stratzFetch = (key: keyof typeof raw) => () => new Response(JSON.stringify((raw as any)[key]), { status: 200 });

  it("whitelists queries and params", async () => {
    const h = harness({ fetchImpl: stratzFetch("hero_winrates") });
    const bad: unknown[] = [
      { query: "{ me { id } }" },
      { query: "hero_winrates", params: { position: 0 } },
      { query: "hero_winrates", params: { position: 6 } },
      { query: "hero_winrates", params: { position: 1, bracket: "HERALD" } },
      { query: "hero_winrates", params: { position: 1, days: 31 } },
      { query: "hero_winrates", params: { position: "1" } },
      { query: "hero_winrates", params: { position: 1, extra: 1 } },
      { query: "counters", params: { position: 1 } },
      { query: "counters", params: { hero_id: 1.5, position: 1 } },
      { query: "patch_info", params: { x: 1 } },
      { query: "patch_info", raw: "x" },
    ];
    for (const b of bad) expect((await post("/v1/meta/stratz", b, h)).status).toBe(400);
    expect(h.fetchMock.calls.length).toBe(0);
    expect(((await (await post("/v1/meta/stratz", bad[0], h)).json()) as any).code).toBe("query_not_allowed");
  });
  it("sends token and STRATZ_API user agent", async () => {
    const h = harness({ fetchImpl: stratzFetch("hero_winrates") });
    await post("/v1/meta/stratz", { query: "hero_winrates", params: { position: 1 } }, h);
    const c = h.fetchMock.calls[0];
    expect(c.url).toBe("https://api.stratz.com/graphql");
    expect((c.init.headers as any).authorization).toBe("Bearer " + SECRETS.STRATZ_TOKEN);
    expect((c.init.headers as any)["user-agent"]).toBe("STRATZ_API");
  });
  it("caches the second call", async () => {
    const h = harness({ fetchImpl: stratzFetch("hero_winrates") });
    const b = { query: "hero_winrates", params: { position: 1, bracket: "ALL", days: 7 } };
    const r1 = (await (await post("/v1/meta/stratz", b, h)).json()) as any;
    expect(r1.cached).toBe(false);
    h.clock.t += 100;
    // equivalent params with defaults, different key order
    const r2 = (await (await post("/v1/meta/stratz", { query: "hero_winrates", params: { days: 7, position: 1 } }, h)).json()) as any;
    expect(r2.cached).toBe(true);
    expect(r2.fetched_at).toBe(r1.fetched_at);
    expect(r2.data).toEqual(r1.data);
    expect(h.fetchMock.calls.length).toBe(1);
    await post("/v1/meta/stratz", { query: "hero_winrates", params: { position: 2 } }, h);
    expect(h.fetchMock.calls.length).toBe(2);
  });
  it("upstream error gives 502", async () => {
    const h = harness({ fetchImpl: () => new Response("boom", { status: 500 }) });
    const r = await post("/v1/meta/stratz", { query: "patch_info" }, h);
    expect(r.status).toBe(502);
    expect(await r.json()).toEqual({ ok: false, code: "upstream_error" });
    const h2 = harness({ fetchImpl: () => new Response(JSON.stringify({ errors: [{ message: "x" }] })) });
    expect((await post("/v1/meta/stratz", { query: "patch_info" }, h2)).status).toBe(502);
  });
  it("stratz flag off", async () => {
    const h = harness({ config: { flags: { stratz: false } } });
    expect((await post("/v1/meta/stratz", { query: "patch_info" }, h)).status).toBe(503);
  });
  it("normalizes recorded fixtures", () => {
    expect(UNVERIFIED_STRATZ_SCHEMA).toBe(true);
    expect(normalize("hero_winrates", raw.hero_winrates.data, {})).toEqual({
      heroes: [
        { hero_id: 1, matches: 200, wins: 100, winrate: 0.5 },
        { hero_id: 2, matches: 50, wins: 20, winrate: 0.4 },
      ],
    });
    expect(normalize("counters", raw.counters.data, { hero_id: 5 })).toEqual({
      vs: [
        { hero_id: 11, matches: 400, winrate: 0.6 },
        { hero_id: 10, matches: 200, winrate: 0.45 },
      ],
    });
    expect(normalize("synergies", raw.counters.data, { hero_id: 5 })).toEqual({
      with: [{ hero_id: 12, matches: 10, winrate: 0.5 }],
    });
    expect(normalize("item_build", raw.item_build.data, { hero_id: 5 })).toEqual({
      items: [
        { item_id: 44, phase: "start", matches: 800, pickrate: 0.8 },
        { item_id: 63, phase: "early", matches: 400, pickrate: 0.4 },
        { item_id: 116, phase: "mid", matches: 400, pickrate: 0.4 },
        { item_id: 135, phase: "late", matches: 200, pickrate: 0.2 },
      ].sort((a, b) => b.matches - a.matches || a.item_id - b.item_id),
    });
    expect(normalize("patch_info", raw.patch_info.data, {})).toEqual({ patch: "7.39", patch_id: 172 });
  });
  it("end to end response shape", async () => {
    const h = harness({ fetchImpl: stratzFetch("patch_info") });
    const r = (await (await post("/v1/meta/stratz", { query: "patch_info" }, h)).json()) as any;
    expect(r).toEqual({ ok: true, data: { patch: "7.39", patch_id: 172 }, cached: false, fetched_at: 1_800_000_000 });
  });
  it("validateParams applies defaults", () => {
    expect(validateParams("hero_winrates", { position: 3 })).toEqual({
      ok: true,
      name: "hero_winrates",
      params: { position: 3, days: 7, bracket: "ALL" },
    });
  });
});

describe("secrets and privacy", () => {
  it("secrets never appear in responses or logs", async () => {
    const logs: string[] = [];
    vi.spyOn(console, "log").mockImplementation((...a) => void logs.push(a.join(" ")));
    vi.spyOn(console, "error").mockImplementation((...a) => void logs.push(a.join(" ")));
    vi.spyOn(console, "warn").mockImplementation((...a) => void logs.push(a.join(" ")));
    const h = harness({
      fetchImpl: (u) => new Response(`${u} echo ${Object.values(SECRETS).join(" ")}`, { status: 500 }),
    });
    const outputs: string[] = [];
    const rs = [
      await h.call("/health"),
      await h.call("/v1/config"),
      await post("/v1/chat", chatBody, h),
      await post("/v1/chat", { ...chatBody, model: "gemini-flash" }, h),
      await h.call("/v1/stt", { method: "POST", body: wavForm() }),
      await post("/v1/meta/stratz", { query: "patch_info" }, h),
      await post("/v1/chat", { ...chatBody, model: "x" }, h),
      await h.call("/nope"),
    ];
    for (const r of rs) {
      outputs.push(await r.text());
      outputs.push([...r.headers.entries()].join(";"));
    }
    const all = outputs.join("\n") + "\n" + logs.join("\n");
    for (const s of Object.values(SECRETS)) expect(all).not.toContain(s);
    expect(logs.join("")).not.toContain(" echo ");
    expect(logs.length).toBeGreaterThan(0);
    expect(logs.join("")).not.toContain(INSTALL);
    expect(logs.join("")).not.toContain("1.2.3.4");
  });
  it("does not log upstream-controlled code fields", async () => {
    const logs: string[] = [];
    vi.spyOn(console, "log").mockImplementation((...a) => void logs.push(a.join(" ")));
    const h = harness({ fetchImpl: () => new Response('{"code":"private-provider-content"}', { status: 400 }) });
    await post("/v1/chat", chatBody, h);
    expect(logs.join("")).not.toContain("private-provider-content");
  });
  it("logs do not contain request content", async () => {
    const logs: string[] = [];
    vi.spyOn(console, "log").mockImplementation((...a) => void logs.push(a.join(" ")));
    const h = harness({ fetchImpl: okChat });
    await post("/v1/chat", { ...chatBody, messages: [{ role: "user", content: "TOP_SECRET_PROMPT" }] }, h);
    await h.call("/v1/stt", { method: "POST", body: wavForm(100, { prompt: "TOP_SECRET_PROMPT" }) });
    expect(logs.join("")).not.toContain("TOP_SECRET_PROMPT");
  });
});
