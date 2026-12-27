"use client";

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport } from "ai";
import { useEffect, useMemo, useRef, useState } from "react";

type Profile = { diet: string; allergens: string[]; city: string; budget: number };
const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"];
const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai"];
const SUGGESTIONS = ["Find me a good dosa place", "Something spicy under 300", "What's in my cart?", "Track my last order"];

function load<T>(k: string): T | null {
  try { return JSON.parse(localStorage.getItem(k) || "null"); } catch { return null; }
}

export default function Home() {
  const [token, setToken] = useState<string | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  useEffect(() => { setToken(load("genie_token")); setProfile(load("genie_profile")); }, []);
  if (!token || !profile)
    return <Login onDone={(t, p) => { localStorage.setItem("genie_token", JSON.stringify(t)); localStorage.setItem("genie_profile", JSON.stringify(p)); setToken(t); setProfile(p); }} />;
  return <Chat token={token} profile={profile} onLogout={() => { localStorage.removeItem("genie_token"); localStorage.removeItem("genie_profile"); setToken(null); setProfile(null); }} />;
}

function Login({ onDone }: { onDone: (t: string, p: Profile) => void }) {
  const [diet, setDiet] = useState("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [city, setCity] = useState("Bengaluru");
  const [budget, setBudget] = useState(500);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true); setErr("");
    try {
      const p = { diet, allergens, city, budget };
      const r = await fetch("/api/session", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(p) });
      const j = await r.json();
      if (!r.ok || !j.token) throw new Error(j.error || "Could not start a session");
      onDone(j.token, p);
    } catch (e: any) { setErr(String(e.message || e)); } finally { setBusy(false); }
  }
  return (
    <div className="login card">
      <h2 style={{ marginTop: 0 }}><b style={{ color: "var(--accent)" }}>Twiggy</b> Genie</h2>
      <p className="mute">Tell Genie about you once. It will never suggest food that breaks this.</p>
      <label>Diet</label>
      <select value={diet} onChange={(e) => setDiet(e.target.value)}>
        <option value="veg">Vegetarian</option><option value="jain">Jain</option><option value="eggetarian">Eggetarian</option><option value="nonveg">Non-veg</option>
      </select>
      <label>Allergens</label>
      <div className="chips">{ALLERGENS.map((a) => (
        <span key={a} className={"chip" + (allergens.includes(a) ? " on" : "")} onClick={() => setAllergens((s) => s.includes(a) ? s.filter((x) => x !== a) : [...s, a])}>{a.replace("_", " ")}</span>
      ))}</div>
      <label>City</label>
      <select value={city} onChange={(e) => setCity(e.target.value)}>{CITIES.map((c) => <option key={c}>{c}</option>)}</select>
      <label>Budget per order (Rs)</label>
      <input type="number" value={budget} min={0} onChange={(e) => setBudget(Number(e.target.value))} />
      {err && <p style={{ color: "var(--bad)" }}>{err}</p>}
      <p><button className="btn" disabled={busy} onClick={go}>{busy ? "Starting…" : "Start chatting"}</button></p>
    </div>
  );
}

