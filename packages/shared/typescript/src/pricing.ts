// Per-million-token prices in USD from the providers' own pages. Each model maps to
// [input, output, cache_read?, cache_write?]; no cache price means none is published.
// Longer keys are checked first ("gpt-4o-mini" before "gpt-4o"), and a "provider/" prefix is stripped.
// Each block below names the vendor page its prices come from. The Python SDK and this package each
// hold a copy of the table, and a test fails when they disagree. The server prices from its own list.
export const PRICE_TABLE_UPDATED = "2026-12-08";

export const MODEL_PRICING: Record<string, [number, number, number?, number?]> = {
  // Open-weight models are sold by many providers at different prices. These are OpenRouter's
  // listed prices on 2026-12-08, one provider's price and not a vendor list price. Moonshot's own
  // pricing page showed no prices, and the Kimi K3 prices on OpenRouter were inconsistent, so K3
  // is left out.
  "kimi-k2.7-code": [0.63, 3.5, 0.15],
  "kimi-k2.6": [0.95, 4.0, 0.16],
  "kimi-k2.5": [0.5, 2.5, 0.15],
  // OpenAI, developers.openai.com/api/docs/pricing, standard tier, prompts up to 272K (checked
  // 2026-12-08).
  "gpt-6.2-astra": [8.0, 40.0, 0.4],
  "gpt-6.2-sol": [2.0, 10.0, 0.1],
  "gpt-6-astra": [10.0, 50.0, 1.0],
  "gpt-6.1-sol": [2.0, 10.0, 0.1],
  "gpt-6.1-terra": [1.0, 5.0, 0.05],
  "gpt-6-sol": [2.0, 10.0, 0.2],
  "gpt-6-luna": [0.1, 0.5, 0.01],
  "gpt-5.3-codex": [1.75, 14.0, 0.175],
  "chat-latest": [5.0, 30.0, 0.5],
  "gpt-5-search-api": [1.25, 10.0, 0.125],
  // OpenAI Codex models that the pricing page does not list; OpenRouter shows these prices.
  "gpt-5.1-codex-mini": [0.25, 2.0, 0.025],
  "gpt-5.1-codex": [1.25, 10.0, 0.125],
  // Anthropic, platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-08). Cache write
  // is the 5-minute rate.
  "claude-sonnet-4-6": [3.0, 15.0, 0.3, 3.75],
  "claude-sonnet-4-5": [3.0, 15.0, 0.3, 3.75],
  // Google Gemini API pricing page (aistudio.google.com/docs/pricing), paid tier, standard. Gemini
  // 3.8 and 3.6 Flash are 0.75 / 3.75 (cache 0.075) through 2026-12-31 and 1.50 / 7.50 (cache
  // 0.15) from 2027-01-01.
  "gemini-4-carbon": [4.0, 20.0, 0.2],
  "gemini-4-neon": [3.0, 15.0, 0.15],
  "gemini-4-hydrogen": [1.5, 7.5, 0.075],
  "gemini-4-argon": [4.0, 20.0, 0.2],
  "gemini-3.8-flash": [0.75, 3.75, 0.075],
  "gemini-3.6-flash": [0.75, 3.75, 0.075],
  "gemini-3.5-flash-lite": [0.3, 2.5, 0.03],
  // Google models whose prices come from OpenRouter, which matched Google's page for every model
  // checked. Gemini 3.1 Pro is for prompts up to 200K.
  "gemini-3.7-flash": [0.75, 3.75, 0.075],
  "gemini-3.5-flash": [1.5, 9.0, 0.15],
  "gemini-3.1-pro-preview": [2.0, 12.0, 0.2],
  "gemini-3.1-flash-lite": [0.25, 1.5, 0.025],
  "gemini-3-flash-preview": [0.5, 3.0, 0.05],
  "gemini-2.5-flash-lite": [0.1, 0.4, 0.01],
  // xAI, docs.grok.com/docs/models. For prompts of 200K or more every token costs double.
  "grok-4.7": [2.0, 6.0, 0.5],
  "grok-4.6": [2.0, 6.0, 0.5],
  "grok-4.5": [2.0, 6.0, 0.3],
  "grok-4.3": [1.25, 2.5, 0.2],
  "grok-4.20": [1.25, 2.5, 0.2],
  // Mistral, docs.mistral.ai/inference/pricing (checked 2026-12-08). The -latest aliases are left
  // out because the page does not say what they point to.
  "mistral-large-4": [0.7, 2.1, 0.07],
  "mistral-large-2512": [0.5, 1.5, 0.05],
  "mistral-small-4": [0.15, 0.6, 0.015],
  "mistral-small-2603": [0.15, 0.6, 0.015],
  "ministral-14b": [0.2, 0.2, 0.02],
  "ministral-8b": [0.15, 0.15, 0.015],
  "ministral-3b": [0.1, 0.1, 0.01],
  "magistral-medium": [2.0, 5.0],
  "magistral-small": [0.5, 1.5],
  // Cohere. The pricing FAQ on cohere.com/pricing gives the older versions; Command A and Command
  // A+ come from OpenRouter.
  "command-a-plus": [0.3, 1.5, 0.15],
  "command-a": [2.5, 10.0],
  "command-r7b": [0.0375, 0.15],
  "command-r-plus-04-2024": [3.0, 15.0],
  "command-r-03-2024": [0.5, 1.5],
  // DeepSeek, api-docs.deepseek.com/quick_start/pricing, peak-hour rates (off-peak is half). Old
  // names are billed at the Flash price.
  "deepseek-flash": [0.3, 1.2, 0.006],
  "deepseek-v4.1-flash": [0.3, 1.2, 0.006],
  "deepseek-v4-flash": [0.3, 1.2, 0.006],
  "deepseek-v4-pro": [1.32, 3.96, 0.044],
  // Z.ai GLM, docs.z.ai/guides/overview/pricing (checked 2026-12-08, USD).
  "glm-5.4": [1.4, 4.4, 0.26],
  "glm-5.3-flashx": [0.37, 1.25, 0.075],
  "glm-5.3-flash": [0.15, 0.5, 0.03],
  "glm-5.3": [1.4, 4.4, 0.26],
  "glm-5.2": [1.4, 4.4, 0.26],
  "glm-5.1": [1.4, 4.4, 0.26],
  "glm-5": [1.0, 3.2, 0.2],
  "glm-4.7-flashx": [0.07, 0.4, 0.01],
  "glm-4.7-flash": [0.0, 0.0, 0.0],
  "glm-4.7": [0.6, 2.2, 0.11],
  "glm-4.6v-flashx": [0.04, 0.4, 0.004],
  "glm-4.6v-flash": [0.0, 0.0, 0.0],
  "glm-4.6v": [0.3, 0.9, 0.05],
  "glm-4.6": [0.6, 2.2, 0.11],
  "glm-4.5v": [0.6, 1.8, 0.11],
  "glm-4.5-airx": [1.1, 4.5, 0.22],
  "glm-4.5-air": [0.2, 1.1, 0.03],
  "glm-4.5-x": [2.2, 8.9, 0.45],
  "glm-4.5-flash": [0.0, 0.0, 0.0],
  "glm-4.5": [0.6, 2.2, 0.11],
  // MiniMax, platform.minimax.io/docs/guides/pricing-paygo (checked 2026-12-08). M3 is the
  // standard rate for prompts up to 512K.
  "minimax-m4": [0.8, 3.1, 0.05],
  "minimax-m3.1-flash": [0.15, 0.6, 0.015],
  "minimax-m3": [0.3, 1.2, 0.06],
  // Alibaba Qwen, alibabacloud.com/help/en/model-studio/model-pricing, international (Singapore)
  // USD, lowest prompt-size tier.
  "qwen4-max": [1.5, 4.5],
  "qwen3.8-max": [2.0, 6.0],
  "qwen3.7-max": [2.5, 7.5],
  "qwen-max": [1.6, 6.4],
  "qwen3.8-flash": [0.15, 0.47],
  "qwen3.7-flash": [0.03, 0.13],
  "qwen3.6-flash": [0.25, 1.5],
  "qwen3.5-flash": [0.1, 0.4],
  "qwen-flash": [0.05, 0.4],
  // Prices follow platform.claude.com/docs/en/about-claude/pricing and
  // developers.openai.com/api/docs/pricing (standard tier, short context).
  "claude-fable-5-2": [8.0, 40.0, 0.2, 10.0],
  "claude-fable-5-1": [10.0, 50.0, 0.25, 12.5],
  "claude-fable-5": [10.0, 50.0, 1.0, 12.5],
  "claude-mythos-5-2": [8.0, 40.0, 0.2, 10.0],
  "claude-mythos-5-1": [10.0, 50.0, 0.25, 12.5],
  "claude-mythos-5": [10.0, 50.0, 1.0, 12.5],
  "claude-opus-5-5": [4.0, 20.0, 0.2, 5.0],
  "claude-opus-5": [5.0, 25.0, 0.5, 6.25],
  "claude-opus-4-8": [5.0, 25.0, 0.5, 6.25],
  "claude-opus-4-7": [5.0, 25.0, 0.5, 6.25],
  "claude-opus-4-6": [5.0, 25.0, 0.5, 6.25],
  "claude-opus-4-5": [5.0, 25.0, 0.5, 6.25],
  "claude-opus-4-1": [15.0, 75.0, 1.5, 18.75],
  "claude-sonnet-5-5": [2.0, 10.0, 0.1, 2.5],
  "claude-sonnet-5": [2.0, 10.0, 0.2, 2.5],
  "claude-haiku-5-5": [0.1, 0.5, 0.01, 0.125],
  "claude-haiku-4-5": [1.0, 5.0, 0.1, 1.25],
  "gpt-5.6-sol": [5.0, 30.0, 0.5],
  "gpt-5.6-terra": [2.0, 12.0, 0.2],
  "gpt-5.6-luna": [0.2, 1.2, 0.02],
  "gpt-5.5-pro": [30.0, 180.0],
  "gpt-5.5": [5.0, 30.0, 0.5],
  "gpt-5.4-mini": [0.75, 4.5, 0.075],
  "gpt-5.4-nano": [0.2, 1.25, 0.02],
  "gpt-5.2-pro": [21.0, 168.0],
  "gpt-5.2": [1.75, 14.0, 0.175],
  "gpt-5.1": [1.25, 10.0, 0.125],
  "gpt-5-pro": [15.0, 120.0],
  "gpt-5-mini": [0.25, 2.0, 0.025],
  "gpt-5-nano": [0.05, 0.4, 0.005],
  "gpt-5": [1.25, 10.0, 0.125],
  "o3-pro": [20.0, 80.0],
  "claude-opus-4": [15.0, 75.0, 1.5, 18.75],
  "claude-sonnet-4": [3.0, 15.0, 0.3, 3.75],
  "claude-haiku-4": [1.0, 5.0, 0.1, 1.25],
  "claude-3-7-sonnet": [3.0, 15.0, 0.3, 3.75],
  "claude-3-5-sonnet": [3.0, 15.0, 0.3, 3.75],
  "claude-3-5-haiku": [0.8, 4.0, 0.08, 1.0],
  "claude-3-opus": [15.0, 75.0, 1.5, 18.75],
  "claude-3-haiku": [0.25, 1.25, 0.03, 0.3],
  "claude-3-sonnet": [3.0, 15.0],
  "gpt-5.4-pro": [30.0, 180.0],
  "gpt-5.4": [2.5, 15.0, 0.25],
  "gpt-4.1-nano": [0.1, 0.4, 0.025],
  "gpt-4.1-mini": [0.4, 1.6, 0.1],
  "gpt-4.1": [2.0, 8.0, 0.5],
  "gpt-4o-mini": [0.15, 0.6, 0.075],
  "gpt-4o": [2.5, 10.0, 1.25],
  "gpt-4-turbo": [10.0, 30.0],
  "gpt-4": [30.0, 60.0],
  "gpt-3.5-turbo": [0.5, 1.5],
  "o3-mini": [1.1, 4.4, 0.55],
  o3: [2.0, 8.0, 0.5],
  "o1-mini": [1.1, 4.4, 0.55],
  o1: [15.0, 60.0, 7.5],
  "gemini-2.5-pro": [1.25, 10.0, 0.125],
  "gemini-2.5-flash": [0.3, 2.5, 0.03],
  "gemini-2.0-flash": [0.1, 0.4],
  "gemini-1.5-pro": [1.25, 5.0],
  "gemini-1.5-flash": [0.075, 0.3],
  "deepseek-reasoner": [0.28, 0.42, 0.028],
  "deepseek-chat": [0.28, 0.42, 0.028],
  "deepseek-coder": [0.28, 0.42, 0.028],
  "llama-4-maverick": [0.35, 1.0, 0.17],
  "llama-4-scout": [0.1, 0.3],
  "llama-3.3-70b": [0.59, 0.79, 0.295],
  "qwen3-235b": [0.14, 0.8, 0.05],
  "qwen3-32b": [0.08, 0.28],
  "trinity-large": [0.25, 1.0, 0.25, 0.25],
  "trinity-mini": [0.045, 0.15, 0.045, 0.045],
  "kimi-k2": [0.5, 2.8],
  "deepseek-v3": [0.27, 1.0],
  "deepseek-r1": [0.5, 2.15, 0.35],
  "anthropic.claude-opus-5-5": [4.0, 20.0],
  "anthropic.claude-opus-5": [5.0, 25.0],
  "anthropic.claude-opus-4-8": [5.0, 25.0],
  "anthropic.claude-opus-4-7": [5.0, 25.0],
  "anthropic.claude-opus-4-6": [5.0, 25.0],
  "anthropic.claude-opus-4-5": [5.0, 25.0],
  "anthropic.claude-opus-4-1": [15.0, 75.0],
  "anthropic.claude-sonnet-5-5": [2.0, 10.0],
  "anthropic.claude-sonnet-5": [2.0, 10.0],
  "anthropic.claude-haiku-5-5": [0.1, 0.5],
  "anthropic.claude-haiku-4-5": [1.0, 5.0],
  "anthropic.claude-opus-4": [15.0, 75.0],
  "anthropic.claude-sonnet-4": [3.0, 15.0],
  "anthropic.claude-haiku-4": [0.8, 4.0],
  "anthropic.claude-3-5-sonnet": [3.0, 15.0],
  "anthropic.claude-3-5-haiku": [0.8, 4.0],
  "amazon.nova-pro": [0.8, 3.2],
  "amazon.nova-lite": [0.06, 0.24],
  "amazon.nova-micro": [0.035, 0.14],
};

