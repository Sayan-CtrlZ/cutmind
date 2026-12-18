# CutMind

An agentic multimodal video editor that indexes raw multi-take footage, plans story beats via stateful timeline tools, verifies compiled edits with a multimodal critic loop, and exports deterministic FFmpeg renders.

---

## Overview

Direct prompt-to-FFmpeg generation breaks quickly on multi-clip timelines: language models hallucinate timestamps, break audio-video synchronization across overlays, and leave no inspectable structure for revision.

CutMind models video editing the way human editors work:

1. **DSP-Grounded Multimodal Indexing**: Extracts deterministic acoustic silence windows (`silencedetect`) and optical scene transitions via FFmpeg, then anchors Gemini 3.8 Flash structured video understanding (`ClipAnalysisSchema`) and `gemini-embedding-2` multimodal shot vectors in SQLite (`SHA-256` content-cached).
2. **Non-Destructive Timeline Graph (EDL)**: Represents edits as a strongly typed Pydantic v2 multi-track timeline (`V1` A-roll spine, `V2` B-roll cutaways, `A1` J/L-cut audio offsets, `T1` synced captions) with immutable snapshot history for undo and per-cut editorial rationale.
3. **Tool-Calling Director & Supervising Critic**: An agentic loop executes 12 typed timeline tools over Server-Sent Events (`thought`, `tool_call`, `tool_result`, `timeline_update`). Before finalizing, CutMind renders the draft MP4, builds a 6-frame storyboard grid, and runs deterministic + visual critique—triggering an automatic refinement pass if craft metrics or visual pacing fall below threshold (`85/100`).
4. **Deterministic FFmpeg DAG Compiler**: Translates any valid timeline into an FFmpeg `filter_complex` graph supporting `16:9` and `9:16` framing, digital `zoom_punch` jump-cut masking, `adelay`/`amix` J/L-cuts, `overlay` B-roll cutaways, and burned `.srt` captions.

---

## Interface Snapshots

### Studio Workbench, Multi-Track Timeline & Live Agent Trace

Inspects raw multi-take clips (`Retake`, `Dead Air`, `A-Roll`, `B-Roll`), assembles the non-destructive `V2`/`V1`/`A1`/`T1` timeline, and exposes every cut's editorial rationale alongside the Director reasoning trace and Critic score.

![CutMind Studio Workbench](docs/screenshots/studio-workbench.png)

### Multimodal Critic Storyboard & Conversational Copilot

Extracts a 6-frame timestamped storyboard from the compiled MP4 for visual verification and supports conversational refinement (`9:16` vertical reframe, B-roll swaps, punch-ins, and rationale Q&A).

![CutMind Critic Storyboard](docs/screenshots/critic-storyboard.png)

### Timeline Craft Telemetry & AI Evaluation Suite

Tracks raw-to-final compression ratio, B-roll coverage percentage, unmasked jump cuts, J/L-cuts, speaking pace (`WPM`), compiled FFmpeg `filter_complex` DAG, and reproducible end-to-end benchmark scores.

![CutMind Evaluation Telemetry](docs/screenshots/evals-telemetry.png)

---

## System Architecture

```text
Raw Clips (.mp4/.mov)
  ├── FFmpeg DSP Anchors (silencedetect + optical scene cuts)
  └── Gemini 3.8 Flash Files API (ClipAnalysisSchema) + Gemini Embedding 2
          │
          ▼
   SQLite Shot & Vector Index (SHA-256 cached)
          │
          ▼
   Director Agent (12 NLE Tools + ThinkingConfig + SSE Trace)
          │
          ▼
   Pydantic Timeline Graph (V1, V2, A1 J/L-Cuts, T1)
          │
          ▼
   FFmpeg filter_complex DAG Compiler ──► Draft .mp4 + 6-Frame Storyboard
          │                                       │
          └──── Refinement Pass (< 85/100) ◄──────┴── Supervising Critic
```

### Runtime Modes

