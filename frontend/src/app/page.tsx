"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ChevronDownIcon,
  DownloadIcon,
  FileTextIcon,
  GridIcon,
  MonitorPlayIcon,
  SparklesIcon,
  XIcon,
} from "lucide-react";
import { InspectorPanel } from "@/components/InspectorPanel";
import { MediaPool } from "@/components/MediaPool";
import { StudioHeader } from "@/components/StudioHeader";
import { TimelineEditor } from "@/components/TimelineEditor";
import { Alert, AlertAction, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
  InputGroupText,
} from "@/components/ui/input-group";
import { Spinner } from "@/components/ui/spinner";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  askStandaloneCopilot,
  indexStandaloneSample,
  loadStandaloneEval,
  loadStandaloneSample,
  searchStandaloneShots,
  streamStandaloneEdit,
} from "@/lib/standaloneDemo";
import {
  createProject,
  fetchHealth,
  fetchLatestEval,
  indexProjectAssets,
  loadSampleProject,
  resolveDefaultApiBase,
  resolveMediaUrl,
  runEvalSuite,
  searchProjectShots,
  sendChatRefinement,
  streamDirectorEdit,
  uploadAssetFile,
} from "@/lib/api";
import type {
  AgentMode,
  AspectRatio,
  EvalReport,
  HealthInfo,
  IndexedShot,
  ProjectState,
  TimelineProject,
  TraceEvent,
} from "@/types/cutmind";