// Pre-sorted longest-first so specific prefixes match before shorter ones.
const _SORTED_KEYS = Object.keys(MODEL_PRICING).sort((a, b) => b.length - a.length);

// Tier words change the price by a large factor. A model id whose unmatched remainder starts
// with one of these must not inherit the base model's price (e.g. "gpt-5.5-mini" vs "gpt-5.5").
const _TIER_WORDS = new Set([
  "mini",
  "nano",
  "micro",
  "lite",
  "light",
  "flash",
  "pro",
  "turbo",
  "plus",
  "max",
  "small",
  "medium",
  "large",
  "fast",
  "preview",
  "codex",
  "image",
  "audio",
  "realtime",
  "search",
  "live",
]);

function prefixMatches(model: string, key: string): boolean {
  if (!model.startsWith(key)) return false;
  // A key only matches at a boundary: "gpt-4" must not price "gpt-4o-nano" or "gpt-4.1-x".
  if (model.length > key.length && !"-:@/_".includes(model[key.length])) return false;
  // Skip separators, version digits and dots ("gpt-5" + ".5-mini") to reach the first word.
  const rest = model.slice(key.length).replace(/^[-:@/_.0-9]+/, "");
  const first = rest.split(/[-:@/_.0-9]/, 1)[0];
  return !_TIER_WORDS.has(first);
}

