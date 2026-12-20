import assert from "node:assert/strict";
import { build } from "esbuild";
import { Miniflare, convertV4MiniflareOptions } from "miniflare";

const bundle = await build({
  entryPoints: ["src/limiter_do.ts"],
  bundle: true,
  format: "esm",
  external: ["cloudflare:workers"],
  write: false,
});
const mf = new Miniflare(convertV4MiniflareOptions({
  compatibilityDate: "2025-01-15",
  modules: true,
  durableObjects: { LIMITER: { className: "Limiter", useSQLite: true } },
  script: bundle.outputFiles[0].text + `
    export default {
      async fetch(request, env) {
        const { method, req } = await request.json();
        const obj = env.LIMITER.get(env.LIMITER.idFromName(req.day));
        return Response.json((await obj[method](req)) ?? null);
      }
    };
  `,
}));
try {
  const req = { day: "2026-01-01", category: "chat", installId: "test", ip: "192.0.2.1",
    perInstall: 1, perIp: 2, global: 3 };
  async function call(method) {
    const response = await mf.dispatchFetch("https://test.invalid/", {
      method: "POST", body: JSON.stringify({ method, req }),
    });
    assert.equal(response.status, 200);
    return response.json();
  }
  assert.deepEqual(await call("consume"), { ok: true });
  assert.deepEqual(await call("consume"), { ok: false, scope: "install" });
  await call("refund");
  assert.deepEqual(await call("consume"), { ok: true });
  req.day = "2026-01-02";
  assert.deepEqual(await call("consume"), { ok: true });
  console.log("Limiter SQLite smoke passed");
} finally {
  await mf.dispose();
}