function Chat({ token, profile, onLogout }: { token: string; profile: Profile; onLogout: () => void }) {
  const [input, setInput] = useState("");
  const [cart, setCart] = useState<any>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const transport = useMemo(
    () => new DefaultChatTransport({ api: "/api/chat", headers: { Authorization: `Bearer ${token}` }, body: { profile } }),
    [token, profile],
  );
  const { messages, sendMessage, status, error } = useChat({ transport });
  const busy = status === "submitted" || status === "streaming";

  async function refreshCart() {
    try { const r = await fetch("/api/cart", { headers: { Authorization: `Bearer ${token}` } }); if (r.ok) setCart(await r.json()); } catch {}
  }
  useEffect(() => { refreshCart(); }, []);
  useEffect(() => { if (status === "ready") refreshCart(); }, [status]);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, status]);

  const send = (t: string) => { if (t.trim() && !busy) { sendMessage({ text: t }); setInput(""); } };

  return (
    <div className="app">
      <div className="chat">
        <div className="head">
          <div><b>Genie</b> <span className="mute">· {profile.diet}{profile.allergens.length ? ` · no ${profile.allergens.join(", ")}` : ""} · {profile.city} · ₹{profile.budget}</span></div>
          <button className="btn ghost" onClick={onLogout}>New profile</button>
        </div>
        <div className="msgs">
          {messages.length === 0 && <div className="bubble bot">Hi! Tell me what you feel like eating and I'll find it, build your cart and place the order once you confirm.</div>}
          {messages.map((m) => m.parts.map((p: any, i: number) => {
            const key = `${m.id}-${i}`;
            if (p.type === "text" && p.text) return <div key={key} className={"bubble " + (m.role === "user" ? "user" : "bot")}>{p.text}</div>;
            const name = p.type === "dynamic-tool" ? p.toolName : p.type?.startsWith("tool-") ? p.type.slice(5) : null;
            if (!name) return null;
            return <ToolTrace key={key} name={name} part={p} />;
          }))}
          {busy && <div className="mute">Genie is working…</div>}
          {error && <div style={{ color: "var(--bad)" }}>Something went wrong: {String(error.message || error)}</div>}
          <div ref={endRef} />
        </div>
        {messages.length === 0 && <div className="suggest">{SUGGESTIONS.map((s) => <span key={s} className="chip" onClick={() => send(s)}>{s}</span>)}</div>}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); send(input); }}>
          <input value={input} onChange={(e) => setInput(e.target.value)} placeholder="What are you craving?" />
          <button className="btn" disabled={busy || !input.trim()}>Send</button>
        </form>
      </div>
      <div className="side">
        <h3>Your cart</h3>
        <CartPanel cart={cart} />
      </div>
    </div>
  );
}

function summarize(out: any) {
  const o = out?.structuredContent ?? (() => { try { return JSON.parse(out?.content?.[0]?.text); } catch { return out; } })();
  return o;
}

function ToolTrace({ name, part }: { name: string; part: any }) {
  const done = part.state === "output-available";
  const out = done ? summarize(part.output) : null;
  const isErr = !!out?.error || part.state === "output-error";
  const cls = !done ? "" : isErr ? "err" : "okk";
  return (
    <details className={"trace " + cls}>
      <summary>
        <span className="n">{name}</span>({Object.keys(part.input ?? {}).length ? JSON.stringify(part.input).slice(0, 80) : ""}) <span className="st">{!done ? "…running" : isErr ? `✗ ${out?.error?.code ?? "error"}` : "✓"}</span>
      </summary>
      <pre>{JSON.stringify({ input: part.input, output: out }, null, 2)}</pre>
    </details>
  );
}

function CartPanel({ cart }: { cart: any }) {
  if (!cart || cart.error) return <div className="card mute">{cart?.error ? "Cart unavailable" : "Loading…"}</div>;
  if (!cart.items?.length) return <div className="card mute">Your cart is empty.</div>;
  return (
    <div className="card">
      <div><b>{cart.restaurant_name}</b> {cart.is_open === false && <span style={{ color: "var(--bad)" }}>(closed)</span>}</div>
      {cart.items.map((l: any) => (
        <div className="line" key={l.dish_id}><span>{l.quantity}× {l.name}</span><span>₹{l.line_total_inr}</span></div>
      ))}
      <hr style={{ borderColor: "var(--line)" }} />
      <div className="line"><b>Subtotal</b><b>₹{cart.subtotal_inr}</b></div>
      {cart.eta_minutes != null && <div className="mute">ETA ~{cart.eta_minutes} min</div>}
      {(cart.warnings ?? []).map((w: string, i: number) => <div key={i} className="warn">⚠ {w}</div>)}
    </div>
  );
}
