import type { Config, ModelEntry } from "./config";

export const GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions";
export const GEMINI_CHAT_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions";
export const GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions";

const REASONING = new Set(["none", "minimal", "low", "medium", "high"]);

export function findModel(cfg: Config, name: unknown): ModelEntry | undefined {
  if (typeof name !== "string") return undefined;
  return cfg.models.find((m) => m.name === name);
}

/** Builds the upstream chat body from the client body, whitelisting fields. */
export function buildChatBody(
  cfg: Config,
  model: ModelEntry,
  body: Record<string, unknown>,
): { ok: true; body: Record<string, unknown> } | { ok: false; error: string } {
  if (body.stream !== undefined && body.stream !== false) return { ok: false, error: "stream_not_supported" };
  const msgs = body.messages;
  if (!Array.isArray(msgs) || msgs.length === 0 || msgs.length > 200) return { ok: false, error: "messages_invalid" };
  for (const m of msgs) {
    if (!m || typeof m !== "object" || Array.isArray(m) || typeof (m as Record<string, unknown>).role !== "string")
      return { ok: false, error: "messages_invalid" };
  }
  const out: Record<string, unknown> = { model: model.id, messages: msgs, stream: false };
  const cap = cfg.max_tokens_cap;
  if (body.max_tokens === undefined) out.max_tokens = cap;
  else if (typeof body.max_tokens === "number" && Number.isFinite(body.max_tokens) && body.max_tokens >= 1)
    out.max_tokens = Math.min(cap, Math.floor(body.max_tokens));
  else return { ok: false, error: "max_tokens_invalid" };
  if (body.temperature !== undefined) {
    if (typeof body.temperature === "number" && body.temperature >= 0 && body.temperature <= 2)
      out.temperature = body.temperature;
    else return { ok: false, error: "temperature_invalid" };
  }
  if (body.response_format !== undefined) {
    const rf = body.response_format;
    if (rf && typeof rf === "object" && !Array.isArray(rf)) out.response_format = rf;
    else return { ok: false, error: "response_format_invalid" };
  }
  if (body.reasoning_effort !== undefined) {
    if (typeof body.reasoning_effort === "string" && REASONING.has(body.reasoning_effort))
      out.reasoning_effort = body.reasoning_effort;
    else return { ok: false, error: "reasoning_effort_invalid" };
  }
  return { ok: true, body: out };
}

export function chatUrl(m: ModelEntry): string {
  return m.provider === "groq" ? GROQ_CHAT_URL : GEMINI_CHAT_URL;
}

export function parseRetryAfter(h: string | null): number {
  const n = h ? Number(h) : NaN;
  return Number.isFinite(n) && n >= 0 ? Math.min(Math.ceil(n), 3600) : 10;
}
