"use client";

import React, { useState } from "react";
import {
  ActivityIcon,
  BotIcon,
  CheckCircle2Icon,
  ChevronRightIcon,
  CpuIcon,
  MessageCircleIcon,
  SendIcon,
  ShieldCheckIcon,
  TerminalIcon,
  WrenchIcon,
  XCircleIcon,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Bubble, BubbleContent } from "@/components/ui/bubble";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  CodeBlock,
  CodeBlockActions,
  CodeBlockContent,
  CodeBlockCopyButton,
  CodeBlockHeader,
  CodeBlockTitle,
} from "@/components/ui/code-block";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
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
import { Message, MessageContent, MessageHeader } from "@/components/ui/message";
import {
  MessageScroller,
  MessageScrollerButton,
  MessageScrollerContent,
  MessageScrollerItem,
  MessageScrollerProvider,
  MessageScrollerViewport,
} from "@/components/ui/message-scroller";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Spinner } from "@/components/ui/spinner";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceDescription,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace";
import type { EvalReport, TimelineRun, TraceEvent } from "@/types/cutmind";

interface InspectorPanelProps {
  activeTab: "trace" | "chat" | "evals";
  onTabChange: (tab: "trace" | "chat" | "evals") => void;
  liveEvents: TraceEvent[];
  latestRun: TimelineRun | null;
  chatHistory: Array<{ role: "user" | "assistant"; text: string }>;
  evalReport: EvalReport | null;
  busy: boolean;
  onSendChat: (msg: string) => void;
  onRunEvals: () => void;
}

const QUICK_CHIPS = [
  "Why did you cut the opening take?",
  "Reframe to 9:16 vertical for Reels",
  "Switch back to 16:9 widescreen",
  "Apply 1.16x punch-in zoom",
];

