import { convertToModelMessages, createUIMessageStreamResponse, isStepCount, streamText, toUIMessageStream, type UIMessage } from "ai";
import { model, openTools, systemPrompt } from "@/lib/agent";
import { logFromMessages } from "@/lib/messages";

export const maxDuration = 120;

export async function POST(req: Request) {
  const token = req.headers.get("authorization")?.replace(/^Bearer\s+/i, "");
  if (!token) return new Response("Missing token", { status: 401 });
  const { messages, profile }: { messages: UIMessage[]; profile?: any } = await req.json();

  const log = logFromMessages(messages);
  const { tools, close } = await openTools(token, log);

  const result = streamText({
    model: model(),
    system: systemPrompt(profile),
    messages: await convertToModelMessages(messages),
    tools,
    stopWhen: isStepCount(10),
    onFinish: async () => {
      await close();
    },
    onError: async () => {
      await close();
    },
  });

  return createUIMessageStreamResponse({ stream: toUIMessageStream({ stream: result.stream }) });
}
