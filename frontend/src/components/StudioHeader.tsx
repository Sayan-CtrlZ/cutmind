"use client";

import React from "react";
import {
  ActivityIcon,
  ClapperboardIcon,
  KeyRoundIcon,
  PlayIcon,
  Settings2Icon,
  SparklesIcon,
  Wand2Icon,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Spinner } from "@/components/ui/spinner";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { AgentMode, HealthInfo } from "@/types/cutmind";

interface StudioHeaderProps {
  projectName: string;
  health: HealthInfo | null;
  hasCustomKey: boolean;
  mode: AgentMode;
  busyLabel: string | null;
  hasProject: boolean;
  hasIndexedAssets: boolean;
  onModeChange: (mode: AgentMode) => void;
  onLoadSample: () => void;
  onRunIndex: () => void;
  onRunDirector: () => void;
  onOpenSettings: () => void;
  onOpenEvals: () => void;
}

export function StudioHeader({
  projectName,
  health,
  hasCustomKey,
  mode,
  busyLabel,
  hasProject,
  hasIndexedAssets,
  onModeChange,
  onLoadSample,
  onRunIndex,
  onRunDirector,
  onOpenSettings,
  onOpenEvals,
}: StudioHeaderProps) {
  const isLiveCapable = Boolean(health?.gemini_server_key_configured || hasCustomKey);
  const modeItems = [
    { label: isLiveCapable ? "Auto (Gemini)" : "Auto (Simulated)", value: "auto" },
    { label: "Gemini 3.8 Live", value: "live" },
    { label: "Simulated", value: "simulated" },
  ];

  return (
    <header className="flex h-13 shrink-0 items-center justify-between gap-4 border-b bg-card px-4">
      <div className="flex min-w-0 items-center gap-3">
        <div className="flex size-8 shrink-0 items-center justify-center rounded-lg border bg-background">
          <ClapperboardIcon className="size-4" />
        </div>
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-sm font-semibold tracking-tight">CutMind</span>
          <Badge variant="secondary">Agentic NLE</Badge>
          {projectName && (
            <>
              <Separator orientation="vertical" className="h-4" />
              <span className="hidden truncate text-xs text-muted-foreground md:inline">
                {projectName}
              </span>
            </>
          )}
        </div>
      </div>

      <div className="flex items-center gap-2">
        <Tooltip>
          <TooltipTrigger
            render={
              <Badge
                variant={
                  health
                    ? health.ffmpeg_available
                      ? "outline"
                      : "destructive"
                    : "secondary"
                }
              />
            }
          >
            {health
              ? health.ffmpeg_available
                ? "FFmpeg Ready"
                : "FFmpeg Missing"
              : "Standalone Demo"}
          </TooltipTrigger>
          <TooltipContent>
            {health
              ? isLiveCapable
                ? `Gemini (${health.models.director}) configured`
                : "FastAPI + FFmpeg connected (Simulated Studio — open Config to add a Gemini key)"
              : "Bundled Vercel Demo Mode — connect a FastAPI+FFmpeg backend in Config for custom uploads & live FFmpeg renders"}
          </TooltipContent>
        </Tooltip>

        <Select
          items={modeItems}
          value={mode}
          onValueChange={(val) => {
            if (val) onModeChange(val as AgentMode);
          }}
          disabled={Boolean(busyLabel)}
        >
          <SelectTrigger size="sm" aria-label="Agent mode">
            <SelectValue />
          </SelectTrigger>
          <SelectContent alignItemWithTrigger={false}>
            <SelectGroup>
              {modeItems.map((item) => (
                <SelectItem key={item.value} value={item.value}>
                  {item.label}
                </SelectItem>
              ))}
            </SelectGroup>
          </SelectContent>
        </Select>

        <Separator orientation="vertical" className="h-5" />

        <Button
          variant="outline"
          size="sm"
          onClick={onLoadSample}
          disabled={Boolean(busyLabel)}
        >
          <SparklesIcon data-icon="inline-start" />
          Sample
        </Button>

        <Button
          variant="secondary"
          size="sm"
          onClick={onRunIndex}
          disabled={Boolean(busyLabel) || !hasProject}
        >
          <Wand2Icon data-icon="inline-start" />
          Index
        </Button>

        <Button
          size="sm"
          onClick={onRunDirector}
          disabled={Boolean(busyLabel) || !hasIndexedAssets}
        >
          {busyLabel ? (
            <Spinner data-icon="inline-start" />
          ) : (
            <PlayIcon data-icon="inline-start" />
          )}
          Run Cut
        </Button>

        <Separator orientation="vertical" className="h-5" />

        <Button
          variant="ghost"
          size="sm"
          onClick={onOpenEvals}
          disabled={Boolean(busyLabel)}
        >
          <ActivityIcon data-icon="inline-start" />
          Evals
        </Button>

        <Button
          variant={hasCustomKey ? "secondary" : "ghost"}
          size="icon-sm"
          onClick={onOpenSettings}
          aria-label="Runtime configuration"
        >
          {hasCustomKey ? <KeyRoundIcon /> : <Settings2Icon />}
        </Button>
      </div>
    </header>
  );
}