export default function CutMindStudioPage() {
  const [apiBase, setApiBase] = useState<string>("http://127.0.0.1:8000");
  const [apiKey, setApiKey] = useState<string>("");
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [mode, setMode] = useState<AgentMode>("auto");

  const [projectState, setProjectState] = useState<ProjectState | null>(null);
  const [liveTimeline, setLiveTimeline] = useState<TimelineProject | null>(null);
  const [liveEvents, setLiveEvents] = useState<TraceEvent[]>([]);
  const [searchResults, setSearchResults] = useState<IndexedShot[] | null>(null);

  const [brief, setBrief] = useState<string>(
    "Cut stumbled Take 1 and 1.8s dead air, open on Take 2 hook, cover jump cuts with B-roll, add J-cuts, and sync captions."
  );
  const [aspectRatio, setAspectRatio] = useState<AspectRatio>("16:9");
  const [targetDurationS, setTargetDurationS] = useState<number>(16);

  const [busyLabel, setBusyLabel] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"trace" | "chat" | "evals">("trace");
  const [chatHistory, setChatHistory] = useState<Array<{ role: "user" | "assistant"; text: string }>>([]);
  const [evalReport, setEvalReport] = useState<EvalReport | null>(null);

  const [monitorMode, setMonitorMode] = useState<"program" | "source" | "storyboard">("program");
  const [sourcePreview, setSourcePreview] = useState<{ url: string; label: string; seekTo?: number } | null>(null);
  const [currentTime, setCurrentTime] = useState<number>(0);

  const [showConfigModal, setShowConfigModal] = useState<boolean>(false);
  const [showBriefModal, setShowBriefModal] = useState<boolean>(false);
  const [draftApiUrl, setDraftApiUrl] = useState<string>("");
  const [draftApiKey, setDraftApiKey] = useState<string>("");

  const videoRef = useRef<HTMLVideoElement | null>(null);

  const refreshHealth = useCallback(async (base: string) => {
    try {
      const h = await fetchHealth(base);
      setHealth(h);
      setErrorBanner(null);
      return true;
    } catch {
      setHealth(null);
      return false;
    }
  }, []);

  useEffect(() => {
    const base = resolveDefaultApiBase();
    const savedKey = window.localStorage.getItem("cutmind_gemini_key") || "";
    setApiBase(base);
    setApiKey(savedKey);
    setDraftApiUrl(base);
    setDraftApiKey(savedKey);
    refreshHealth(base).then((ok) => {
      if (ok) {
        fetchLatestEval(base)
          .then((res) => {
            if (res.available && res.report?.summary) setEvalReport(res.report.summary);
          })
          .catch(() => {});
      } else {
        loadStandaloneEval()
          .then((rep) => setEvalReport(rep))
          .catch(() => {});
      }
    });
  }, [refreshHealth]);

  const applyProjectState = (state: ProjectState) => {
    setProjectState(state);
    if (state.project.creative_brief) setBrief(state.project.creative_brief);
    setAspectRatio(state.project.aspect_ratio || "16:9");
    setTargetDurationS(state.project.target_duration_s || 16);
    if (state.latest_run?.timeline) {
      setLiveTimeline(state.latest_run.timeline);
      setMonitorMode("program");
    } else if (state.assets[0]) {
      setSourcePreview({
        url: resolveMediaUrl(apiBase, state.assets[0].video_url),
        label: state.assets[0].filename,
      });
      setMonitorMode("source");
    }
  };

  const handleLoadSample = async () => {
    setBusyLabel("Loading 3-clip studio sample...");
    setErrorBanner(null);
    setLiveEvents([]);
    setSearchResults(null);
    setChatHistory([]);
    try {
      const state = health
        ? await loadSampleProject(apiBase, false, mode, apiKey)
        : await loadStandaloneSample();
      setLiveTimeline(null);
      applyProjectState(state);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to load sample project.");
    } finally {
      setBusyLabel(null);
    }
  };

  const handleUploadFile = async (file: File, roleHint: string) => {
    if (!health) {
      setErrorBanner(
        "Custom file uploads and live FFmpeg rendering require connecting a FastAPI+FFmpeg backend URL in Config. Use Sample to explore the bundled studio cut."
      );
      return;
    }
    setBusyLabel(`Uploading ${file.name}...`);
    setErrorBanner(null);
    try {
      let pid = projectState?.project.id;
      if (!pid) {
        const created = await createProject(apiBase, "Custom CutMind Edit", brief, aspectRatio, targetDurationS);
        pid = created.project.id;
      }
      const state = await uploadAssetFile(apiBase, pid, file, roleHint);
      applyProjectState(state);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setBusyLabel(null);
    }
  };

  const handleRunIndex = async () => {
    if (!projectState) return;
    setBusyLabel("Indexing shots, silences, and embeddings...");
    setErrorBanner(null);
    try {
      const state = health
        ? await indexProjectAssets(apiBase, projectState.project.id, mode, false, apiKey)
        : await indexStandaloneSample();
      applyProjectState(state);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Indexing failed.");
    } finally {
      setBusyLabel(null);
    }
  };

  const handleRunDirector = async () => {
    if (!projectState) return;
    setBusyLabel("Director reasoning & compiling FFmpeg cut...");
    setErrorBanner(null);
    setLiveEvents([]);
    setActiveTab("trace");
    try {
      const onEvent = (eventType: string, data: Record<string, unknown>) => {
        const ev: TraceEvent = { ...(data as unknown as TraceEvent), step_type: eventType };
        setLiveEvents((prev) => [...prev, ev]);
        if (eventType === "timeline_update" && data.timeline) {
          setLiveTimeline(data.timeline as TimelineProject);
        }
      };

      const finalState = health
        ? await streamDirectorEdit(
            apiBase,
            projectState.project.id,
            {
              brief,
              aspect_ratio: aspectRatio,
              target_duration_s: targetDurationS,
              mode,
            },
            apiKey,
            onEvent
          )
        : await streamStandaloneEdit(onEvent);

      applyProjectState(finalState);
      setLiveEvents(finalState.latest_run?.trace_events || []);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Director edit failed.");
    } finally {
      setBusyLabel(null);
    }
  };

  const handleSendChat = async (msg: string) => {
    if (!projectState) return;
    setChatHistory((prev) => [...prev, { role: "user", text: msg }]);
    setBusyLabel("Applying conversational refinement...");
    setErrorBanner(null);
    try {
      if (!health) {
        const res = await askStandaloneCopilot(msg, activeTimeline, apiKey);
        setChatHistory((prev) => [...prev, { role: "assistant", text: res.reply }]);
      } else {
        const res = await sendChatRefinement(apiBase, projectState.project.id, msg, mode, apiKey);
        applyProjectState(res);
        setChatHistory((prev) => [...prev, { role: "assistant", text: res.reply }]);
        if (res.latest_run?.trace_events) {
          setLiveEvents(res.latest_run.trace_events);
        }
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Chat refinement failed.";
      setErrorBanner(message);
      setChatHistory((prev) => [...prev, { role: "assistant", text: `Error: ${message}` }]);
    } finally {
      setBusyLabel(null);
    }
  };

  const handleSearchShots = async (q: string) => {
    if (!projectState) return;
    try {
      if (!health) {
        const results = await searchStandaloneShots(q);
        setSearchResults(results);
      } else {
        const res = await searchProjectShots(apiBase, projectState.project.id, q, "all", apiKey);
        setSearchResults(res.results);
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Search failed.");
    }
  };

  const handleRunEvals = async () => {
    setBusyLabel("Running evaluation benchmarks...");
    setActiveTab("evals");
    setErrorBanner(null);
    try {
      const report = health
        ? await runEvalSuite(apiBase, mode === "live" && apiKey ? "live" : "simulated", apiKey)
        : await loadStandaloneEval();
      setEvalReport(report);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Eval run failed.");
    } finally {
      setBusyLabel(null);
    }
  };

  const handleSeek = (timeS: number) => {
    setCurrentTime(timeS);
    if (videoRef.current) {
      videoRef.current.currentTime = timeS;
    }
  };

  const handleSaveConfig = (e: React.FormEvent) => {
    e.preventDefault();
    const cleanedUrl = draftApiUrl.trim().replace(/\/+$/, "") || "http://127.0.0.1:8000";
    const cleanedKey = draftApiKey.trim();
    window.localStorage.setItem("cutmind_api_url", cleanedUrl);
    if (cleanedKey) {
      window.localStorage.setItem("cutmind_gemini_key", cleanedKey);
    } else {
      window.localStorage.removeItem("cutmind_gemini_key");
    }
    setApiBase(cleanedUrl);
    setApiKey(cleanedKey);
    setShowConfigModal(false);
    refreshHealth(cleanedUrl);
  };

  const latestRun = projectState?.latest_run || null;
  const activeTimeline = liveTimeline || latestRun?.timeline || null;
  const programUrl = latestRun?.render_url ? resolveMediaUrl(apiBase, latestRun.render_url) : "";
  const storyboardUrl = latestRun?.storyboard_url ? resolveMediaUrl(apiBase, latestRun.storyboard_url) : "";
  const srtUrl = latestRun?.srt_url ? resolveMediaUrl(apiBase, latestRun.srt_url) : "";
  const hasIndexedAssets = Boolean(projectState?.assets.some((a) => a.status === "indexed"));

  const activeVideoUrl =
    monitorMode === "source" && sourcePreview
      ? sourcePreview.url
      : programUrl || sourcePreview?.url || "";

  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground lg:h-screen lg:overflow-hidden">
      <StudioHeader
        projectName={projectState?.project.name || ""}
        health={health}
        hasCustomKey={Boolean(apiKey)}
        mode={mode}
        busyLabel={busyLabel}
        hasProject={Boolean(projectState?.assets.length)}
        hasIndexedAssets={hasIndexedAssets}
        onModeChange={setMode}
        onLoadSample={handleLoadSample}
        onRunIndex={handleRunIndex}
        onRunDirector={handleRunDirector}
        onOpenSettings={() => setShowConfigModal(true)}
        onOpenEvals={() => {
          setActiveTab("evals");
          if (!evalReport) handleRunEvals();
        }}
      />

      {errorBanner && (
        <div className="border-b px-4 py-2">
          <Alert variant="destructive">
            <AlertTitle>Error</AlertTitle>
            <AlertDescription>{errorBanner}</AlertDescription>
            <AlertAction>
              <Button
                variant="ghost"
                size="icon-xs"
                onClick={() => setErrorBanner(null)}
                aria-label="Dismiss error"
              >
                <XIcon />
              </Button>
            </AlertAction>
          </Alert>
        </div>
      )}

      {busyLabel && (
        <div className="flex items-center gap-2 border-b bg-muted/40 px-4 py-1.5 text-xs text-muted-foreground">
          <Spinner />
          <span>{busyLabel}</span>
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[276px_minmax(0,1fr)_350px]">
        <div className="h-80 min-h-0 lg:h-full">
          <MediaPool
            apiBase={apiBase}
            assets={projectState?.assets || []}
            shots={projectState?.shots || []}
            searchResults={searchResults}
            busy={Boolean(busyLabel)}
            onUploadFile={handleUploadFile}
            onSearchShots={handleSearchShots}
            onClearSearch={() => setSearchResults(null)}
            onPreviewSource={(url, label, seekTo) => {
              setSourcePreview({ url, label, seekTo });
              setMonitorMode("source");
              if (typeof seekTo === "number" && videoRef.current) {
                setTimeout(() => {
                  if (videoRef.current) videoRef.current.currentTime = seekTo;
                }, 80);
              }
            }}
          />
        </div>

        {/* Center Monitor + Streamlined Brief Bar + Timeline */}
        <main className="flex min-h-0 min-w-0 flex-col lg:overflow-hidden">
          <div className="flex min-h-0 flex-1 flex-col gap-3 p-3.5">
            {/* Compact Monitor Controls */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Tabs
                value={monitorMode}
                onValueChange={(v) => setMonitorMode(v as "program" | "source" | "storyboard")}
              >
                <TabsList>
                  <TabsTrigger value="program" disabled={!programUrl}>
                    <MonitorPlayIcon />
                    Program {latestRun ? `v${latestRun.version}` : ""}
                  </TabsTrigger>
                  <TabsTrigger value="source" disabled={!sourcePreview}>
                    Source
                  </TabsTrigger>
                  <TabsTrigger value="storyboard" disabled={!storyboardUrl}>
                    <GridIcon />
                    Storyboard
                  </TabsTrigger>
                </TabsList>
              </Tabs>

              <div className="flex items-center gap-2">
                {latestRun && (
                  <Badge variant="outline" className="font-mono">
                    {latestRun.mode === "gemini_live" ? "Gemini Live" : "Simulated"} · {latestRun.telemetry.latency_ms}ms
                  </Badge>
                )}

                <ToggleGroup
                  value={[aspectRatio]}
                  onValueChange={(vals) => {
                    const next = vals[0];
                    if (next === "16:9" || next === "9:16") setAspectRatio(next);
                  }}
                  variant="outline"
                  size="sm"
                >
                  <ToggleGroupItem value="16:9">16:9</ToggleGroupItem>
                  <ToggleGroupItem value="9:16">9:16</ToggleGroupItem>
                </ToggleGroup>

                {(programUrl || srtUrl) && (
                  <DropdownMenu>
                    <DropdownMenuTrigger render={<Button variant="outline" size="sm" />}>
                      <DownloadIcon data-icon="inline-start" />
                      Export
                      <ChevronDownIcon data-icon="inline-end" />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuGroup>
                        {programUrl && (
                          <DropdownMenuItem
                            render={
                              <a
                                href={programUrl}
                                download={`cutmind_v${latestRun?.version || 1}.mp4`}
                              />
                            }
                          >
                            <DownloadIcon />
                            Download MP4
                          </DropdownMenuItem>
                        )}
                        {srtUrl && (
                          <DropdownMenuItem
                            render={
                              <a
                                href={srtUrl}
                                download={`cutmind_v${latestRun?.version || 1}.srt`}
                              />
                            }
                          >
                            <FileTextIcon />
                            Download SRT Captions
                          </DropdownMenuItem>
                        )}
                      </DropdownMenuGroup>
                    </DropdownMenuContent>
                  </DropdownMenu>
                )}
              </div>
            </div>

            {/* Video / Storyboard Stage */}
            <div className="relative flex min-h-48 flex-1 items-center justify-center overflow-hidden rounded-xl border bg-black lg:min-h-0">
              {monitorMode === "storyboard" && storyboardUrl ? (
                <img
                  src={storyboardUrl}
                  alt="6-Frame Critic Storyboard"
                  className="max-h-full max-w-full object-contain"
                />
              ) : activeVideoUrl ? (
                <video
                  ref={videoRef}
                  key={activeVideoUrl}
                  src={activeVideoUrl}
                  controls
                  onTimeUpdate={(e) => {
                    if (monitorMode === "program") {
                      setCurrentTime(e.currentTarget.currentTime);
                    }
                  }}
                  className="max-h-full w-full object-contain"
                />
              ) : (
                <Empty>
                  <EmptyHeader>
                    <EmptyMedia variant="icon">
                      <SparklesIcon />
                    </EmptyMedia>
                    <EmptyTitle>CutMind Studio</EmptyTitle>
                    <EmptyDescription>
                      Click Sample in the top bar, Index the footage, then Run Cut to generate an agentic edit.
                    </EmptyDescription>
                  </EmptyHeader>
                  <EmptyContent>
                    <Button variant="outline" size="sm" onClick={handleLoadSample}>
                      <SparklesIcon data-icon="inline-start" />
                      Load 3-Clip Sample
                    </Button>
                  </EmptyContent>
                </Empty>
              )}

              {monitorMode === "source" && sourcePreview && (
                <Badge variant="secondary" className="absolute top-3 left-3 font-mono">
                  {sourcePreview.label}
                </Badge>
              )}
            </div>

            {/* Single-Line Creative Brief Bar */}
            <div className="flex items-center gap-2">
              <InputGroup className="flex-1">
                <InputGroupAddon>
                  <InputGroupText className="text-xs">Brief</InputGroupText>
                </InputGroupAddon>
                <InputGroupInput
                  value={brief}
                  onChange={(e) => setBrief(e.target.value)}
                  placeholder="Describe the edit story, pacing, and B-roll..."
                />
                <InputGroupAddon align="inline-end">
                  <Button
                    variant="ghost"
                    size="xs"
                    onClick={() => setShowBriefModal(true)}
                  >
                    {targetDurationS}s · Edit
                  </Button>
                </InputGroupAddon>
              </InputGroup>
            </div>
          </div>

          <TimelineEditor
            timeline={activeTimeline}
            currentTime={currentTime}
            onSeek={handleSeek}
          />
        </main>

        <div className="h-[460px] min-h-0 lg:h-full">
          <InspectorPanel
            activeTab={activeTab}
            onTabChange={setActiveTab}
            liveEvents={liveEvents}
            latestRun={latestRun}
            chatHistory={chatHistory}
            evalReport={evalReport}
            busy={Boolean(busyLabel)}
            onSendChat={handleSendChat}
            onRunEvals={handleRunEvals}
          />
        </div>
      </div>

      {/* Creative Brief & Target Dialog */}
      <Dialog open={showBriefModal} onOpenChange={setShowBriefModal}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Creative Brief & Target Output</DialogTitle>
            <DialogDescription>
              Adjust editorial instructions, aspect ratio, and target runtime before running the Director.
            </DialogDescription>
          </DialogHeader>
          <FieldGroup>
            <Field>
              <FieldLabel htmlFor="brief-textarea">Editorial Brief</FieldLabel>
              <Textarea
                id="brief-textarea"
                rows={4}
                value={brief}
                onChange={(e) => setBrief(e.target.value)}
              />
            </Field>
            <Field orientation="horizontal">
              <FieldLabel htmlFor="target-duration">Target Duration (seconds)</FieldLabel>
              <Input
                id="target-duration"
                type="number"
                min={4}
                max={180}
                value={targetDurationS}
                onChange={(e) => setTargetDurationS(Number(e.target.value) || 16)}
                className="w-24 font-mono"
              />
            </Field>
          </FieldGroup>
          <DialogFooter showCloseButton />
        </DialogContent>
      </Dialog>

      {/* Runtime Configuration Dialog */}
      <Dialog open={showConfigModal} onOpenChange={setShowConfigModal}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Runtime Configuration</DialogTitle>
            <DialogDescription>
              Configure the FastAPI + FFmpeg backend URL and optional Gemini API key.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleSaveConfig} className="flex flex-col gap-4">
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="backend-url">Backend API URL</FieldLabel>
                <Input
                  id="backend-url"
                  type="url"
                  value={draftApiUrl}
                  onChange={(e) => setDraftApiUrl(e.target.value)}
                  placeholder="http://127.0.0.1:8000"
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="gemini-key">Gemini API Key (Optional)</FieldLabel>
                <Input
                  id="gemini-key"
                  type="password"
                  value={draftApiKey}
                  onChange={(e) => setDraftApiKey(e.target.value)}
                  placeholder="AIza..."
                />
                <FieldDescription>
                  Stored only in browser localStorage and sent via X-Gemini-Api-Key for live Gemini 3.8 Flash + Gemini Embedding 2 execution.
                </FieldDescription>
              </Field>
            </FieldGroup>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setShowConfigModal(false)}
              >
                Cancel
              </Button>
              <Button type="submit">Save & Reconnect</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
