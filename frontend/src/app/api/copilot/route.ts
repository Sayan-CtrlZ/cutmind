import { NextResponse } from "next/server";

interface CopilotBody {
  message?: string;
  timeline?: {
    aspect_ratio?: string;
    total_duration_s?: number;
    editorial_notes?: string[];
    v1_clips?: Array<{
      id: string;
      label: string;
      timeline_start_s: number;
      duration_s: number;
      rationale: string;
      zoom_punch?: number;
      audio_lead_s?: number;
    }>;
    v2_clips?: Array<{
      id: string;
      label: string;
      timeline_start_s: number;
      duration_s: number;
      rationale: string;
    }>;
  };
}

export async function POST(req: Request) {
  try {
    const body = (await req.json()) as CopilotBody;
    const message = (body.message || "").trim();
    if (!message) {
      return NextResponse.json({ detail: "Message is required." }, { status: 400 });
    }

    const headerKey = req.headers.get("x-gemini-api-key") || "";
    const apiKey = (headerKey || process.env.GEMINI_API_KEY || process.env.GOOGLE_API_KEY || "").trim();
    const timeline = body.timeline;

    if (apiKey) {
      const model = process.env.GEMINI_DIRECTOR_MODEL || "gemini-3.8-flash";
      const systemPrompt =
        "You are CutMind Director, an agentic video editor. Answer concisely using exact clip timestamps, rationales, and B-roll/J-cut details from the provided Timeline JSON. If the user asks to re-render custom uploads or compile FFmpeg, note that live re-rendering requires connecting a FastAPI+FFmpeg backend URL in Config.";
      const res = await fetch(
        `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${encodeURIComponent(apiKey)}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            systemInstruction: { parts: [{ text: systemPrompt }] },
            contents: [
              {
                role: "user",
                parts: [
                  {
                    text: `Timeline JSON:\n${JSON.stringify(timeline || {}, null, 2)}\n\nUser question: ${message}`,
                  },
                ],
              },
            ],
          }),
        }
      );

      if (res.ok) {
        const data = (await res.json()) as {
          candidates?: Array<{ content?: { parts?: Array<{ text?: string }> } }>;
        };
        const reply =
          data.candidates?.[0]?.content?.parts
            ?.map((p) => p.text || "")
            .join("")
            .trim() || "Reviewed timeline state.";
        return NextResponse.json({ reply, mode: "gemini_serverless" });
      }
    }

    const v1Summary = (timeline?.v1_clips || [])
      .map(
        (c) =>
          `${c.label} (${c.timeline_start_s.toFixed(1)}s, ${c.duration_s.toFixed(1)}s): ${c.rationale}`
      )
      .join(" | ");
    const v2Summary = (timeline?.v2_clips || [])
      .map((c) => `${c.label} at ${c.timeline_start_s.toFixed(1)}s (${c.rationale})`)
      .join(" | ");

    const reply =
      v1Summary || v2Summary
        ? `Standalone Demo mode (attach a FastAPI+FFmpeg backend in Config for live re-renders). Editorial rationale — ${
            (timeline?.editorial_notes || []).join("; ") || "Clean narrative spine"
          }. V1: ${v1Summary || "none"}. V2: ${v2Summary || "none"}.`
        : "Load the Sample project and run Cut first so I can explain specific timeline decisions.";

    return NextResponse.json({ reply, mode: "standalone_demo" });
  } catch (err) {
    console.error("Copilot route error:", err);
    return NextResponse.json({ detail: "Failed to process Copilot request." }, { status: 500 });
  }
}
