export type AspectRatio = "16:9" | "9:16";
export type AgentMode = "auto" | "live" | "simulated";

export interface ProjectMeta {
  id: string;
  name: string;
  creative_brief: string;
  aspect_ratio: AspectRatio;
  target_duration_s: number;
  created_at: string;
  updated_at: string;
}

export interface MediaAsset {
  id: string;
  project_id: string;
  filename: string;
  file_path: string;
  role_hint: string;
  duration_s: number;
  width: number;
  height: number;
  fps: number;
  has_audio: boolean;
  status: "uploaded" | "indexed";
  video_url: string;
  thumbnail_url: string;
  analysis?: {
    indexing_mode?: string;
    embedding_model?: string;
    cache_hit?: boolean;
    silences?: { start_s: number; end_s: number; duration_s: number }[];
    visual_cuts?: number[];
    clip_analysis?: {
      overall_role: string;
      overall_summary: string;
      retake_notes?: string[];
    };
  };
}

export interface IndexedShot {
  id: string;
  project_id: string;
  asset_id: string;
  start_s: number;
  end_s: number;
  shot_type: string;
  summary: string;
  transcript_text: string;
  energy: number;
  is_retake: boolean;
  retake_group_id: string;
  tags: string[];
  thumbnail_url: string;
  score?: number;
}

export interface TimelineClip {
  id: string;
  track: "V1" | "V2" | "A1" | "T1";
  asset_id: string;
  asset_filename: string;
  shot_id: string;
  source_in_s: number;
  source_out_s: number;
  timeline_start_s: number;
  duration_s: number;
  playback_rate: number;
  zoom_punch: number;
  audio_lead_s: number;
  audio_trail_s: number;
  transition_in: "cut" | "crossfade" | "j_cut" | "l_cut";
  label: string;
  rationale: string;
  transcript_excerpt: string;
}

export interface CaptionSegment {
  id: string;
  start_s: number;
  end_s: number;
  text: string;
  emphasis_words: string[];
}

export interface TimelineProject {
  project_id: string;
  title: string;
  creative_brief: string;
  aspect_ratio: AspectRatio;
  target_duration_s: number;
  fps: number;
  v1_clips: TimelineClip[];
  v2_clips: TimelineClip[];
  captions: CaptionSegment[];
  editorial_notes: string[];
}

export interface DiagnosticReport {
  total_duration_s: number;
  raw_duration_s: number;
  compression_ratio: number;
  v1_clip_count: number;
  v2_broll_count: number;
  broll_coverage_pct: number;
  jump_cut_count: number;
  unmasked_jump_cuts: number;
  jl_cut_count: number;
  punch_in_count: number;
  caption_coverage_pct: number;
  estimated_wpm: number;
  is_valid: boolean;
  warnings: string[];
  errors: string[];
}

export interface CriticIssue {
  severity: "critical" | "moderate" | "polish";
  category: string;
  timestamp_s?: number | null;
  description: string;
  recommended_fix: string;
}

export interface CriticReview {
  score: number;
  approved: boolean;
  strengths: string[];
  issues: CriticIssue[];
  summary: string;
}

export interface TraceEvent {
  seq?: number;
  step_type: "phase" | "thought" | "tool_call" | "tool_result" | "timeline_update" | "critic_review" | "completed" | string;
  tool_name?: string;
  text?: string;
  phase?: string;
  mode?: string;
  args?: Record<string, unknown>;
  result?: Record<string, unknown>;
  timeline?: TimelineProject;
  score?: number;
  summary?: string;
  timestamp?: string;
}

export interface TimelineRun {
  id: string;
  project_id: string;
  version: number;
  mode: string;
  brief: string;
  timeline: TimelineProject;
  diagnostics: DiagnosticReport;
  critic: CriticReview;
  telemetry: {
    mode: string;
    director_model?: string;
    critic_model?: string;
    embedding_model?: string;
    latency_ms: number;
    tool_calls: number;
    refinement_ran?: boolean;
    filter_complex?: string;
    director_summary?: string;
    tokens?: {
      input_tokens: number;
      output_tokens: number;
      thought_tokens: number;
    };
  };
  render_url: string;
  srt_url?: string | null;
  storyboard_url?: string | null;
  trace_events: TraceEvent[];
}

export interface ProjectState {
  project: ProjectMeta;
  assets: MediaAsset[];
  shots: IndexedShot[];
  latest_run: TimelineRun | null;
}

export interface HealthInfo {
  status: string;
  ffmpeg_available: boolean;
  gemini_server_key_configured: boolean;
  auto_simulate_if_no_key: boolean;
  models: {
    indexer: string;
    director: string;
    critic: string;
    embedding: string;
  };
}

export interface EvalReport {
  eval_id?: string;
  mode: string;
  overall_score: number;
  duration_ms: number;
  scenarios: Array<{
    name: string;
    score: number;
    checks?: Record<string, boolean>;
    metrics?: Record<string, number | string>;
    cases?: Array<{
      query: string;
      expected: string;
      predicted: string;
      passed: boolean;
    }>;
    output_resolution?: string;
    passed?: boolean;
  }>;
}
