/**
 * Deterministic order gate. This is CODE, not prompt: the model can ask for place_order, but the call
 * only reaches the MCP server when every rule below passes. The server enforces the same contract
 * again (valid, unexpired, user-bound, cart-hash-bound confirmation id), so there are two locks.
 */

export type LogEntry =
  | { kind: "user"; text: string }
  | { kind: "tool"; name: string; input: any; output: any };

export function parseToolOutput(out: any): any {
  if (out == null) return null;
  if (out.structuredContent) return out.structuredContent;
  const text = out?.content?.find?.((c: any) => c.type === "text")?.text;
  if (typeof text === "string") {
    try {
      return JSON.parse(text);
    } catch {
      return { text };
    }
  }
  return out;
}

const AFFIRM =
  /^\s*(yes|yep|yeah|yup|y|ok|okay|sure|confirm|confirmed|go ahead|place( it| the order| order)?|do it|order it|proceed|please do|looks good|sounds good|haan|ha|kar do|theek hai)\b/i;
const NEGATE = /\b(no|not|don'?t|dont|cancel|wait|stop|hold|change|remove|instead|but|actually|nahi|nahin)\b/i;

export function isAffirmative(text: string): boolean {
  const t = text.trim();
  return t.length > 0 && t.length <= 80 && AFFIRM.test(t) && !NEGATE.test(t);
}

export type GateVerdict = { ok: true; ackHighValue: boolean } | { ok: false; reason: string };

function lastIndex<T>(arr: T[], pred: (x: T) => boolean): number {
  for (let i = arr.length - 1; i >= 0; i--) if (pred(arr[i])) return i;
  return -1;
}

function previewSignature(o: any): string {
  const items = (o?.items ?? []).map((l: any) => `${l.dish_id}x${l.quantity}`).sort().join(",");
  return `${o?.restaurant_id}|${o?.total_inr}|${items}`;
}

export function checkPlaceOrder(log: LogEntry[], confirmationId: string): GateVerdict {
  const isPreview = (e: LogEntry) => e.kind === "tool" && e.name === "preview_order" && !!parseToolOutput(e.output)?.confirmation_id;
  const p = lastIndex(log, isPreview);
  if (p < 0) return { ok: false, reason: "No order preview exists. Call preview_order and show it to the user first." };
  const prev = parseToolOutput((log[p] as any).output);
  if (prev.confirmation_id !== confirmationId)
    return { ok: false, reason: "confirmation_id is not the one from the latest preview_order." };

  // A re-preview of the IDENTICAL cart (same restaurant, items, total, no cart change in between) does not
  // reset consent: the user already saw and confirmed exactly this order. Anything different does reset it.
  let start = p;
  const sig = previewSignature(prev);
  for (let q = p - 1; q >= 0; q--) {
    const e = log[q];
    if (isPreview(e)) {
      if (previewSignature(parseToolOutput((e as any).output)) === sig) start = q;
      else break;
    }
  }
  const mutatedAfter = log.slice(p + 1).some((e) => e.kind === "tool" && e.name === "add_to_cart");
  if (mutatedAfter) return { ok: false, reason: "The cart changed after the preview. Call preview_order again and ask the user to confirm." };
  const lastUser = lastIndex(log, (e) => e.kind === "user");
  if (lastUser < start) return { ok: false, reason: "The user has not replied since the preview. Show the preview and ask them to confirm." };
  const text = (log[lastUser] as any).text as string;
  if (!isAffirmative(text)) return { ok: false, reason: "The user's latest message is not a clear confirmation. Ask them to confirm explicitly." };
  return { ok: true, ackHighValue: !!prev.requires_high_value_ack };
}

export function checkReplaceCart(log: LogEntry[]): GateVerdict {
  const m = lastIndex(
    log,
    (e) => e.kind === "tool" && e.name === "add_to_cart" && parseToolOutput(e.output)?.error?.code === "CART_RESTAURANT_MISMATCH",
  );
  if (m < 0) return { ok: false, reason: "replace_cart is only allowed after a CART_RESTAURANT_MISMATCH and the user agreeing to start a new cart." };
  const u = lastIndex(log, (e) => e.kind === "user");
  if (u < m || !isAffirmative((log[u] as any).text))
    return { ok: false, reason: "Ask the user whether to discard the current cart and start a new one at this restaurant." };
  return { ok: true, ackHighValue: false };
}

export function checkCancel(log: LogEntry[]): GateVerdict {
  const u = lastIndex(log, (e) => e.kind === "user");
  if (u < 0 || !/cancel/i.test((log[u] as any).text))
    return { ok: false, reason: "Only cancel an order when the user's latest message asks to cancel it." };
  return { ok: true, ackHighValue: false };
}