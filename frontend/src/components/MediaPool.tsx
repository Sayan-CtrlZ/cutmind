"use client";

import React, { useRef, useState } from "react";
import { FilmIcon, SearchIcon, UploadIcon, XIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { resolveMediaUrl } from "@/lib/api";
import type { IndexedShot, MediaAsset } from "@/types/cutmind";

interface MediaPoolProps {
  apiBase: string;
  assets: MediaAsset[];
  shots: IndexedShot[];
  searchResults: IndexedShot[] | null;
  busy: boolean;
  onUploadFile: (file: File, roleHint: string) => void;
  onSearchShots: (query: string) => void;
  onClearSearch: () => void;
  onPreviewSource: (url: string, label: string, startTime?: number) => void;
}

const SHOT_LABEL: Record<string, { label: string; variant: "default" | "secondary" | "destructive" | "outline" }> = {
  a_roll_talking_head: { label: "A-Roll", variant: "secondary" },
  b_roll_product: { label: "B-Roll UI", variant: "default" },
  b_roll_metrics: { label: "B-Roll Metrics", variant: "default" },
  b_roll_action: { label: "B-Roll", variant: "default" },
  retake: { label: "Retake", variant: "destructive" },
  dead_air: { label: "Dead Air", variant: "outline" },
};

const ROLE_ITEMS = [
  { label: "Auto", value: "auto" },
  { label: "A-Roll", value: "a_roll" },
  { label: "B-Roll", value: "b_roll" },
];

export function MediaPool({
  apiBase,
  assets,
  shots,
  searchResults,
  busy,
  onUploadFile,
  onSearchShots,
  onClearSearch,
  onPreviewSource,
}: MediaPoolProps) {
  const [roleHint, setRoleHint] = useState("auto");
  const [query, setQuery] = useState("");
  const [poolTab, setPoolTab] = useState<"shots" | "clips">("shots");
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const assetById = Object.fromEntries(assets.map((a) => [a.id, a]));
  const displayedShots = searchResults ?? shots;

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      onUploadFile(file, roleHint);
      e.target.value = "";
    }
  };

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim()) {
      onClearSearch();
      return;
    }
    setPoolTab("shots");
    onSearchShots(query.trim());
  };

  return (
    <aside className="flex h-full min-h-0 flex-col border-r bg-card/40">
      <div className="flex flex-col gap-2.5 border-b p-3">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
            Media Pool
          </span>
          <div className="flex items-center gap-1.5">
            <Select
              items={ROLE_ITEMS}
              value={roleHint}
              onValueChange={(v) => v && setRoleHint(v)}
            >
              <SelectTrigger size="sm" aria-label="Role hint">
                <SelectValue />
              </SelectTrigger>
              <SelectContent alignItemWithTrigger={false}>
                <SelectGroup>
                  {ROLE_ITEMS.map((item) => (
                    <SelectItem key={item.value} value={item.value}>
                      {item.label}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>

            <input
              ref={fileInputRef}
              type="file"
              accept="video/*"
              disabled={busy}
              onChange={handleFileChange}
              className="hidden"
            />
            <Button
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={() => fileInputRef.current?.click()}
            >
              <UploadIcon data-icon="inline-start" />
              Upload
            </Button>
          </div>
        </div>

        <form onSubmit={handleSearchSubmit}>
          <InputGroup>
            <InputGroupAddon>
              <SearchIcon />
            </InputGroupAddon>
            <InputGroupInput
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                if (!e.target.value.trim()) onClearSearch();
              }}
              placeholder="Search shots semantically..."
            />
            {searchResults && (
              <InputGroupAddon align="inline-end">
                <InputGroupButton
                  aria-label="Clear search"
                  onClick={() => {
                    setQuery("");
                    onClearSearch();
                  }}
                >
                  <XIcon />
                </InputGroupButton>
              </InputGroupAddon>
            )}
          </InputGroup>
        </form>
      </div>

      <Tabs
        value={poolTab}
        onValueChange={(v) => setPoolTab(v as "shots" | "clips")}
        className="flex min-h-0 flex-1 flex-col gap-0"
      >
        <div className="border-b px-3 py-2">
          <TabsList className="w-full">
            <TabsTrigger value="shots">
              Shots ({displayedShots.length})
            </TabsTrigger>
            <TabsTrigger value="clips">
              Clips ({assets.length})
            </TabsTrigger>
          </TabsList>
        </div>

        <TabsContent value="shots" className="min-h-0 flex-1">
          <ScrollArea className="h-full">
            <div className="flex flex-col gap-2 p-3">
              {displayedShots.length === 0 ? (
                <Empty className="border">
                  <EmptyHeader>
                    <EmptyMedia variant="icon">
                      <FilmIcon />
                    </EmptyMedia>
                    <EmptyTitle>
                      {assets.length === 0 ? "No footage loaded" : "Footage not indexed"}
                    </EmptyTitle>
                    <EmptyDescription>
                      {assets.length === 0
                        ? "Load the 3-clip studio sample or upload raw clips to begin."
                        : "Click Index in the header to segment shots, retakes, and B-roll."}
                    </EmptyDescription>
                  </EmptyHeader>
                </Empty>
              ) : (
                displayedShots.map((shot) => {
                  const meta = SHOT_LABEL[shot.shot_type] || {
                    label: shot.shot_type,
                    variant: "outline" as const,
                  };
                  const parentAsset = assetById[shot.asset_id];
                  return (
                    <button
                      key={shot.id}
                      type="button"
                      onClick={() => {
                        if (parentAsset) {
                          onPreviewSource(
                            resolveMediaUrl(apiBase, parentAsset.video_url),
                            `${parentAsset.filename} (${shot.start_s.toFixed(1)}s–${shot.end_s.toFixed(1)}s)`,
                            shot.start_s
                          );
                        }
                      }}
                      className="flex flex-col gap-1.5 rounded-lg border bg-card p-2.5 text-left transition-colors hover:bg-accent/50"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <Badge variant={meta.variant}>{meta.label}</Badge>
                        <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                          {typeof shot.score === "number" ? `${shot.score.toFixed(2)} · ` : ""}
                          {shot.start_s.toFixed(1)}s–{shot.end_s.toFixed(1)}s
                        </span>
                      </div>
                      <p className="line-clamp-2 text-xs leading-relaxed text-foreground/90">
                        {shot.transcript_text ? `"${shot.transcript_text}"` : shot.summary}
                      </p>
                      <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                        <span>Energy {shot.energy}/10</span>
                        <span className="max-w-32 truncate font-mono">
                          {parentAsset?.filename}
                        </span>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </ScrollArea>
        </TabsContent>

        <TabsContent value="clips" className="min-h-0 flex-1">
          <ScrollArea className="h-full">
            <div className="flex flex-col gap-2 p-3">
              {assets.length === 0 ? (
                <Empty className="border">
                  <EmptyHeader>
                    <EmptyMedia variant="icon">
                      <FilmIcon />
                    </EmptyMedia>
                    <EmptyTitle>No clips yet</EmptyTitle>
                    <EmptyDescription>
                      Load the sample pack or upload MP4/MOV clips.
                    </EmptyDescription>
                  </EmptyHeader>
                </Empty>
              ) : (
                assets.map((asset) => (
                  <button
                    key={asset.id}
                    type="button"
                    onClick={() =>
                      onPreviewSource(
                        resolveMediaUrl(apiBase, asset.video_url),
                        asset.filename,
                        0
                      )
                    }
                    className="flex items-center gap-2.5 rounded-lg border bg-card p-2 text-left transition-colors hover:bg-accent/50"
                  >
                    {asset.thumbnail_url ? (
                      <img
                        src={resolveMediaUrl(apiBase, asset.thumbnail_url)}
                        alt={asset.filename}
                        className="h-10 w-16 shrink-0 rounded object-cover"
                      />
                    ) : (
                      <div className="flex h-10 w-16 shrink-0 items-center justify-center rounded bg-muted text-muted-foreground">
                        <FilmIcon className="size-4" />
                      </div>
                    )}
                    <div className="flex min-w-0 flex-1 flex-col gap-1">
                      <span className="truncate text-xs font-medium">{asset.filename}</span>
                      <div className="flex items-center gap-2 font-mono text-[11px] text-muted-foreground">
                        <span>{asset.duration_s.toFixed(1)}s</span>
                        <Badge variant={asset.status === "indexed" ? "secondary" : "outline"}>
                          {asset.status}
                        </Badge>
                      </div>
                    </div>
                  </button>
                ))
              )}
            </div>
          </ScrollArea>
        </TabsContent>
      </Tabs>
    </aside>
  );
}
