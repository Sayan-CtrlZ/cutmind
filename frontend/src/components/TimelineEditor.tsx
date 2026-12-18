"use client";

import React, { useMemo, useState } from "react";
import { LayersIcon, MessageSquareQuoteIcon, XIcon, ZoomInIcon } from "lucide-react";
import { Alert, AlertAction, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import type { TimelineClip, TimelineProject } from "@/types/cutmind";

interface TimelineEditorProps {
  timeline: TimelineProject | null;
  currentTime: number;
  onSeek: (timeS: number) => void;
}

export function TimelineEditor({ timeline, currentTime, onSeek }: TimelineEditorProps) {
  const [selectedClip, setSelectedClip] = useState<TimelineClip | null>(null);

  const totalDur = useMemo(() => {
    if (!timeline) return 16;
    const v1End = Math.max(0, ...timeline.v1_clips.map((c) => c.timeline_start_s + c.duration_s));
    const v2End = Math.max(0, ...timeline.v2_clips.map((c) => c.timeline_start_s + c.duration_s));
    return Math.max(4, v1End, v2End);
  }, [timeline]);

  const ticks = useMemo(() => {
    const count = Math.ceil(totalDur / 2) + 1;
    return Array.from({ length: count }, (_, idx) => idx * 2).filter((s) => s <= totalDur + 0.5);
  }, [totalDur]);

  const pct = (t: number) => Math.max(0, Math.min(100, (t / totalDur) * 100));

  const handleRulerClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    onSeek(Number((ratio * totalDur).toFixed(2)));
  };

  if (!timeline || timeline.v1_clips.length === 0) {
    return (
      <section className="shrink-0 border-t bg-card p-3">
        <Empty className="border py-6">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <LayersIcon />
            </EmptyMedia>
            <EmptyTitle>Timeline Empty</EmptyTitle>
            <EmptyDescription>
              Run the Director Cut to assemble V2 B-Roll, V1 A-Roll, A1 J/L-Cuts, and T1 Captions.
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      </section>
    );
  }

  return (
    <section className="flex shrink-0 flex-col gap-2 border-t bg-card px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
            Timeline
          </span>
          <Badge variant="outline" className="font-mono">
            {timeline.aspect_ratio} · {totalDur.toFixed(2)}s
          </Badge>
        </div>
        <span className="font-mono text-xs text-muted-foreground tabular-nums">
          {currentTime.toFixed(2)}s / {totalDur.toFixed(2)}s
        </span>
      </div>

      {/* Time Ruler */}
      <div className="flex items-center gap-2">
        <span className="w-16 shrink-0 font-mono text-[11px] text-muted-foreground">
          TC
        </span>
        <div
          onClick={handleRulerClick}
          className="relative h-6 flex-1 cursor-pointer rounded-md border bg-muted/40"
        >
          {ticks.map((sec) => (
            <div
              key={sec}
              style={{ left: `${pct(sec)}%` }}
              className="absolute top-0 bottom-0 border-l pl-1 font-mono text-[10px] leading-6 text-muted-foreground tabular-nums"
            >
              {sec}s
            </div>
          ))}
          <div
            style={{ left: `${pct(currentTime)}%` }}
            className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-destructive"
          />
        </div>
      </div>

      {/* Tracks */}
      <div className="flex flex-col gap-1.5">
        {/* V2 B-Roll */}
        <div className="flex items-center gap-2">
          <Badge variant="secondary" className="w-16 justify-center font-mono">
            V2
          </Badge>
          <div className="relative h-8 flex-1 overflow-hidden rounded-md border bg-background">
            {timeline.v2_clips.map((clip) => (
              <button
                key={clip.id}
                type="button"
                onClick={() => {
                  setSelectedClip(clip);
                  onSeek(clip.timeline_start_s);
                }}
                style={{
                  left: `${pct(clip.timeline_start_s)}%`,
                  width: `${Math.max(2, pct(clip.duration_s))}%`,
                }}
                className="absolute top-1 bottom-1 flex items-center overflow-hidden rounded bg-[var(--chart-2)]/85 px-2 text-left text-[11px] font-medium text-primary-foreground transition-opacity hover:opacity-100 data-[selected=true]:ring-2 data-[selected=true]:ring-ring"
                data-selected={selectedClip?.id === clip.id}
                title={`${clip.label}: ${clip.rationale}`}
              >
                <span className="truncate">{clip.label || clip.asset_filename}</span>
              </button>
            ))}
            <div
              style={{ left: `${pct(currentTime)}%` }}
              className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-destructive"
            />
          </div>
        </div>

        {/* V1 A-Roll */}
        <div className="flex items-center gap-2">
          <Badge variant="secondary" className="w-16 justify-center font-mono">
            V1
          </Badge>
          <div className="relative h-9 flex-1 overflow-hidden rounded-md border bg-background">
            {timeline.v1_clips.map((clip) => (
              <button
                key={clip.id}
                type="button"
                onClick={() => {
                  setSelectedClip(clip);
                  onSeek(clip.timeline_start_s);
                }}
                style={{
                  left: `${pct(clip.timeline_start_s)}%`,
                  width: `${Math.max(2, pct(clip.duration_s))}%`,
                }}
                className="absolute top-1 bottom-1 flex items-center justify-between gap-1 overflow-hidden rounded border-r border-background bg-[var(--chart-1)]/85 px-2 text-left text-[11px] font-medium text-primary-foreground transition-opacity hover:opacity-100 data-[selected=true]:ring-2 data-[selected=true]:ring-ring"
                data-selected={selectedClip?.id === clip.id}
                title={`${clip.label}: ${clip.rationale}`}
              >
                <span className="truncate">{clip.label || clip.id}</span>
                {clip.zoom_punch > 1.05 && (
                  <span className="inline-flex shrink-0 items-center gap-0.5 rounded bg-background/25 px-1 font-mono text-[10px]">
                    <ZoomInIcon className="size-2.5" />
                    {clip.zoom_punch.toFixed(2)}x
                  </span>
                )}
              </button>
            ))}
            <div
              style={{ left: `${pct(currentTime)}%` }}
              className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-destructive"
            />
          </div>
        </div>

        {/* A1 J/L-Cuts */}
        <div className="flex items-center gap-2">
          <Badge variant="outline" className="w-16 justify-center font-mono">
            A1
          </Badge>
          <div className="relative h-7 flex-1 overflow-hidden rounded-md border bg-background">
            {timeline.v1_clips.map((clip) => {
              const leadStart = Math.max(0, clip.timeline_start_s - clip.audio_lead_s);
              const audioDur = clip.duration_s + clip.audio_lead_s + clip.audio_trail_s;
              return (
                <div
                  key={`${clip.id}_a`}
                  style={{
                    left: `${pct(leadStart)}%`,
                    width: `${Math.max(2, pct(audioDur))}%`,
                  }}
                  className="absolute top-1 bottom-1 flex items-center gap-1 overflow-hidden rounded border border-[var(--chart-4)]/40 bg-[var(--chart-4)]/20 px-1.5 font-mono text-[10px] text-foreground"
                >
                  {clip.audio_lead_s > 0.05 && (
                    <Badge variant="secondary" className="h-4 px-1 text-[9px]">
                      J -{clip.audio_lead_s.toFixed(2)}s
                    </Badge>
                  )}
                  <span className="truncate text-muted-foreground">audio</span>
                  {clip.audio_trail_s > 0.05 && (
                    <Badge variant="secondary" className="h-4 px-1 text-[9px]">
                      L +{clip.audio_trail_s.toFixed(2)}s
                    </Badge>
                  )}
                </div>
              );
            })}
            <div
              style={{ left: `${pct(currentTime)}%` }}
              className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-destructive"
            />
          </div>
        </div>

        {/* T1 Captions */}
        <div className="flex items-center gap-2">
          <Badge variant="outline" className="w-16 justify-center font-mono">
            T1
          </Badge>
          <div className="relative h-7 flex-1 overflow-hidden rounded-md border bg-background">
            {timeline.captions.map((cap) => (
              <button
                key={cap.id}
                type="button"
                onClick={() => onSeek(cap.start_s)}
                style={{
                  left: `${pct(cap.start_s)}%`,
                  width: `${Math.max(2, pct(cap.end_s - cap.start_s))}%`,
                }}
                className="absolute top-1 bottom-1 overflow-hidden rounded bg-[var(--chart-3)]/25 px-1.5 text-left text-[10px] text-foreground hover:bg-[var(--chart-3)]/40"
                title={cap.text}
              >
                <span className="block truncate">{cap.text}</span>
              </button>
            ))}
            <div
              style={{ left: `${pct(currentTime)}%` }}
              className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-destructive"
            />
          </div>
        </div>
      </div>

      {selectedClip && (
        <Alert>
          <MessageSquareQuoteIcon />
          <AlertTitle>
            {selectedClip.track} · {selectedClip.label} ({selectedClip.timeline_start_s.toFixed(2)}s–{(selectedClip.timeline_start_s + selectedClip.duration_s).toFixed(2)}s)
          </AlertTitle>
          <AlertDescription>
            {selectedClip.rationale} — Source: {selectedClip.asset_filename} [{selectedClip.source_in_s.toFixed(2)}s → {selectedClip.source_out_s.toFixed(2)}s]
          </AlertDescription>
          <AlertAction>
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Close clip rationale"
              onClick={() => setSelectedClip(null)}
            >
              <XIcon />
            </Button>
          </AlertAction>
        </Alert>
      )}
    </section>
  );
}
