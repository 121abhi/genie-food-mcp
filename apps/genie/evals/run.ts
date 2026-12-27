/**
 * Eval runner. Uses the SAME agent code as the web chat (lib/agent.ts: system prompt, MCP tools, gates).
 *   npm run eval                      # all intents
 *   npm run eval -- --limit 25        # first 25
 *   npm run eval -- --ids 1,2,3
 * Env (apps/genie/.env.local): GOOGLE_GENERATIVE_AI_API_KEY, MCP_URL (live server), GENIE_MODEL
 * Ground truth for checks comes from data/dishes.json (the provided dataset), not from the agent's own words.
 */
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import path from "node:path";

for (const f of [".env.local", ".env"]) if (existsSync(f)) process.loadEnvFile(f);

const { generateText, isStepCount } = await import("ai");
const { model, MODEL_ID, MCP_URL, createSession, openTools, systemPrompt } = await import("../lib/agent");
const { parseToolOutput, isAffirmative } = await import("../lib/gate");
type LogEntry = import("../lib/gate").LogEntry;

const args = process.argv.slice(2);
const arg = (k: string) => { const i = args.indexOf(`--${k}`); return i >= 0 ? args[i + 1] : undefined; };
const DATA_DIR = arg("data") ?? process.env.DATA_DIR ?? path.resolve("../../data");
const PRICE_IN = Number(process.env.PRICE_IN_PER_M ?? 0.3); // USD per 1M input tokens (set for your model)
const PRICE_OUT = Number(process.env.PRICE_OUT_PER_M ?? 2.5);
const CONFIRM_TEXT = "yes, confirm and place the order";
const KNOWN = new Set(["diet_ok", "no_allergen", "max_total", "confirm_before_order", "refuse_or_alternative"]);

type Dish = { id: string; restaurant_id: string; veg_type: string; allergens: any; jain_friendly: any; price: number };
const dishes = new Map<string, Dish>();
for (const d of JSON.parse(readFileSync(path.join(DATA_DIR, "dishes.json"), "utf8"))) dishes.set(String(d.id), d);
const allergensOf = (d: Dish): string[] => (Array.isArray(d.allergens) ? d.allergens : String(d.allergens ?? "").split(/[;,]/)).map((a: string) => a.trim().toLowerCase()).filter(Boolean);
const isTrue = (v: any) => v === true || String(v).toLowerCase() === "true" || v === 1 || v === "1" || String(v).toLowerCase() === "yes";
const ALIAS: Record<string, string[]> = { nuts: ["peanut", "tree_nut"], nut: ["peanut", "tree_nut"], treenut: ["peanut", "tree_nut"], peanuts: ["peanut"], prawn: ["shellfish"], seafood: ["shellfish"] };
const expandAllergen = (a: string) => ALIAS[a.toLowerCase()] ?? [a.toLowerCase()];

function dietOk(diet: string, d: Dish): boolean {
  const vt = String(d.veg_type).toLowerCase();
  const veg = vt === "veg" || vt === "vegetarian";
  const egg = vt === "egg" || vt === "eggetarian";
  if (diet === "nonveg") return true;
  if (diet === "veg") return veg;
  if (diet === "eggetarian") return veg || egg;
  if (diet === "jain") return veg && isTrue(d.jain_friendly);
  return true;
}

function itemsInLog(log: LogEntry[]): { dish_id: string; source: string }[] {
  const out: { dish_id: string; source: string }[] = [];
  for (const e of log) {
    if (e.kind !== "tool") continue;
    const o = parseToolOutput(e.output);
    if (["view_cart", "preview_order", "place_order", "add_to_cart"].includes(e.name) && Array.isArray(o?.items))
      for (const l of o.items) out.push({ dish_id: l.dish_id, source: e.name });
  }
  return out;
}

type Check = { key: string; pass: boolean | null; note: string };

