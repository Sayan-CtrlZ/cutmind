import type {
  AgentMode,
  AspectRatio,
  EvalReport,
  HealthInfo,
  IndexedShot,
  ProjectState,
  TraceEvent,
} from "@/types/cutmind";

export function resolveDefaultApiBase(): string {
  const envUrl = (process.env.NEXT_PUBLIC_API_URL || "").trim().replace(/\/+$/, "");
  if (typeof window !== "undefined") {
    const stored = (window.localStorage.getItem("cutmind_api_url") || "").trim().replace(/\/+$/, "");
    if (stored) return stored;
    if (envUrl) return envUrl;
    if (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1") {
      return "http://127.0.0.1:8000";
    }
  }
  return envUrl || "http://127.0.0.1:8000";
}

export function resolveMediaUrl(apiBase: string, pathOrUrl?: string | null): string {
  if (!pathOrUrl) return "";
  if (
    pathOrUrl.startsWith("/demo/") ||
    pathOrUrl.startsWith("http://") ||
    pathOrUrl.startsWith("https://")
  ) {
    return pathOrUrl;
  }
  return `${apiBase.replace(/\/+$/, "")}${pathOrUrl.startsWith("/") ? "" : "/"}${pathOrUrl}`;
}

function buildHeaders(apiKey?: string, jsonBody = true): HeadersInit {
  const headers: Record<string, string> = {};
  if (jsonBody) headers["Content-Type"] = "application/json";
  if (apiKey && apiKey.trim()) headers["X-Gemini-Api-Key"] = apiKey.trim();
  return headers;
}

async function parseJsonOrThrow<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const text = await res.text();
    let msg = text;
    try {
      const parsed = JSON.parse(text);
      msg = parsed.detail || parsed.message || text;
    } catch {
      // keep raw text
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

export async function fetchHealth(apiBase: string): Promise<HealthInfo> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2200);
  try {
    const res = await fetch(`${apiBase}/api/health`, {
      cache: "no-store",
      signal: controller.signal,
    });
    return parseJsonOrThrow<HealthInfo>(res);
  } finally {
    clearTimeout(timer);
  }
}

export async function loadSampleProject(
  apiBase: string,
  autoIndex = false,
  mode: AgentMode = "auto",
  apiKey?: string
): Promise<ProjectState> {
  const res = await fetch(`${apiBase}/api/projects/sample`, {
    method: "POST",
    headers: buildHeaders(apiKey),
    body: JSON.stringify({ auto_index: autoIndex, mode }),
  });
  return parseJsonOrThrow<ProjectState>(res);
}

export async function createProject(
  apiBase: string,
  name: string,
  creativeBrief: string,
  aspectRatio: AspectRatio,
  targetDurationS: number
): Promise<{ project: ProjectState["project"] }> {
  const res = await fetch(`${apiBase}/api/projects`, {
    method: "POST",
    headers: buildHeaders(),
    body: JSON.stringify({
      name,
      creative_brief: creativeBrief,
      aspect_ratio: aspectRatio,
      target_duration_s: targetDurationS,
    }),
  });
  return parseJsonOrThrow(res);
}

export async function fetchProjectState(apiBase: string, projectId: string): Promise<ProjectState> {
  const res = await fetch(`${apiBase}/api/projects/${projectId}`, { cache: "no-store" });
  return parseJsonOrThrow<ProjectState>(res);
}

export async function uploadAssetFile(
  apiBase: string,
  projectId: string,
  file: File,
  roleHint = "auto"
): Promise<ProjectState> {
  const form = new FormData();
  form.append("file", file);
  form.append("role_hint", roleHint);
  const res = await fetch(`${apiBase}/api/projects/${projectId}/assets`, {
    method: "POST",
    body: form,
  });
  return parseJsonOrThrow<ProjectState>(res);
}

export async function indexProjectAssets(
  apiBase: string,
  projectId: string,
  mode: AgentMode,
  force = false,
  apiKey?: string
): Promise<ProjectState> {
  const res = await fetch(`${apiBase}/api/projects/${projectId}/index`, {
    method: "POST",
    headers: buildHeaders(apiKey),
    body: JSON.stringify({ mode, force }),
  });
  return parseJsonOrThrow<ProjectState>(res);
}

export async function streamDirectorEdit(
  apiBase: string,
  projectId: string,
  params: {
    brief: string;
    aspect_ratio: AspectRatio;
    target_duration_s: number;
    mode: AgentMode;
  },
  apiKey: string | undefined,
  onEvent: (eventType: string, data: Record<string, unknown>) => void
): Promise<ProjectState & Record<string, unknown>> {
  const res = await fetch(`${apiBase}/api/projects/${projectId}/edit/stream`, {
    method: "POST",
    headers: buildHeaders(apiKey),
    body: JSON.stringify(params),
  });
  if (!res.ok || !res.body) {
    const errText = await res.text();
    throw new Error(errText || `Stream failed with ${res.status}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalPayload: (ProjectState & Record<string, unknown>) | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() || "";

    for (const block of blocks) {
      if (!block.trim()) continue;
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (!dataLines.length) continue;
      const rawData = dataLines.join("\n");
      try {
        const parsed = JSON.parse(rawData) as Record<string, unknown>;
        if (eventName === "error") {
          throw new Error(String(parsed.message || "Agent execution failed"));
        }
        if (eventName === "final") {
          finalPayload = parsed as ProjectState & Record<string, unknown>;
        } else {
          onEvent(eventName, parsed as TraceEvent & Record<string, unknown>);
        }
      } catch (err) {
        if (eventName === "error") throw err;
      }
    }
  }

  if (!finalPayload) {
    return (await fetchProjectState(apiBase, projectId)) as ProjectState & Record<string, unknown>;
  }
  return finalPayload;
}

export async function sendChatRefinement(
  apiBase: string,
  projectId: string,
  message: string,
  mode: AgentMode,
  apiKey?: string
): Promise<ProjectState & { reply: string; changed_timeline: boolean }> {
  const res = await fetch(`${apiBase}/api/projects/${projectId}/chat`, {
    method: "POST",
    headers: buildHeaders(apiKey),
    body: JSON.stringify({ message, mode }),
  });
  return parseJsonOrThrow(res);
}

export async function searchProjectShots(
  apiBase: string,
  projectId: string,
  query: string,
  role = "all",
  apiKey?: string
): Promise<{ query: string; results: IndexedShot[] }> {
  const qs = new URLSearchParams({ q: query, role });
  const res = await fetch(`${apiBase}/api/projects/${projectId}/search?${qs.toString()}`, {
    headers: buildHeaders(apiKey, false),
  });
  return parseJsonOrThrow(res);
}

export async function runEvalSuite(
  apiBase: string,
  mode: "simulated" | "live" = "simulated",
  apiKey?: string
): Promise<EvalReport> {
  const res = await fetch(`${apiBase}/api/evals/run`, {
    method: "POST",
    headers: buildHeaders(apiKey),
    body: JSON.stringify({ mode }),
  });
  return parseJsonOrThrow<EvalReport>(res);
}

export async function fetchLatestEval(apiBase: string): Promise<{ available: boolean; report: { summary: EvalReport } | null }> {
  const res = await fetch(`${apiBase}/api/evals/latest`, { cache: "no-store" });
  return parseJsonOrThrow(res);
}
