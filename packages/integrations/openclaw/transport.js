// Delivery of events to the AgentMetrics server.
//
// Hooks run inside the Gateway, so nothing here may block them: events go into a bounded queue
// and a timer sends them in batches, retrying with backoff. Only Node's own fetch is used.

const BACKOFF_MS = [1000, 2000, 5000, 15000, 30000];
const TIMEOUT_MS = 10_000;

export class Transport {
  /**
   * @param {{endpoint: string, apiKey: string, flushIntervalMs: number, batchSize: number, queueSize: number}} cfg
   * @param {{fetch?: typeof fetch, backoff?: number[], log?: (message: string) => void}} [options]
   */
  constructor(cfg, options = {}) {
    this.cfg = cfg;
    this.fetch = options.fetch ?? globalThis.fetch;
    this.backoff = options.backoff ?? BACKOFF_MS;
    this.log = options.log ?? (() => {});
    this.queue = [];
    this.timer = null;
    this.sending = null;
    this.sent = 0;
    this.dropped = 0;
    this.rejected = 0;
    this.stopped = false;
    this.beating = new Set();
    this.beatTimer = null;
  }

  // Start telling the server that this agent is alive: now, and then every heartbeatIntervalMs.
  // Safe to call on every run; an agent already being reported is ignored.
  heartbeat(agentId) {
    const every = this.cfg.heartbeatIntervalMs ?? 0;
    if (this.stopped || !every || !agentId || this.beating.has(agentId)) return;
    this.beating.add(agentId);
    void this.#beat(agentId, "running");
    if (!this.beatTimer) {
      this.beatTimer = setInterval(() => {
        for (const id of this.beating) void this.#beat(id, "running");
      }, every);
      // A heartbeat alone must not keep a finished process alive.
      this.beatTimer.unref?.();
    }
  }

  // One attempt, never throws: the next beat follows soon enough.
  async #beat(agentId, state) {
    try {
      await this.fetch(`${this.cfg.endpoint}/v1/heartbeat`, {
        method: "POST",
        // A redirect would carry the API key to wherever it points, so it is an error instead.
        redirect: "error",
        signal: AbortSignal.timeout(5000),
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${this.cfg.apiKey}`,
          "X-API-Key": this.cfg.apiKey,
          "User-Agent": "agentmetrics-openclaw",
        },
        body: JSON.stringify({ agent_id: agentId, state }),
      });
    } catch {
      this.log("heartbeat not delivered");
    }
  }

  // Queue one event without ever blocking the caller.
  emit(event) {
    if (this.stopped) return;
    if (this.queue.length >= this.cfg.queueSize) {
      this.dropped += 1;
      if (this.dropped === 1 || this.dropped % 100 === 0) {
        this.log(`queue full, ${this.dropped} event(s) dropped so far`);
      }
      return;
    }
    this.queue.push(event);
    if (this.queue.length >= this.cfg.batchSize) this.#kick();
    else this.#schedule();
  }

  // Send what is queued now instead of waiting for the timer (a run just ended).
  kick() {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    if (this.queue.length) this.#kick();
  }

  #schedule() {
    if (this.timer) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.#kick();
    }, this.cfg.flushIntervalMs);
    this.timer.unref?.();
  }

  #kick() {
    if (this.sending) return;
    this.sending = this.#drain().finally(() => {
      this.sending = null;
      if (this.queue.length) this.#schedule();
    });
  }

  async #drain() {
    while (this.queue.length) {
      const batch = this.queue.splice(0, this.cfg.batchSize);
      try {
        await this.#deliver(batch);
      } catch (error) {
        this.dropped += batch.length;
        this.log(`unexpected sender error: ${error?.message ?? error}`);
      }
    }
  }

  async #deliver(batch) {
    const body = JSON.stringify({ events: batch });
    for (let attempt = 0; attempt <= this.backoff.length; attempt += 1) {
      const result = await this.#post(body);
      if (result.status === 200 || result.status === 201) {
        this.sent += batch.length;
        const rejected = Number(result.reply?.rejected ?? 0);
        if (rejected) {
          this.rejected += rejected;
          this.log(`the server rejected ${rejected} event(s) as invalid`);
        }
        return;
      }
      // A client error other than "slow down" will not succeed on retry.
      if (result.status && result.status >= 400 && result.status < 500 && result.status !== 429) {
        this.dropped += batch.length;
        this.log(
          `server answered ${result.status}; dropping ${batch.length} event(s) (check the API key)`
        );
        return;
      }
      if (attempt < this.backoff.length && !this.stopped) {
        await new Promise((resolve) => setTimeout(resolve, this.backoff[attempt]));
      } else {
        break;
      }
    }
    this.dropped += batch.length;
    this.log(`server unreachable; dropped ${batch.length} event(s)`);
  }

  async #post(body) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), TIMEOUT_MS);
    try {
      const response = await this.fetch(`${this.cfg.endpoint}/v1/events/batch`, {
        method: "POST",
        redirect: "error",
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${this.cfg.apiKey}`,
          "X-API-Key": this.cfg.apiKey,
          "User-Agent": "agentmetrics-openclaw",
        },
        body,
      });
      let reply = null;
      try {
        reply = await response.json();
      } catch {
        reply = null;
      }
      return { status: response.status, reply };
    } catch {
      return { status: null, reply: null };
    } finally {
      clearTimeout(timeout);
    }
  }

  // Resolve once everything queued so far has been sent or dropped.
  async flush() {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.#kick();
    while (this.sending) await this.sending;
    if (this.queue.length) await this.flush();
  }

  // A clean shutdown tells the server so, which is not an outage. A crash or kill never gets
  // here, and the server notices the silence.
  async close() {
    await this.flush();
    this.stopped = true;
    if (this.beatTimer) clearInterval(this.beatTimer);
    this.beatTimer = null;
    const ids = [...this.beating];
    this.beating.clear();
    await Promise.all(ids.map((id) => this.#beat(id, "stopped")));
  }
}