type _PriceEntry = [number, number, number?, number?];

let _runtimeRegistry: Record<string, _PriceEntry> = {};
let _sortedRuntime: string[] = [];

export function registerModelPrices(
  catalog: Record<
    string,
    | { input: number; output: number; cacheRead?: number | null; cacheWrite?: number | null }
    | _PriceEntry
  >
): void {
  for (const [model, pricing] of Object.entries(catalog)) {
    const key = model.toLowerCase();
    if (Array.isArray(pricing)) {
      _runtimeRegistry[key] = pricing as _PriceEntry;
    } else {
      _runtimeRegistry[key] = [
        pricing.input,
        pricing.output,
        pricing.cacheRead ?? undefined,
        pricing.cacheWrite ?? undefined,
      ];
    }
  }
  _sortedRuntime = Object.keys(_runtimeRegistry).sort((a, b) => b.length - a.length);
}

let _openRouterCache: Record<string, _PriceEntry> = {};
let _sortedOpenRouter: string[] = [];

export async function populateFromOpenRouter(
  apiKey: string,
  baseUrl = "https://openrouter.ai",
  timeout = 15_000
): Promise<number> {
  const url = `${baseUrl.replace(/\/$/, "")}/api/v1/models`;
  let data: { data?: unknown[] };
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    const resp = await fetch(url, {
      headers: { Authorization: `Bearer ${apiKey}`, "Content-Type": "application/json" },
      signal: controller.signal,
    });
    clearTimeout(timer);
    if (!resp.ok) return 0;
    data = (await resp.json()) as { data?: unknown[] };
  } catch {
    return 0;
  }

  let loaded = 0;
  for (const m of data.data ?? []) {
    const model = m as Record<string, unknown>;
    const rawId = String(model.id ?? "").toLowerCase();
    if (!rawId) continue;
    const pricing = model.pricing as Record<string, unknown> | undefined;
    const prompt = pricing?.prompt;
    const completion = pricing?.completion;
    if (prompt == null && completion == null) continue;
    const inPerM = parseFloat(String(prompt ?? 0)) * 1_000_000;
    const outPerM = parseFloat(String(completion ?? 0)) * 1_000_000;
    const crRaw = pricing?.cache_read ?? pricing?.cached_prompt ?? pricing?.input_cache_read;
    const cwRaw = pricing?.cache_write ?? pricing?.cache_creation ?? pricing?.input_cache_write;
    const crPerM = crRaw != null ? parseFloat(String(crRaw)) * 1_000_000 : undefined;
    const cwPerM = cwRaw != null ? parseFloat(String(cwRaw)) * 1_000_000 : undefined;
    const key = rawId.includes("/") ? rawId.split("/").slice(1).join("/") : rawId;
    _openRouterCache[key] = [inPerM, outPerM, crPerM, cwPerM];
    loaded += 1;
  }
  _sortedOpenRouter = Object.keys(_openRouterCache).sort((a, b) => b.length - a.length);
  return loaded;
}

export function estimateCost(
  model: string | undefined,
  inputTokens: number,
  outputTokens: number,
  cacheReadTokens = 0,
  cacheWriteTokens = 0
): number | undefined {
  if (!model) return undefined;

  let key = model.toLowerCase().trim();

  if (key.includes("/")) key = key.split("/").slice(1).join("/");

  function compute(rates: _PriceEntry): number {
    const M = 1_000_000;
    return (
      (inputTokens * rates[0]) / M +
      (outputTokens * rates[1]) / M +
      (cacheReadTokens * (rates[2] ?? 0)) / M +
      (cacheWriteTokens * (rates[3] ?? 0)) / M
    );
  }

  for (const prefix of _sortedRuntime) {
    if (prefixMatches(key, prefix)) return compute(_runtimeRegistry[prefix]);
  }

  for (const prefix of _SORTED_KEYS) {
    if (prefixMatches(key, prefix)) return compute(MODEL_PRICING[prefix]);
  }

  for (const prefix of _sortedOpenRouter) {
    if (key.startsWith(prefix)) return compute(_openRouterCache[prefix]);
  }

  // An unknown model has no price, and a guess would be wrong.
  return undefined;
}
