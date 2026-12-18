# CutMind Architecture

CutMind separates **Multimodal Perception**, **Agentic Editorial Reasoning**, **Deterministic Compilation**, and **Multimodal Verification + Evals** so the AI editor never guesses raw FFmpeg syntax or loses track of timeline state.

## 1. System Pipeline

```mermaid
flowchart LR
    RAW["Raw Multi-Take Clips (.mp4)"] --> DSP["FFmpeg DSP Anchors (silencedetect + scene cuts)"]
    RAW --> GEM["Gemini 3.8 Flash Files API (Structured ClipAnalysisSchema)"]
    DSP --> GEM
    GEM --> EMB["Gemini Embedding 2 (Multimodal Shot Vectors + Thumbnails)"]
    EMB --> SQL["SQLite + Vector Index"]
    SQL --> DIR["Director Agent (12 Stateful NLE Tools + ThinkingConfig)"]
    DIR --> EDL["Pydantic Timeline Graph (V1, V2, A1 J/L-Cuts, T1)"]
    EDL --> FF["Deterministic FFmpeg filter_complex Compiler"]
    FF --> MP4["Draft Render .mp4 + 6-Frame Storyboard"]
    MP4 --> CRIT["Supervising Critic (Deterministic + Vision Audit)"]
    CRIT -->|"Score < 85"| DIR
    CRIT -->|"Approved >= 85"| FINAL["Final MP4 + SRT + Trace"]
```

## 2. Why Not Prompt-to-FFmpeg?

Direct "LLM -> raw FFmpeg CLI" breaks on multi-clip timelines: models hallucinate timestamps, corrupt `setpts` offsets, drop audio streams during overlays, and cannot inspect or revise individual cuts.

CutMind solves this with four architectural boundaries:

1. **DSP-Grounded Multimodal Indexing (`backend/app/indexer/pipeline.py`)**: FFmpeg runs deterministic `silencedetect` and optical scene-cut scoring *before* Gemini 3.8 Flash inspects the video via the Files API. Providing acoustic/optical anchors eliminates timestamp drift while preserving full audio-visual understanding (retakes, stumbles, speaker energy, visual framing).
2. **Multimodal Retrieval (`backend/app/indexer/embeddings.py`)**: Each indexed shot combines summary, transcript, tags, and extracted mid-frame JPEG bytes into `gemini-embedding-2` (with deterministic offline hashing fallback for unkeyed CI/evals) so the Director retrieves relevant B-roll via cosine similarity.
3. **Stateful Non-Destructive Timeline Graph (`backend/app/timeline/engine.py`)**: Every tool call operates on a Pydantic v2 `TimelineProject` (`V1` A-roll spine, `V2` B-roll overlays, `A1` J/L-cut audio leads/trails, `T1` kinetic captions) and logs an immutable `TimelineSnapshot` for undo/time-travel.
4. **Deterministic DAG Compiler (`backend/app/timeline/compiler.py`)**: Compiles the validated timeline into a multi-stream FFmpeg `filter_complex` DAG supporting `16:9` / `9:16` scaling/cropping, digital zoom punch-ins (`1.14x`), `adelay` + `amix` J/L-cut overlaps, `overlay` B-roll cutaways, and burned `.srt` captions.

## 3. Agentic Critique & Self-Correction (`backend/app/agent/critic.py`)

After compiling the draft `.mp4`, CutMind extracts a labeled 6-frame storyboard JPEG and feeds both the storyboard and `DiagnosticReport` (unmasked jump cuts, B-roll coverage %, J/L-cut count, runtime adherence, WPM) to the Supervising Critic. If `score < 85` or critical/moderate issues remain, the Director triggers an automatic refinement pass before exporting.
