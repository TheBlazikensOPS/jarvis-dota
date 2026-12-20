export type Category = "stt" | "chat" | "stratz";

export interface ConsumeRequest {
  day: string; // UTC date YYYY-MM-DD
  category: Category;
  installId: string;
  ip: string;
  perInstall: number;
  perIp: number;
  global: number;
}

export type ConsumeResult = { ok: true } | { ok: false; scope: "install" | "ip" | "global" };

export interface Limiter {
  consume(req: ConsumeRequest): Promise<ConsumeResult>;
  refund(req: ConsumeRequest): Promise<void>;
}

/** Minimal synchronous counter storage (backed by SQLite in the Durable Object). */
export interface CounterStore {
  get(key: string): number;
  set(key: string, value: number): void;
}

/**
 * Atomic check-and-increment of the three counters. Nothing is incremented
 * unless all three pass, so a rejected request never burns quota.
 * Must run without awaits between get and set (the DO runs it in transactionSync).
 */
export function consumeCore(store: CounterStore, r: ConsumeRequest): ConsumeResult {
  const kI = `${r.category}:i:${r.installId}`;
  const kP = `${r.category}:p:${r.ip}`;
  const kG = `${r.category}:g`;
  const nI = store.get(kI);
  const nP = store.get(kP);
  const nG = store.get(kG);
  if (nI >= r.perInstall) return { ok: false, scope: "install" };
  if (nP >= r.perIp) return { ok: false, scope: "ip" };
  if (nG >= r.global) return { ok: false, scope: "global" };
  store.set(kI, nI + 1);
  store.set(kP, nP + 1);
  store.set(kG, nG + 1);
  return { ok: true };
}

/** Gives back one unit of the three counters of the category, never below zero. */
export function refundCore(store: CounterStore, r: ConsumeRequest): void {
  for (const k of [`${r.category}:i:${r.installId}`, `${r.category}:p:${r.ip}`, `${r.category}:g`]) {
    const n = store.get(k);
    if (n > 0) store.set(k, n - 1);
  }
}

/** In-memory limiter for tests and local experiments. */
export class MemoryLimiter implements Limiter {
  private days = new Map<string, Map<string, number>>();
  private day(req: ConsumeRequest): Map<string, number> {
    let m = this.days.get(req.day);
    if (!m) {
      this.days.clear();
      m = new Map();
      this.days.set(req.day, m);
    }
    return m;
  }
  async consume(req: ConsumeRequest): Promise<ConsumeResult> {
    const map = this.day(req);
    return consumeCore({ get: (k) => map.get(k) ?? 0, set: (k, v) => void map.set(k, v) }, req);
  }
  async refund(req: ConsumeRequest): Promise<void> {
    const map = this.day(req);
    refundCore({ get: (k) => map.get(k) ?? 0, set: (k, v) => void map.set(k, v) }, req);
  }
}

export function utcDay(epochSec: number): string {
  return new Date(epochSec * 1000).toISOString().slice(0, 10);
}

export function nextUtcMidnight(epochSec: number): number {
  return (Math.floor(epochSec / 86400) + 1) * 86400;
}