export function InspectorPanel({
  activeTab,
  onTabChange,
  liveEvents,
  latestRun,
  chatHistory,
  evalReport,
  busy,
  onSendChat,
  onRunEvals,
}: InspectorPanelProps) {
  const [chatInput, setChatInput] = useState("");
  const eventsToShow = liveEvents.length > 0 ? liveEvents : latestRun?.trace_events || [];
  const critic = latestRun?.critic;
  const diag = latestRun?.diagnostics;

  const visibleEvents = eventsToShow.filter((ev) => ev.step_type !== "timeline_update");

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!chatInput.trim() || busy) return;
    onSendChat(chatInput.trim());
    setChatInput("");
  };

  return (
    <aside className="flex h-full min-h-0 flex-col border-l bg-card/40">
      <Tabs
        value={activeTab}
        onValueChange={(v) => onTabChange(v as "trace" | "chat" | "evals")}
        className="flex min-h-0 flex-1 flex-col gap-0"
      >
        <div className="border-b px-3 py-2">
          <TabsList className="w-full">
            <TabsTrigger value="trace">
              <CpuIcon />
              Trace
            </TabsTrigger>
            <TabsTrigger value="chat">
              <MessageCircleIcon />
              Copilot
            </TabsTrigger>
            <TabsTrigger value="evals">
              <ActivityIcon />
              Evals
            </TabsTrigger>
          </TabsList>
        </div>

        {/* Trace Tab */}
        <TabsContent value="trace" className="min-h-0 flex-1">
          <ScrollArea className="h-full">
            <div className="flex flex-col gap-3 p-3">
              {critic && (
                <Card size="sm">
                  <CardHeader>
                    <div className="flex items-center justify-between gap-2">
                      <CardTitle className="flex items-center gap-1.5 text-xs">
                        <ShieldCheckIcon className="size-4" />
                        Supervising Critic
                      </CardTitle>
                      <Badge variant={critic.approved ? "default" : "secondary"}>
                        {critic.score}/100 · {critic.approved ? "APPROVED" : "REFINED"}
                      </Badge>
                    </div>
                    <CardDescription>{critic.summary}</CardDescription>
                  </CardHeader>
                  {critic.strengths.length > 0 && (
                    <CardContent className="flex flex-col gap-1">
                      {critic.strengths.slice(0, 3).map((s, idx) => (
                        <div
                          key={idx}
                          className="flex items-start gap-1.5 text-xs text-muted-foreground"
                        >
                          <CheckCircle2Icon className="mt-0.5 size-3.5 shrink-0" />
                          <span>{s}</span>
                        </div>
                      ))}
                    </CardContent>
                  )}
                </Card>
              )}

              {visibleEvents.length === 0 ? (
                <Empty className="border">
                  <EmptyHeader>
                    <EmptyMedia variant="icon">
                      <BotIcon />
                    </EmptyMedia>
                    <EmptyTitle>No Agent Trace Yet</EmptyTitle>
                    <EmptyDescription>
                      Click Run Cut to stream Director reasoning, tool calls, and Critic verification.
                    </EmptyDescription>
                  </EmptyHeader>
                </Empty>
              ) : (
                <Trace>
                  {visibleEvents.map((ev, idx) => {
                    if (ev.step_type === "thought") {
                      return (
                        <TraceCollapsible key={idx} defaultOpen={idx < 2}>
                          <TraceCollapsibleTrigger>
                            <TraceLine>
                              <TraceIcon>
                                <BotIcon />
                              </TraceIcon>
                              <TraceTitle>Director Reasoning</TraceTitle>
                            </TraceLine>
                          </TraceCollapsibleTrigger>
                          <TraceCollapsibleContent>
                            <p className="text-xs text-foreground/90">{ev.text}</p>
                          </TraceCollapsibleContent>
                        </TraceCollapsible>
                      );
                    }

                    if (ev.step_type === "tool_call") {
                      const hasArgs = ev.args && Object.keys(ev.args).length > 0;
                      if (!hasArgs) {
                        return (
                          <TraceLine key={idx}>
                            <TraceIcon>
                              <WrenchIcon />
                            </TraceIcon>
                            <TraceTitle className="font-mono text-xs">
                              {ev.tool_name}()
                            </TraceTitle>
                          </TraceLine>
                        );
                      }
                      return (
                        <TraceCollapsible key={idx}>
                          <TraceCollapsibleTrigger>
                            <TraceLine>
                              <TraceIcon>
                                <WrenchIcon />
                              </TraceIcon>
                              <TraceTitle className="font-mono text-xs">
                                {ev.tool_name}()
                              </TraceTitle>
                              <TraceDescription>args</TraceDescription>
                            </TraceLine>
                          </TraceCollapsibleTrigger>
                          <TraceCollapsibleContent>
                            <CodeBlock size="sm">
                              <CodeBlockActions>
                                <CodeBlockCopyButton
                                  value={JSON.stringify(ev.args, null, 2)}
                                />
                              </CodeBlockActions>
                              <CodeBlockContent wrap>
                                {JSON.stringify(ev.args, null, 2)}
                              </CodeBlockContent>
                            </CodeBlock>
                          </TraceCollapsibleContent>
                        </TraceCollapsible>
                      );
                    }

                    if (ev.step_type === "tool_result") {
                      return (
                        <TraceCollapsible key={idx}>
                          <TraceCollapsibleTrigger>
                            <TraceLine>
                              <TraceIcon>
                                <CheckCircle2Icon />
                              </TraceIcon>
                              <TraceTitle className="font-mono text-xs">
                                {ev.tool_name} result
                              </TraceTitle>
                            </TraceLine>
                          </TraceCollapsibleTrigger>
                          <TraceCollapsibleContent>
                            <CodeBlock size="sm">
                              <CodeBlockContent wrap>
                                {JSON.stringify(ev.result, null, 2)}
                              </CodeBlockContent>
                            </CodeBlock>
                          </TraceCollapsibleContent>
                        </TraceCollapsible>
                      );
                    }

                    return (
                      <TraceLine key={idx}>
                        <TraceIcon>
                          <CpuIcon />
                        </TraceIcon>
                        <TraceTitle>{ev.phase || ev.summary || ev.step_type}</TraceTitle>
                        {typeof ev.score === "number" && (
                          <TraceDescription>{ev.score}/100</TraceDescription>
                        )}
                      </TraceLine>
                    );
                  })}
                </Trace>
              )}
            </div>
          </ScrollArea>
        </TabsContent>

        {/* Chat Tab */}
        <TabsContent value="chat" className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <MessageScrollerProvider autoScroll>
            <div className="min-h-0 flex-1">
              <MessageScroller>
                <MessageScrollerViewport className="p-3">
                  <MessageScrollerContent className="gap-4">
                    {chatHistory.length === 0 ? (
                      <Empty className="border">
                        <EmptyHeader>
                          <EmptyMedia variant="icon">
                            <MessageCircleIcon />
                          </EmptyMedia>
                          <EmptyTitle>Ask or Refine the Cut</EmptyTitle>
                          <EmptyDescription>
                            Ask why a cut was made or instruct the Director to reframe 9:16, swap B-roll, or adjust captions.
                          </EmptyDescription>
                        </EmptyHeader>
                      </Empty>
                    ) : (
                      chatHistory.map((m, idx) => (
                        <MessageScrollerItem
                          key={idx}
                          messageId={`msg-${idx}`}
                          scrollAnchor={m.role === "user"}
                        >
                          <Message align={m.role === "user" ? "end" : "start"}>
                            <MessageContent>
                              <MessageHeader>
                                {m.role === "user" ? "You" : "CutMind Director"}
                              </MessageHeader>
                              <Bubble
                                variant={m.role === "user" ? "default" : "secondary"}
                                align={m.role === "user" ? "end" : "start"}
                              >
                                <BubbleContent>{m.text}</BubbleContent>
                              </Bubble>
                            </MessageContent>
                          </Message>
                        </MessageScrollerItem>
                      ))
                    )}
                  </MessageScrollerContent>
                </MessageScrollerViewport>
                <MessageScrollerButton />
              </MessageScroller>
            </div>
          </MessageScrollerProvider>

          <div className="flex flex-col gap-2 border-t p-3">
            <div className="flex flex-wrap gap-1.5">
              {QUICK_CHIPS.map((chip) => (
                <Button
                  key={chip}
                  variant="outline"
                  size="xs"
                  disabled={busy}
                  onClick={() => onSendChat(chip)}
                >
                  {chip}
                </Button>
              ))}
            </div>
            <form onSubmit={handleSubmit}>
              <InputGroup>
                <InputGroupInput
                  value={chatInput}
                  onChange={(e) => setChatInput(e.target.value)}
                  disabled={busy}
                  placeholder="Edit instruction or ask why..."
                />
                <InputGroupAddon align="inline-end">
                  <InputGroupButton
                    type="submit"
                    variant="default"
                    size="icon-xs"
                    disabled={busy || !chatInput.trim()}
                    aria-label="Send message"
                  >
                    {busy ? <Spinner /> : <SendIcon />}
                  </InputGroupButton>
                </InputGroupAddon>
              </InputGroup>
            </form>
          </div>
        </TabsContent>

        {/* Evals & Diagnostics Tab */}
        <TabsContent value="evals" className="min-h-0 flex-1">
          <ScrollArea className="h-full">
            <div className="flex flex-col gap-3 p-3">
              {diag && (
                <Card size="sm">
                  <CardHeader>
                    <CardTitle className="text-xs">Timeline Craft Telemetry</CardTitle>
                    <CardDescription>
                      Deterministic edit verification before export
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-2.5">
                    <div className="grid grid-cols-2 gap-2 font-mono text-xs">
                      <div className="rounded-md bg-muted/60 p-2">
                        <div className="text-[10px] text-muted-foreground">COMPRESSION</div>
                        <div className="font-semibold">
                          {diag.raw_duration_s.toFixed(1)}s → {diag.total_duration_s.toFixed(1)}s
                        </div>
                      </div>
                      <div className="rounded-md bg-muted/60 p-2">
                        <div className="text-[10px] text-muted-foreground">B-ROLL COVER</div>
                        <div className="font-semibold">
                          {diag.broll_coverage_pct.toFixed(1)}% ({diag.v2_broll_count})
                        </div>
                      </div>
                      <div className="rounded-md bg-muted/60 p-2">
                        <div className="text-[10px] text-muted-foreground">UNMASKED JUMPS</div>
                        <div className="font-semibold">
                          {diag.unmasked_jump_cuts} / {diag.jump_cut_count}
                        </div>
                      </div>
                      <div className="rounded-md bg-muted/60 p-2">
                        <div className="text-[10px] text-muted-foreground">J/L-CUTS · WPM</div>
                        <div className="font-semibold">
                          {diag.jl_cut_count} · {diag.estimated_wpm}
                        </div>
                      </div>
                    </div>

                    {latestRun?.telemetry?.filter_complex && (
                      <Collapsible>
                        <CollapsibleTrigger
                          render={<Button variant="ghost" size="xs" />}
                        >
                          <TerminalIcon data-icon="inline-start" />
                          FFmpeg filter_complex DAG
                          <ChevronRightIcon data-icon="inline-end" />
                        </CollapsibleTrigger>
                        <CollapsibleContent className="pt-2">
                          <CodeBlock size="sm">
                            <CodeBlockHeader>
                              <CodeBlockTitle>Compiled DAG</CodeBlockTitle>
                              <CodeBlockActions>
                                <CodeBlockCopyButton
                                  value={latestRun.telemetry.filter_complex}
                                />
                              </CodeBlockActions>
                            </CodeBlockHeader>
                            <CodeBlockContent wrap>
                              {latestRun.telemetry.filter_complex}
                            </CodeBlockContent>
                          </CodeBlock>
                        </CollapsibleContent>
                      </Collapsible>
                    )}
                  </CardContent>
                </Card>
              )}

              <Card size="sm">
                <CardHeader>
                  <div className="flex items-center justify-between gap-2">
                    <CardTitle className="text-xs">AI Evaluation Suite</CardTitle>
                    <Button
                      variant="secondary"
                      size="xs"
                      disabled={busy}
                      onClick={onRunEvals}
                    >
                      {busy && <Spinner data-icon="inline-start" />}
                      Run Benchmarks
                    </Button>
                  </div>
                  <CardDescription>
                    Retake removal, retrieval P@1, and 9:16 re-render verification
                  </CardDescription>
                </CardHeader>
                <CardContent className="flex flex-col gap-2.5">
                  {!evalReport ? (
                    <Empty className="border py-5">
                      <EmptyHeader>
                        <EmptyTitle>No Benchmark Run Yet</EmptyTitle>
                        <EmptyDescription>
                          Click Run Benchmarks to execute the full automated evaluation suite.
                        </EmptyDescription>
                      </EmptyHeader>
                    </Empty>
                  ) : (
                    <>
                      <div className="flex items-center justify-between rounded-md bg-muted/70 px-3 py-2">
                        <span className="font-mono text-xs text-muted-foreground">
                          OVERALL SCORE
                        </span>
                        <Badge variant="default" className="font-mono">
                          {evalReport.overall_score.toFixed(1)}% · {evalReport.duration_ms}ms
                        </Badge>
                      </div>

                      {evalReport.scenarios.map((sc, idx) => (
                        <div
                          key={idx}
                          className="flex flex-col gap-1.5 rounded-md border p-2.5 text-xs"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium">{sc.name}</span>
                            <Badge variant="outline" className="font-mono">
                              {sc.score}%
                            </Badge>
                          </div>
                          {sc.checks && (
                            <div className="flex flex-col gap-1">
                              {Object.entries(sc.checks).map(([k, ok]) => (
                                <div
                                  key={k}
                                  className="flex items-center gap-1.5 font-mono text-[11px] text-muted-foreground"
                                >
                                  {ok ? (
                                    <CheckCircle2Icon className="size-3.5 shrink-0 text-foreground" />
                                  ) : (
                                    <XCircleIcon className="size-3.5 shrink-0 text-destructive" />
                                  )}
                                  <span className={ok ? "" : "text-destructive"}>{k}</span>
                                </div>
                              ))}
                            </div>
                          )}
                          {sc.cases && (
                            <div className="flex flex-col gap-1 font-mono text-[11px]">
                              {sc.cases.map((c, cIdx) => (
                                <div
                                  key={cIdx}
                                  className="flex items-center justify-between gap-2 text-muted-foreground"
                                >
                                  <span className="truncate">{c.query}</span>
                                  <Badge variant={c.passed ? "secondary" : "destructive"}>
                                    {c.passed ? "HIT" : "MISS"}
                                  </Badge>
                                </div>
                              ))}
                            </div>
                          )}
                          {sc.output_resolution && (
                            <span className="font-mono text-[11px] text-muted-foreground">
                              Verified MP4: {sc.output_resolution}
                            </span>
                          )}
                        </div>
                      ))}
                    </>
                  )}
                </CardContent>
              </Card>
            </div>
          </ScrollArea>
        </TabsContent>
      </Tabs>
    </aside>
  );
}
