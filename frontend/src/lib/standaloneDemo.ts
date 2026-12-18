import type {
  EvalReport,
  IndexedShot,
  ProjectState,
  TimelineProject,
  TraceEvent,
} from "@/types/cutmind";

let cachedBundle: ProjectState | null = null;

async function fetchDemoBundle(): Promise<ProjectState> {
  if (cachedBundle) return structuredClone(cachedBundle);
  const res = await fetch("/demo/demo_bundle.json", { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to load bundled Vercel demo assets.");
  cachedBundle = (await res.json()) as ProjectState;
  return structuredClone(cachedBundle);
}

export async function loadStandaloneSample(): Promise<ProjectState> {
  const bundle = await fetchDemoBundle();
  return {
    project: bundle.project,
    assets: bundle.assets.map((a) => ({ ...a, status: "uploaded" })),
    shots: [],
    latest_run: null,
  };
}

export async function indexStandaloneSample(): Promise<ProjectState> {
  const bundle = await fetchDemoBundle();
  return {
    project: bundle.project,
    assets: bundle.assets.map((a) => ({ ...a, status: "indexed" })),
    shots: bundle.shots,
    latest_run: null,
  };
}

export async function streamStandaloneEdit(
  onEvent: (eventType: string, data: Record<string, unknown>) => void
): Promise<ProjectState> {
  const bundle = await fetchDemoBundle();
  const events = bundle.latest_run?.trace_events || [];

  for (const ev of events) {
    await new Promise((r) => setTimeout(r, 90));
    onEvent(ev.step_type, ev as unknown as Record<string, unknown>);
  }

  return bundle;
}

export async function searchStandaloneShots(query: string): Promise<IndexedShot[]> {
  const bundle = await fetchDemoBundle();
  const tokens = query.toLowerCase().split(/\s+/).filter((t) => t.length > 2);
  const scored = bundle.shots.map((s) => {
    const hay = `${s.summary} ${s.transcript_text} ${s.tags.join(" ")}`.toLowerCase();
    const hits = tokens.reduce((acc, tok) => acc + (hay.includes(tok) ? 1 : 0), 0);
    return { ...s, score: Number((0.25 + hits * 0.18).toFixed(2)) };
  });
  scored.sort((a, b) => (b.score || 0) - (a.score || 0));
  return scored.slice(0, 6);
}

export async function loadStandaloneEval(): Promise<EvalReport> {
  const res = await fetch("/demo/eval_report.json", { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to load bundled evaluation report.");
  return (await res.json()) as EvalReport;
}

export async function askStandaloneCopilot(
  message: string,
  timeline: TimelineProject | null,
  apiKey?: string
): Promise<{ reply: string }> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (apiKey && apiKey.trim()) headers["X-Gemini-Api-Key"] = apiKey.trim();
  const res = await fetch("/api/copilot", {
    method: "POST",
    headers,
    body: JSON.stringify({ message, timeline }),
  });
  if (!res.ok) {
    throw new Error("Copilot request failed.");
  }
  return (await res.json()) as { reply: string };
}