| Mode | Condition | Video Processing & Agent Execution |
| :--- | :--- | :--- |
| **Full-Stack Mode** | FastAPI + FFmpeg backend running locally or via `NEXT_PUBLIC_API_URL` | Live `gemini-3.8-flash` / `gemini-embedding-2` (or deterministic `simulated` mode), real FFmpeg rendering, file uploads, SQLite persistence, and SSE streaming. |
| **Standalone Vercel Mode** | Next.js frontend deployed without an external backend URL | Serves the bundled 3-clip studio showcase, pre-rendered FFmpeg output, storyboard, and eval telemetry from `public/demo/`, paired with `/api/copilot` serverless Gemini Q&A. |

---

## Repository Structure

```text
cutmind/
├── backend/
│   ├── app/
│   │   ├── agent/          # Director tool-calling loop, 12 NLE tools, Critic audit
│   │   ├── api/            # FastAPI REST + SSE routes and request schemas
│   │   ├── indexer/        # Gemini Files API indexing + Gemini Embedding 2 search
│   │   ├── media/          # Portable FFmpeg probing, silence/scene DSP, sample pack
│   │   ├── timeline/       # Pydantic EDL models, TimelineEngine, FFmpeg DAG compiler
│   │   ├── config.py
│   │   ├── db.py           # SQLite store (projects, assets, shots, runs, trace, evals)
│   │   └── main.py
│   ├── evals/
│   │   └── run_evals.py    # Automated evaluation benchmark suite
│   ├── tests/
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── public/demo/        # Bundled standalone Vercel showcase assets
│   ├── src/
│   │   ├── app/
│   │   │   ├── api/copilot/route.ts
│   │   │   └── page.tsx
│   │   ├── components/     # shadcn/ui studio components (MediaPool, TimelineEditor, InspectorPanel)
│   │   ├── lib/            # API client, SSE parser, standalone demo adapter
│   │   └── types/
│   ├── components.json
│   └── package.json
├── docs/
│   ├── architecture.md
│   ├── deployment.md
│   └── screenshots/
└── render.yaml
```

---

## Local Setup

### Prerequisites

- Python `3.12+`
- Node.js `20+` and `npm`
- FFmpeg (optional on PATH; `imageio-ffmpeg` bundles a portable FFmpeg binary inside the Python environment)
- Optional: `GEMINI_API_KEY` from Google AI Studio for live Gemini 3.8 Flash and Gemini Embedding 2 calls

### 1. Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. Click **Sample** to generate and load the 3-clip multi-take studio pack, **Index** to run shot/silence/retake segmentation, and **Run Cut** to execute the Director and FFmpeg compiler.

To run with live Gemini models, set `GEMINI_API_KEY` in `.env` or enter it in the in-app **Config** dialog.

---

## Tests and Evaluation Benchmarks

```bash
cd backend
pytest -v
python -m evals.run_evals
```

The evaluation suite (`backend/evals/run_evals.py`) verifies three benchmark scenarios:

1. **Multi-Take Retake Cleanup & Editorial Craft**: verifies exclusion of Take 1 stumbles and `1.8s` dead air, placement of the strongest hook first, `0` unmasked jump cuts, B-roll coverage `>= 18%`, J/L-cut audio overlap, synced captions, Critic approval (`>= 85/100`), and valid MP4 compilation.
2. **Semantic Shot & B-Roll Retrieval (`Precision@1`)**: measures top-1 shot retrieval accuracy across timeline UI, eval telemetry, and retake queries.
3. **Conversational `9:16` Vertical Reframe & Re-render**: verifies natural-language chat follow-up modifies the EDL and renders a probed `720x1280` MP4.

---

## Deployment

- **Frontend (Vercel)**: Import `frontend/` as the project root. Set `NEXT_PUBLIC_API_URL` if attaching a hosted FastAPI+FFmpeg backend; otherwise the app boots into Standalone Demo Mode with `/api/copilot`.
- **Backend (Render / Railway / Docker)**: Deploy `backend/Dockerfile` or use [render.yaml](render.yaml). See [docs/deployment.md](docs/deployment.md) and [docs/architecture.md](docs/architecture.md) for full details.
