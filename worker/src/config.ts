export type Provider = "groq" | "gemini";

export interface ModelEntry {
  name: string;
  provider: Provider;
  id: string;
}

export interface Config {
  min_client_version: string;
  models: ModelEntry[];
  stt_model: string;
  limits: {
    stt_per_install_day: number;
    chat_per_install_day: number;
    stratz_per_install_day: number;
    stt_per_ip_day: number;
    chat_per_ip_day: number;
    stratz_per_ip_day: number;
    stt_global_per_day: number;
    chat_global_per_day: number;
    stratz_global_per_day: number;
  };
  flags: { stratz: boolean; kill_switch: boolean };
  max_tokens_cap: number;
  stt_max_bytes: number;
  chat_max_body_bytes: number;
  stratz_cache_ttl_s: number;
}

export const DEFAULT_CONFIG: Config = {
  min_client_version: "1.0.0",
  models: [
    { name: "gemini-flash", provider: "gemini", id: "gemini-3-flash-preview" },
    { name: "gemini-3.5-flash-lite", provider: "gemini", id: "gemini-3.5-flash-lite" },
    { name: "gemini-flash-lite", provider: "gemini", id: "gemini-3.1-flash-lite-preview" },
    { name: "gpt-oss-120b", provider: "groq", id: "openai/gpt-oss-120b" },
    { name: "gpt-oss-20b", provider: "groq", id: "openai/gpt-oss-20b" },
  ],
  stt_model: "whisper-large-v3-turbo",
  limits: {
    stt_per_install_day: 40,
    chat_per_install_day: 200,
    stratz_per_install_day: 300,
    stt_per_ip_day: 60,
    chat_per_ip_day: 600,
    stratz_per_ip_day: 900,
    stt_global_per_day: 1800,
    chat_global_per_day: 1200,
    stratz_global_per_day: 2000,
  },
  flags: { stratz: true, kill_switch: false },
  max_tokens_cap: 1200,
  stt_max_bytes: 1048576,
  chat_max_body_bytes: 262144,
  stratz_cache_ttl_s: 21600,
};

function isObj(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function posInt(v: unknown, fallback: number): number {
  return typeof v === "number" && Number.isFinite(v) && v >= 0 ? Math.floor(v) : fallback;
}

/** Parses CONFIG_JSON over the defaults. Invalid input falls back to defaults. */
export function loadConfig(raw: string | undefined): { config: Config; valid: boolean } {
  const d = DEFAULT_CONFIG;
  if (!raw || !raw.trim()) return { config: structuredClone(d), valid: true };
  let j: unknown;
  try {
    j = JSON.parse(raw);
  } catch {
    return { config: structuredClone(d), valid: false };
  }
  if (!isObj(j)) return { config: structuredClone(d), valid: false };

  let models = d.models;
  if (Array.isArray(j.models)) {
    const parsed: ModelEntry[] = [];
    for (const m of j.models) {
      if (
        isObj(m) &&
        typeof m.name === "string" &&
        /^[A-Za-z0-9._-]{1,64}$/.test(m.name) &&
        (m.provider === "groq" || m.provider === "gemini") &&
        typeof m.id === "string" &&
        m.id.length > 0 &&
        m.id.length <= 128
      ) {
        parsed.push({ name: m.name, provider: m.provider, id: m.id });
      }
    }
    if (parsed.length > 0) models = parsed;
  }
  const l = isObj(j.limits) ? j.limits : {};
  const f = isObj(j.flags) ? j.flags : {};
  const config: Config = {
    min_client_version:
      typeof j.min_client_version === "string" && /^\d+\.\d+\.\d+$/.test(j.min_client_version)
        ? j.min_client_version
        : d.min_client_version,
    models,
    stt_model: typeof j.stt_model === "string" && j.stt_model ? j.stt_model : d.stt_model,
    limits: {
      stt_per_install_day: posInt(l.stt_per_install_day, d.limits.stt_per_install_day),
      chat_per_install_day: posInt(l.chat_per_install_day, d.limits.chat_per_install_day),
      stratz_per_install_day: posInt(l.stratz_per_install_day, d.limits.stratz_per_install_day),
      stt_per_ip_day: posInt(l.stt_per_ip_day, d.limits.stt_per_ip_day),
      chat_per_ip_day: posInt(l.chat_per_ip_day, d.limits.chat_per_ip_day),
      stratz_per_ip_day: posInt(l.stratz_per_ip_day, d.limits.stratz_per_ip_day),
      stt_global_per_day: posInt(l.stt_global_per_day, d.limits.stt_global_per_day),
      chat_global_per_day: posInt(l.chat_global_per_day, d.limits.chat_global_per_day),
      stratz_global_per_day: posInt(l.stratz_global_per_day, d.limits.stratz_global_per_day),
    },
    flags: {
      stratz: typeof f.stratz === "boolean" ? f.stratz : d.flags.stratz,
      kill_switch: typeof f.kill_switch === "boolean" ? f.kill_switch : d.flags.kill_switch,
    },
    max_tokens_cap: Math.max(1, posInt(j.max_tokens_cap, d.max_tokens_cap)),
    stt_max_bytes: Math.max(1, posInt(j.stt_max_bytes, d.stt_max_bytes)),
    chat_max_body_bytes: Math.max(1, posInt(j.chat_max_body_bytes, d.chat_max_body_bytes)),
    stratz_cache_ttl_s: Math.max(0, posInt(j.stratz_cache_ttl_s, d.stratz_cache_ttl_s)),
  };
  return { config, valid: true };
}

export function parseSemver(v: string): [number, number, number] | null {
  const m = /^(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.+-]+)?$/.exec(v);
  if (!m) return null;
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

/** True if a < b. */
export function semverLess(a: [number, number, number], b: [number, number, number]): boolean {
  for (let i = 0; i < 3; i++) {
    if (a[i] !== b[i]) return a[i] < b[i];
  }
  return false;
}
