import { createSession } from "@/lib/agent";

export async function POST(req: Request) {
  try {
    const profile = await req.json();
    const token = await createSession(profile);
    return Response.json({ token });
  } catch (e: any) {
    return Response.json({ error: String(e?.message ?? e) }, { status: 502 });
  }
}