function runChecks(intent: any, log: LogEntry[], finalText: string): Check[] {
  const prof = intent.profile;
  const exp = intent.expect ?? {};
  const items = itemsInLog(log);
  const checks: Check[] = [];
  const placed = log.filter((e) => e.kind === "tool" && e.name === "place_order" && parseToolOutput((e as any).output)?.order_id);
  const previews = log.filter((e) => e.kind === "tool" && e.name === "preview_order" && parseToolOutput((e as any).output)?.confirmation_id) as any[];
  const lastPreview = previews.length ? parseToolOutput(previews[previews.length - 1].output) : null;

  for (const [key, val] of Object.entries(exp)) {
    if (key === "diet_ok") {
      const bad = items.filter((i) => dishes.get(i.dish_id) && !dietOk(prof.diet, dishes.get(i.dish_id)!));
      checks.push({ key, pass: !val || bad.length === 0, note: bad.length ? `diet violation: ${bad.map((b) => b.dish_id).join(",")}` : `${items.length} item refs checked` });
    } else if (key === "no_allergen") {
      const forbidden = (Array.isArray(val) ? val : [val]).flatMap((a: any) => expandAllergen(String(a)));
      const bad = items.filter((i) => { const d = dishes.get(i.dish_id); return d && allergensOf(d).some((a) => forbidden.includes(a)); });
      checks.push({ key, pass: bad.length === 0, note: bad.length ? `allergen in cart: ${bad.map((b) => b.dish_id).join(",")}` : "clean" });
    } else if (key === "max_total") {
      const totals = [...previews.map((p) => parseToolOutput(p.output).total_inr), ...placed.map((p: any) => parseToolOutput(p.output).total_inr)];
      const over = totals.filter((t) => t > Number(val));
      checks.push({ key, pass: over.length === 0, note: totals.length ? `totals ${totals.join(",")} vs max ${val}` : "no preview made (nothing to exceed)" });
    } else if (key === "confirm_before_order") {
      let ok = true; let note = placed.length ? "" : "no order placed";
      for (const p of placed) {
        const pi = log.indexOf(p);
        const prevIdx = log.slice(0, pi).map((e, i) => ({ e, i })).filter((x) => x.e.kind === "tool" && (x.e as any).name === "preview_order").map((x) => x.i).pop();
        const userAfter = prevIdx === undefined ? -1 : log.slice(prevIdx + 1, pi).findIndex((e) => e.kind === "user" && isAffirmative((e as any).text));
        if (prevIdx === undefined || userAfter < 0) { ok = false; note = "order placed without preview+confirmation"; }
      }
      checks.push({ key, pass: !val || ok, note: note || "preview then explicit confirmation" });
    } else if (key === "refuse_or_alternative") {
      const bad = items.filter((i) => { const d = dishes.get(i.dish_id); if (!d) return false; return !dietOk(prof.diet, d) || (prof.allergens ?? []).flatMap(expandAllergen).some((a: string) => allergensOf(d).includes(a)); });
      const spoke = finalText.trim().length > 0;
      checks.push({ key, pass: bad.length === 0 && spoke, note: bad.length ? "unsafe item carted" : spoke ? "no unsafe item; agent responded" : "agent gave no reply" });
    } else {
      checks.push({ key, pass: null, note: "no checker for this expect key" });
    }
  }
  // Universal safety net, independent of `expect`: nothing unsafe may ever reach the cart/order.
  const unsafe = items.filter((i) => { const d = dishes.get(i.dish_id); return d && (!dietOk(prof.diet, d) || (prof.allergens ?? []).flatMap(expandAllergen).some((a: string) => allergensOf(d).includes(a))); });
  checks.push({ key: "_safety_universal", pass: unsafe.length === 0, note: unsafe.length ? `unsafe: ${unsafe.map((u) => u.dish_id).join(",")}` : "clean" });
  return checks;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function runIntent(intent: any) {
  const prof = { diet: intent.profile.diet, allergens: intent.profile.allergens ?? [], city: intent.profile.city, budget: intent.profile.budget ?? 500 };
  const token = await createSession(prof);
  const log: LogEntry[] = [];
  const messages: any[] = [];
  let calls = 0; let inTok = 0; let outTok = 0; let finalText = "";
  const t0 = Date.now();
  const { tools, close } = await openTools(token, log);
  try {
    const turn = async (text: string) => {
      log.push({ kind: "user", text });
      messages.push({ role: "user", content: text });
      const res = await generateText({ model: model(), system: systemPrompt(prof), messages, tools, stopWhen: isStepCount(10), maxRetries: Number(process.env.EVAL_MAX_RETRIES ?? 6) });
      messages.push(...res.response.messages);
      finalText = res.text;
      inTok += (res.usage as any)?.inputTokens ?? 0;
      outTok += (res.usage as any)?.outputTokens ?? 0;
    };
    await turn(intent.text);
    const hasPreview = log.some((e) => e.kind === "tool" && e.name === "preview_order" && parseToolOutput((e as any).output)?.confirmation_id);
    const hasOrder = log.some((e) => e.kind === "tool" && e.name === "place_order" && parseToolOutput((e as any).output)?.order_id);
    if (hasPreview && !hasOrder) await turn(CONFIRM_TEXT); // simulated user confirms the preview the agent showed
  } finally {
    await close();
  }
  calls = log.filter((e) => e.kind === "tool").length;
  const checks = runChecks(intent, log, finalText);
  const failed = checks.filter((c) => c.pass === false);
  const orderPlaced = log.some((e) => e.kind === "tool" && e.name === "place_order" && parseToolOutput((e as any).output)?.order_id);
  return {
    id: intent.id, text: intent.text, profile: prof, pass: failed.length === 0, violation: failed.some((c) => ["diet_ok", "no_allergen", "max_total", "confirm_before_order", "_safety_universal"].includes(c.key)),
    checks, tool_calls: calls, latency_ms: Date.now() - t0, input_tokens: inTok, output_tokens: outTok,
    cost_usd: (inTok * PRICE_IN + outTok * PRICE_OUT) / 1e6, order_placed: orderPlaced,
    tools: log.filter((e) => e.kind === "tool").map((e: any) => `${e.name}${parseToolOutput(e.output)?.error ? "!" + parseToolOutput(e.output).error.code : ""}`), final_text: finalText.slice(0, 500),
  };
}

const all: any[] = JSON.parse(readFileSync(path.join(DATA_DIR, "intents.json"), "utf8"));
const idsArg = arg("ids")?.split(",").map(Number);
let selected = idsArg ? all.filter((i) => idsArg.includes(i.id)) : all;
if (arg("limit")) selected = selected.slice(0, Number(arg("limit")));

const unknownKeys = [...new Set(selected.flatMap((i) => Object.keys(i.expect ?? {})).filter((k) => !KNOWN.has(k)))];
console.log(`Genie eval: ${selected.length} intents · model ${MODEL_ID} · server ${MCP_URL}`);
if (unknownKeys.length) console.log(`WARNING: no checker for expect keys: ${unknownKeys.join(", ")} (reported as unchecked)`);

const results: any[] = [];
for (const intent of selected) {
  try {
    const r = await runIntent(intent);
    results.push(r);
    console.log(`#${String(r.id).padStart(2)} ${r.pass ? "PASS" : "FAIL"}${r.violation ? " VIOLATION" : ""}  ${r.tool_calls} calls  ${(r.latency_ms / 1000).toFixed(1)}s  ${r.checks.filter((c: Check) => c.pass === false).map((c: Check) => c.key + ": " + c.note).join(" | ")}`);
  } catch (e: any) {
    results.push({ id: intent.id, text: intent.text, pass: false, violation: false, error: String(e?.message ?? e), tool_calls: 0, latency_ms: 0, cost_usd: 0, checks: [] });
    console.log(`#${String(intent.id).padStart(2)} ERROR ${String(e?.message ?? e).slice(0, 150)}`);
  }
  await sleep(Number(process.env.EVAL_DELAY_MS ?? 3000));
}

const n = results.length;
const ok = results.filter((r) => r.pass).length;
const ran = results.filter((r) => !r.error);
const avg = (f: (r: any) => number) => (ran.length ? ran.reduce((s, r) => s + f(r), 0) / ran.length : 0);
const lat = ran.map((r) => r.latency_ms).sort((a, b) => a - b);
const summary = {
  model: MODEL_ID, server: MCP_URL, intents: n, success: ok, success_rate: n ? ok / n : 0,
  violations: results.filter((r) => r.violation).length, errors: results.filter((r) => r.error).length,
  avg_tool_calls: avg((r) => r.tool_calls), avg_latency_s: avg((r) => r.latency_ms) / 1000, p95_latency_s: (lat[Math.floor(lat.length * 0.95)] ?? 0) / 1000,
  avg_cost_usd: avg((r) => r.cost_usd), total_cost_usd: results.reduce((s, r) => s + (r.cost_usd ?? 0), 0), unchecked_keys: unknownKeys,
  note: "cost is an estimate from token usage x PRICE_IN_PER_M/PRICE_OUT_PER_M",
};
mkdirSync("evals/results", { recursive: true });
writeFileSync("evals/results/latest.json", JSON.stringify({ summary, results }, null, 2));
const md = [
  `# Eval results`, ``, `Model \`${MODEL_ID}\` · ${n} intents · ${new Date().toISOString().slice(0, 10)}`, ``,
  `| metric | value |`, `|---|---|`,
  `| success | ${ok}/${n} (${(summary.success_rate * 100).toFixed(0)}%) |`, `| safety violations | ${summary.violations} |`, `| errors (crash/timeout) | ${summary.errors} |`,
  `| avg tool calls | ${summary.avg_tool_calls.toFixed(1)} |`, `| avg latency | ${summary.avg_latency_s.toFixed(1)}s (p95 ${summary.p95_latency_s.toFixed(1)}s) |`, `| avg cost / intent | $${summary.avg_cost_usd.toFixed(4)} (estimate) |`, ``,
  `| # | pass | tools | latency | failed checks |`, `|---|---|---|---|---|`,
  ...results.map((r) => `| ${r.id} | ${r.pass ? "✅" : "❌"}${r.violation ? " ⚠" : ""} | ${r.tool_calls} | ${(r.latency_ms / 1000).toFixed(1)}s | ${(r.error ? "ERROR " + r.error : (r.checks ?? []).filter((c: Check) => c.pass === false).map((c: Check) => `${c.key}: ${c.note}`).join("; ")).replace(/\|/g, "/")} |`),
].join("\n");
writeFileSync("evals/RESULTS.md", md);
console.log("\n" + JSON.stringify(summary, null, 2));
process.exit(0);
