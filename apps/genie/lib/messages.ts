import type { UIMessage } from "ai";
import type { LogEntry } from "./gate";

/** Rebuild the ordered log (user turns + finished tool calls) from the chat history the browser sends. */
export function logFromMessages(messages: UIMessage[]): LogEntry[] {
  const log: LogEntry[] = [];
  for (const m of messages) {
    if (m.role === "user") {
      const text = m.parts.filter((p: any) => p.type === "text").map((p: any) => p.text).join(" ");
      log.push({ kind: "user", text });
    } else if (m.role === "assistant") {
      for (const p of m.parts as any[]) {
        const name = p.type === "dynamic-tool" ? p.toolName : p.type?.startsWith("tool-") ? p.type.slice(5) : null;
        if (name && p.state === "output-available") log.push({ kind: "tool", name, input: p.input, output: p.output });
      }
    }
  }
  return log;
}
