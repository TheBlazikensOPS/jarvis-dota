import { DurableObject } from "cloudflare:workers";
import { consumeCore, refundCore, type ConsumeRequest, type ConsumeResult } from "./limits";

const TTL_MS = 48 * 3600 * 1000;

/** One instance per UTC day (idFromName(day)). SQLite-backed, see wrangler.toml migrations. */
export class Limiter extends DurableObject {
  constructor(ctx: DurableObjectState, env: unknown) {
    super(ctx, env as never);
    ctx.storage.sql.exec("CREATE TABLE IF NOT EXISTS c (k TEXT PRIMARY KEY, n INTEGER NOT NULL)");
  }

  async consume(req: ConsumeRequest): Promise<ConsumeResult> {
    const sql = this.ctx.storage.sql;
    const result = this.ctx.storage.transactionSync(() =>
      consumeCore(
        {
          get: (k) => {
            const rows = sql.exec("SELECT n FROM c WHERE k = ?", k).toArray();
            return rows.length ? Number(rows[0].n) : 0;
          },
          set: (k, v) => {
            sql.exec("INSERT INTO c (k, n) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET n = excluded.n", k, v);
          },
        },
        req,
      ),
    );
    if ((await this.ctx.storage.getAlarm()) === null) {
      await this.ctx.storage.setAlarm(Date.now() + TTL_MS);
    }
    return result;
  }

  async refund(req: ConsumeRequest): Promise<void> {
    const sql = this.ctx.storage.sql;
    this.ctx.storage.transactionSync(() =>
      refundCore(
        {
          get: (k) => {
            const rows = sql.exec("SELECT n FROM c WHERE k = ?", k).toArray();
            return rows.length ? Number(rows[0].n) : 0;
          },
          set: (k, v) => {
            sql.exec("INSERT INTO c (k, n) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET n = excluded.n", k, v);
          },
        },
        req,
      ),
    );
  }

  async alarm(): Promise<void> {
    this.ctx.storage.sql.exec("DELETE FROM c");
  }
}
