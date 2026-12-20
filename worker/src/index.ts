import { handle, type CacheValue, type Deps, type EnvLike, type ResponseCache } from "./app";
import type { ConsumeRequest, ConsumeResult, Limiter as LimiterIface } from "./limits";
import type { Limiter as LimiterDO } from "./limiter_do";

export { Limiter } from "./limiter_do";

interface Env extends EnvLike {
  LIMITER: DurableObjectNamespace<LimiterDO>;
}

/** One Durable Object per UTC day holds all counters for that day. */
class DoLimiter implements LimiterIface {
  constructor(private ns: DurableObjectNamespace<LimiterDO>) {}
  async consume(req: ConsumeRequest): Promise<ConsumeResult> {
    const stub = this.ns.get(this.ns.idFromName(req.day));
    return (await stub.consume(req)) as ConsumeResult;
  }
  async refund(req: ConsumeRequest): Promise<void> {
    const stub = this.ns.get(this.ns.idFromName(req.day));
    await stub.refund(req);
  }
}

/** Cache API (per data center). Keys are synthetic URLs. */
class CfCache implements ResponseCache {
  private req(key: string): Request {
    return new Request("https://cache.jarvis.invalid/stratz/" + encodeURIComponent(key));
  }
  async get(key: string): Promise<CacheValue | null> {
    const r = await caches.default.match(this.req(key));
    return r ? ((await r.json()) as CacheValue) : null;
  }
  async put(key: string, value: CacheValue, ttlSec: number): Promise<void> {
    if (ttlSec <= 0) return;
    await caches.default.put(
      this.req(key),
      new Response(JSON.stringify(value), {
        headers: { "content-type": "application/json", "cache-control": `public, max-age=${ttlSec}` },
      }),
    );
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const deps: Deps = {
      limiter: new DoLimiter(env.LIMITER),
      cache: new CfCache(),
      fetch: (i, init) => fetch(i, init),
      now: () => Math.floor(Date.now() / 1000),
    };
    try {
      return await handle(request, env, deps);
    } catch {
      console.log(JSON.stringify({ evt: "unhandled" }));
      return new Response(JSON.stringify({ ok: false, code: "internal_error" }), {
        status: 500,
        headers: { "content-type": "application/json", "cache-control": "no-store" },
      });
    }
  },
};
