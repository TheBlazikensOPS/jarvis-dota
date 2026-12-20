/**
 * STRATZ named queries. Raw GraphQL is never accepted from clients.
 *
 * UNVERIFIED_STRATZ_SCHEMA: the GraphQL field names below (heroStats.winDay,
 * heroStats.matchUp, heroStats.itemStartingPurchase, heroStats.itemFullPurchase,
 * constants.gameVersions, enum values) were written from memory without network
 * access and have NOT been checked against the live schema. Verify through
 * introspection (see docs/PROXY_DEPLOY.md) before relying on them.
 */
export const UNVERIFIED_STRATZ_SCHEMA = true;

export const STRATZ_URL = "https://api.stratz.com/graphql";
export const STRATZ_UA = "STRATZ_API";

export type QueryName = "hero_winrates" | "counters" | "synergies" | "item_build" | "patch_info";

export const QUERY_NAMES: readonly QueryName[] = [
  "hero_winrates",
  "counters",
  "synergies",
  "item_build",
  "patch_info",
];

export type Bracket = "DIVINE_IMMORTAL" | "LEGEND_ANCIENT" | "ALL";

export interface NormParams {
  position?: number;
  bracket?: Bracket;
  days?: number;
  hero_id?: number;
}

const BRACKET_IDS: Record<Bracket, string[] | null> = {
  DIVINE_IMMORTAL: ["DIVINE", "IMMORTAL"],
  LEGEND_ANCIENT: ["LEGEND", "ANCIENT"],
  ALL: null,
};

function isInt(v: unknown, lo: number, hi: number): v is number {
  return typeof v === "number" && Number.isInteger(v) && v >= lo && v <= hi;
}

/** Validates and normalizes params. Returns error string on failure. Unknown keys are rejected. */
export function validateParams(
  name: string,
  params: unknown,
): { ok: true; name: QueryName; params: NormParams } | { ok: false; error: string } {
  if (!(QUERY_NAMES as readonly string[]).includes(name)) return { ok: false, error: "unknown_query" };
  const qn = name as QueryName;
  const p = params === undefined || params === null ? {} : params;
  if (typeof p !== "object" || Array.isArray(p)) return { ok: false, error: "params_invalid" };
  const o = p as Record<string, unknown>;
  const allowed: Record<QueryName, string[]> = {
    hero_winrates: ["position", "bracket", "days"],
    counters: ["hero_id", "position", "days"],
    synergies: ["hero_id", "position", "days"],
    item_build: ["hero_id", "position", "days"],
    patch_info: [],
  };
  for (const k of Object.keys(o)) {
    if (!allowed[qn].includes(k)) return { ok: false, error: `unexpected_param:${k}` };
  }
  const out: NormParams = {};
  if (qn === "patch_info") return { ok: true, name: qn, params: out };

  if (!isInt(o.position, 1, 5)) return { ok: false, error: "position_invalid" };
  out.position = o.position;
  if (o.days === undefined) out.days = 7;
  else if (isInt(o.days, 1, 30)) out.days = o.days;
  else return { ok: false, error: "days_invalid" };

  if (qn === "hero_winrates") {
    if (o.bracket === undefined) out.bracket = "ALL";
    else if (o.bracket === "DIVINE_IMMORTAL" || o.bracket === "LEGEND_ANCIENT" || o.bracket === "ALL")
      out.bracket = o.bracket;
    else return { ok: false, error: "bracket_invalid" };
  } else {
    if (!isInt(o.hero_id, 1, 1000)) return { ok: false, error: "hero_id_invalid" };
    out.hero_id = o.hero_id;
  }
  return { ok: true, name: qn, params: out };
}

export function cacheKey(name: QueryName, p: NormParams): string {
  const keys = Object.keys(p).sort() as (keyof NormParams)[];
  return name + "|" + keys.map((k) => `${k}=${p[k]}`).join("&");
}

export interface GqlRequest {
  query: string;
  variables: Record<string, unknown>;
}

export function buildQuery(name: QueryName, p: NormParams): GqlRequest {
  const pos = p.position !== undefined ? `POSITION_${p.position}` : undefined;
  switch (name) {
    case "hero_winrates":
      return {
        query: `query($take:Int!,$pos:[MatchPlayerPositionType],$br:[RankBracket]){heroStats{winDay(take:$take,positionIds:$pos,bracketIds:$br){heroId matchCount winCount}}}`,
        variables: { take: p.days, pos: [pos], br: BRACKET_IDS[p.bracket ?? "ALL"] },
      };
    case "counters":
    case "synergies":
      return {
        query: `query($hero:Short!,$take:Int!,$pos:[MatchPlayerPositionType]){heroStats{matchUp(heroId:$hero,take:$take,positionIds:$pos){heroId vs{heroId2 matchCount winCount} with{heroId2 matchCount winCount}}}}`,
        variables: { hero: p.hero_id, take: p.days, pos: [pos] },
      };
    case "item_build":
      return {
        query: `query($hero:Short!,$take:Int!,$pos:[MatchPlayerPositionType]){heroStats{winDay(heroIds:[$hero],take:$take,positionIds:$pos){heroId matchCount} itemStartingPurchase(heroId:$hero,positionIds:$pos){itemId matchCount} itemFullPurchase(heroId:$hero,positionIds:$pos){itemId time matchCount}}}`,
        variables: { hero: p.hero_id, take: p.days, pos: [pos] },
      };
    case "patch_info":
      return { query: `query{constants{gameVersions{id name}}}`, variables: {} };
  }
}

type Json = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

function num(v: unknown): number {
  return typeof v === "number" && Number.isFinite(v) ? v : 0;
}

function arr(v: unknown): Json[] {
  return Array.isArray(v) ? (v.filter((x) => x && typeof x === "object") as Json[]) : [];
}

function round(x: number): number {
  return Math.round(x * 10000) / 10000;
}

export class NormalizeError extends Error {}

/** Normalizes a raw STRATZ `data` object into the fixed client shapes. */
export function normalize(name: QueryName, raw: Json, p: NormParams): Record<string, unknown> {
  const hs = raw?.heroStats ?? {};
  switch (name) {
    case "hero_winrates": {
      const rows = arr(hs.winDay);
      const agg = new Map<number, { m: number; w: number }>();
      for (const r of rows) {
        const id = num(r.heroId);
        if (!id) continue;
        const a = agg.get(id) ?? { m: 0, w: 0 };
        a.m += num(r.matchCount);
        a.w += num(r.winCount);
        agg.set(id, a);
      }
      const heroes = [...agg.entries()]
        .filter(([, a]) => a.m > 0)
        .map(([hero_id, a]) => ({ hero_id, matches: a.m, wins: a.w, winrate: round(a.w / a.m) }))
        .sort((x, y) => y.matches - x.matches || x.hero_id - y.hero_id);
      return { heroes };
    }
    case "counters":
    case "synergies": {
      const rows = arr(hs.matchUp);
      const row = rows.find((r) => num(r.heroId) === p.hero_id) ?? rows[0];
      const list = arr(row?.[name === "counters" ? "vs" : "with"]);
      const agg = new Map<number, { m: number; w: number }>();
      for (const r of list) {
        const id = num(r.heroId2);
        if (!id) continue;
        const a = agg.get(id) ?? { m: 0, w: 0 };
        a.m += num(r.matchCount);
        a.w += num(r.winCount);
        agg.set(id, a);
      }
      const out = [...agg.entries()]
        .filter(([, a]) => a.m > 0)
        .map(([hero_id, a]) => ({ hero_id, matches: a.m, winrate: round(a.w / a.m) }))
        .sort((x, y) => y.matches - x.matches || x.hero_id - y.hero_id);
      return name === "counters" ? { vs: out } : { with: out };
    }
    case "item_build": {
      const total = arr(hs.winDay).reduce((s, r) => s + num(r.matchCount), 0);
      const pick = (m: number) => (total > 0 ? round(Math.min(1, m / total)) : 0);
      const items: { item_id: number; phase: string; matches: number; pickrate: number }[] = [];
      for (const r of arr(hs.itemStartingPurchase)) {
        if (!num(r.itemId)) continue;
        items.push({ item_id: num(r.itemId), phase: "start", matches: num(r.matchCount), pickrate: pick(num(r.matchCount)) });
      }
      // time is in minutes; <15 early, <30 mid, else late
      const best = new Map<string, { item_id: number; phase: string; matches: number }>();
      for (const r of arr(hs.itemFullPurchase)) {
        const id = num(r.itemId);
        if (!id) continue;
        const t = num(r.time);
        const phase = t < 15 ? "early" : t < 30 ? "mid" : "late";
        const key = `${phase}:${id}`;
        const e = best.get(key) ?? { item_id: id, phase, matches: 0 };
        e.matches += num(r.matchCount);
        best.set(key, e);
      }
      for (const e of best.values()) items.push({ ...e, pickrate: pick(e.matches) });
      items.sort((a, b) => b.matches - a.matches || a.item_id - b.item_id);
      return { items };
    }
    case "patch_info": {
      const versions = arr(raw?.constants?.gameVersions);
      let top: Json | undefined;
      for (const v of versions) if (!top || num(v.id) > num(top.id)) top = v;
      if (!top) throw new NormalizeError("no versions");
      return { patch: String(top.name), patch_id: num(top.id) };
    }
  }
}

/** Calls STRATZ and returns normalized data. Throws on any upstream or shape problem. */
export async function fetchStratz(
  doFetch: typeof fetch,
  token: string,
  name: QueryName,
  p: NormParams,
): Promise<Record<string, unknown>> {
  const cleanToken = token.trim().replace(/^Bearer\s+/i, "");
  const gql = buildQuery(name, p);
  const resp = await doFetch(STRATZ_URL, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      authorization: `Bearer ${cleanToken}`,
      "user-agent": STRATZ_UA,
    },
    body: JSON.stringify(gql),
  });
  if (!resp.ok) {
    throw new Error(`stratz_http_${resp.status}`);
  }
  const body = (await resp.json()) as Json;
  if (!body || typeof body !== "object" || (Array.isArray(body.errors) && body.errors.length) || !body.data) {
    throw new Error("stratz_graphql_error");
  }
  return normalize(name, body.data, p);
}
