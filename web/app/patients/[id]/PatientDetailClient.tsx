"use client";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import {
  Calendar, ChevronLeft, MessageCircle, Cpu, Loader2, Trash2, AlertTriangle,
  Pencil, Check, X, Plus, type LucideIcon,
} from "lucide-react";
import { apiGet, apiPost, apiPatch, apiDelete, ApiError, getCurrentUser } from "@/lib/api";
import type {
  AgentDetail, ChatSession, ChatMessage, MedicalAssessment, DeviceRow,
} from "@/lib/types";
import {
  ATTACH_DEVICE_PATH,
  EMPTY_UNBOUND_WATCHERS,
  UNBOUND_WATCHERS_PATH,
  attachWatcherErrorMessage,
  attachWatcherPayload,
  canAttachWatcher,
  formatWatcherOption,
  watcherAliasPrefill,
  isAttachWatcherOnline,
  lastConnectedAtIso,
} from "@/lib/attachWatcher";
import { classNames, dayLabel, relativeTime, shortTime } from "@/lib/format";
import { parseGcalTimeline } from "@/lib/calendarTimeline";
import {
  buildConversationTimeline,
  groupTimelineByDay,
  type ConversationTimelineItem,
} from "@/lib/conversationTimeline";
import { revelTimelineFromMessage } from "@/lib/revelTimeline";
import {
  PATIENT_DETAIL_CENTER,
  PATIENT_DETAIL_LEFT,
  PATIENT_DETAIL_SECTION,
} from "@/lib/patientDetailLayout";
import { loadRevelStatus } from "@/lib/patientDetailRevel";
import type { RevelStatus } from "@/lib/revelStatus";
import { useLiveChat } from "@/lib/useLiveChat";
import { AppShell } from "@/components/AppShell";
import { RequireAuth } from "@/components/RequireAuth";
import { RiskBadge } from "@/components/RiskDot";
import { EmptyState } from "@/components/EmptyState";
import { Modal } from "@/components/Modal";
import { ToastProvider, useToast } from "@/components/Toast";
import { ClientIntegrations } from "@/components/ClientIntegrations";
import { EditClientWorkspace } from "@/components/EditClientWorkspace";
import { RevelContextCard } from "@/components/RevelContextCard";
import { RevelDisplayEvent } from "@/components/RevelDisplayEvent";
import { AssessmentEngineRail } from "@/components/assessment/AssessmentEngineRail";
import { AskSamDiscussions } from "@/components/AskSamDiscussions";
import { SamTurnList } from "@/components/SamTurnList";
import { VirtualAgentBindings } from "@/components/VirtualAgentBindings";
import { ClientTriggersList } from "@/components/ClientTriggersList";
import { PrivateKnowledgePanel } from "@/components/PrivateKnowledgePanel";
import {
  SAM_CENTER_SELECT_PROMPT,
  SAM_DISCUSSION_AGENT_LABEL,
  samDiscussionSession,
} from "@/lib/askSamDiscussions";
import type { SamReviewSession } from "@/lib/samConversationReview";
import { EMPTY_VIRTUAL_AGENT_DISCUSSION, virtualAgentLabel } from "@/lib/virtualAgentBinding";

function isWatcherOnline(lastConnectedAt: string | null | undefined): boolean {
  return isAttachWatcherOnline(lastConnectedAt);
}

function deviceTitle(d: DeviceRow): string {
  const alias = d.alias?.trim();
  if (alias) return alias;
  const board = (d.board || "").toLowerCase();
  if (d.deviceType === "W1-A" || board.includes("sensecap") || d.firmwareType === "xiaozhi") {
    return "SenseCAP Watcher";
  }
  return "Watcher";
}

function shortSessionId(id: string): string {
  const compact = id.replace(/-/g, "");
  if (compact.length <= 10) return id;
  return `${id.slice(0, 8)}…`;
}

function SectionLabel({ children }: { children: ReactNode }) {
  return <div className="kicker px-2 mb-1.5">{children}</div>;
}

function TimelineRow({ item }: { item: ConversationTimelineItem }) {
  if (item.type === "revel_context") {
    return (
      <li className="flex justify-center" data-testid="revel-context-item">
        <RevelContextCard context={item.context} />
      </li>
    );
  }
  if (item.type === "revel_display") {
    const revel = revelTimelineFromMessage(item.message);
    if (revel) {
      return (
        <li className="flex justify-center" data-testid="revel-timeline-item">
          <RevelDisplayEvent event={revel} timestamp={item.message.createdAt} />
        </li>
      );
    }
  }
  if (item.type === "calendar" || item.type === "revel_display") {
    const m = item.message;
    const gcal = parseGcalTimeline(m.content);
    const when = shortTime(gcal?.occurrenceStart || m.createdAt);
    const spoken = (gcal?.spokenText || m.content || "").trim();
    return (
      <li className="flex justify-center">
        <div className="w-full max-w-[min(100%,28rem)] border border-dashed border-slate-line bg-bone-soft/70 rounded-card px-3.5 py-2.5">
          <div className="flex items-center gap-1.5 text-[10px] uppercase tracking-[0.14em] text-slate-muted">
            <Calendar size={12} className="shrink-0 text-slate-muted" aria-hidden />
            <span>Calendar reminder{when ? ` · ${when}` : ""}</span>
          </div>
          {spoken ? (
            <div className="mt-1.5 text-[13.5px] leading-relaxed text-slate-deep whitespace-pre-wrap">
              {spoken}
            </div>
          ) : null}
        </div>
      </li>
    );
  }

  const m = item.message;
  const fromCaregiver = m.chatType === 2;
  return (
    <li
      className={classNames(
        "flex",
        fromCaregiver ? "justify-end" : "justify-start",
      )}
    >
      <div className={classNames(
        "max-w-[min(100%,22rem)] sm:max-w-[70%] flex flex-col gap-1",
        fromCaregiver ? "items-end" : "items-start",
      )}>
        <div className={classNames(
          "px-3.5 py-2 rounded-2xl text-[14px] leading-[1.45]",
          fromCaregiver
            ? "bg-teal-tint border border-teal/15 text-slate-deep rounded-tr-sm"
            : "bg-bone-soft border border-slate-line/70 text-slate-deep rounded-tl-sm",
        )}>
          {(() => {
            const ph = m.content.match(/^\s*\[\[photo:([^\]]+)\]\]\s*([\s\S]*)$/);
            if (ph) {
              return (
                <>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={ph[1]}
                    alt="Captured by the Watcher camera"
                    className="rounded-lg mb-1.5 max-h-56 w-auto border border-slate-line/60"
                  />
                  {ph[2] ? <div>{ph[2]}</div> : null}
                </>
              );
            }
            return m.content;
          })()}
        </div>
        <div className={classNames(
          "text-[10px] uppercase tracking-[0.12em] text-slate-muted px-1",
          fromCaregiver ? "text-right" : "text-left",
        )}>
          {fromCaregiver ? "caregiver" : "client"} · {shortTime(m.createdAt)}
        </div>
      </div>
    </li>
  );
}

function PanelAction({
  icon: Icon,
  label,
  onClick,
}: {
  icon: LucideIcon;
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="w-full flex items-center gap-2.5 px-2 py-2 rounded-card text-[13px] tracking-tight text-slate-deep hover:bg-white/90 transition"
    >
      <Icon size={14} className="text-slate-muted shrink-0" />
      {label}
    </button>
  );
}


function PatientDetailView({ id }: { id: string }) {
  const router = useRouter();
  const toast = useToast();
  const me = getCurrentUser();
  const isRoot = me?.role === "root";
  const [deleteOpen, setDeleteOpen] = useState(false);

  const [agent, setAgent] = useState<AgentDetail | null>(null);
  const [agentError, setAgentError] = useState<string | null>(null);

  const [sessions, setSessions] = useState<ChatSession[] | null>(null);
  const [activeSession, setActiveSession] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingMsgs, setLoadingMsgs] = useState(false);
  /** Center panel mode: Watcher chat-history vs Ask Sam (sam-review) turns. */
  const [centerMode, setCenterMode] = useState<"watcher" | "sam">("watcher");
  const [activeSamSessionId, setActiveSamSessionId] = useState<string | null>(null);
  const [samSessions, setSamSessions] = useState<SamReviewSession[]>([]);
  const [samAgentLabel, setSamAgentLabel] = useState(SAM_DISCUSSION_AGENT_LABEL);

  const [latest, setLatest] = useState<MedicalAssessment | null>(null);
  const [regenBusy, setRegenBusy] = useState(false);

  const [devices, setDevices] = useState<DeviceRow[]>([]);

  const [editOpen, setEditOpen] = useState(false);
  /** Unified Attach Agent entry: chooser → solid Watcher modal or virtual bind modal. */
  const [attachChooserOpen, setAttachChooserOpen] = useState(false);
  const [solidAttachOpen, setSolidAttachOpen] = useState(false);
  const [virtualAttachOpen, setVirtualAttachOpen] = useState(false);
  const [virtualBoundCount, setVirtualBoundCount] = useState<number | null>(null);
  const [knowledgeTick, setKnowledgeTick] = useState(0);
  const [revelStatus, setRevelStatus] = useState<RevelStatus | null>(null);
  const [revelStatusError, setRevelStatusError] = useState<string | null>(null);
  const [revelStatusLoading, setRevelStatusLoading] = useState(true);

  const live = useLiveChat(id);

  // re-fetch the agent + sessions + devices after a successful mutation
  // (Edit Client / Attach Device). Keeps the UI in sync without a full reload.
  async function refreshAgentAndDevices() {
    try {
      const [a, s, d] = await Promise.allSettled([
        apiGet<AgentDetail>(`/agent/${id}`),
        apiGet<ChatSession[] | { list: ChatSession[] }>(`/agent/${id}/sessions`),
        apiGet<DeviceRow[]>(`/device/bind/${id}`),
      ]);
      if (a.status === "fulfilled") setAgent(a.value);
      if (s.status === "fulfilled") {
        const arr = Array.isArray(s.value) ? s.value : (s.value as { list: ChatSession[] }).list;
        if (arr) setSessions(arr);
      }
      if (d.status === "fulfilled") setDevices(d.value ?? []);
    } catch { /* ignore */ }
  }

  // Initial load: agent details + sessions + latest assessment + devices
  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const [a, s, l, d] = await Promise.allSettled([
          apiGet<AgentDetail>(`/agent/${id}`),
          apiGet<ChatSession[] | { list: ChatSession[] }>(`/agent/${id}/sessions`),
          apiGet<MedicalAssessment | null>(`/agent/${id}/assessment/latest`),
          apiGet<DeviceRow[]>(`/device/bind/${id}`),
        ]);
        if (cancelled) return;
        if (a.status === "fulfilled") setAgent(a.value);
        else setAgentError(a.reason instanceof ApiError ? a.reason.message : "Failed to load client.");
        if (s.status === "fulfilled") {
          const arr = Array.isArray(s.value) ? s.value : (s.value as { list: ChatSession[] }).list;
          setSessions(arr ?? []);
          if (arr && arr[0]) setActiveSession(arr[0].sessionId);
        }
        if (l.status === "fulfilled") setLatest(l.value);
        if (d.status === "fulfilled") setDevices(d.value ?? []);
      } catch {
        /* per-call errors handled above */
      }
    }
    load();
    return () => { cancelled = true; };
  }, [id]);

  useEffect(() => {
    let cancelled = false;
    setRevelStatus(null);
    setRevelStatusError(null);
    setRevelStatusLoading(true);
    loadRevelStatus(id, apiGet).then((result) => {
      if (cancelled) return;
      setRevelStatus(result.status);
      setRevelStatusError(result.error);
      setRevelStatusLoading(false);
    });
    return () => { cancelled = true; };
  }, [id, knowledgeTick]);

  // Load messages when active session changes
  useEffect(() => {
    if (!activeSession) { setMessages([]); return; }
    setLoadingMsgs(true);
    apiGet<ChatMessage[]>(`/agent/${id}/chat-history/${activeSession}`)
      .then((m) => setMessages(m ?? []))
      .catch(() => setMessages([]))
      .finally(() => setLoadingMsgs(false));
  }, [id, activeSession]);

  // Apply live chat.turn frames.  Three things happen on every batch:
  //   1. The sessions list is reconciled — counts bumped for known sessions,
  //      brand-new sessions prepended.  Without this, a new conversation
  //      started on the Watcher would never appear in the left panel until
  //      the user manually navigated away and back.
  //   2. If the active session matches one of the incoming sessions, the
  //      new messages are appended to the visible transcript.
  //   3. If no session was active yet, OR the user is currently looking at
  //      what *was* the most-recent session, follow the new conversation
  //      automatically.  If they explicitly picked an older session, leave
  //      them on it (don't yank the view away from someone reading history).
  const lastProcessedRef = useRef(0);
  useEffect(() => {
    if (live.newMessages.length === 0) return;
    if (live.newMessages.length === lastProcessedRef.current) return;
    const fresh = live.newMessages.slice(lastProcessedRef.current);
    lastProcessedRef.current = live.newMessages.length;

    // group by session
    const bySession = new Map<string, typeof fresh>();
    for (const m of fresh) {
      if (!bySession.has(m.sessionId)) bySession.set(m.sessionId, []);
      bySession.get(m.sessionId)!.push(m);
    }

    // 1. reconcile sessions list (create missing, bump counts, re-sort)
    let newestArrivedSession = activeSession;
    let newestArrivedTs = 0;
    setSessions((prev) => {
      const list = prev ? [...prev] : [];
      for (const [sid, msgs] of bySession) {
        const idx = list.findIndex((s) => s.sessionId === sid);
        const ts = Math.max(...msgs.map((m) => new Date(m.createdAt).getTime()));
        if (ts > newestArrivedTs) {
          newestArrivedTs = ts;
          newestArrivedSession = sid;
        }
        if (idx >= 0) {
          list[idx] = {
            ...list[idx],
            messageCount: list[idx].messageCount + msgs.length,
            createdAt: list[idx].createdAt, // preserve session start
          };
        } else {
          list.unshift({
            sessionId: sid,
            agentId: id,
            createdAt: msgs[0].createdAt,
            messageCount: msgs.length,
          } as ChatSession);
        }
      }
      list.sort(
        (a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime(),
      );
      return list;
    });

    // 2. append messages for the visible session
    const forActive = activeSession ? bySession.get(activeSession) : undefined;
    if (forActive && forActive.length > 0) {
      setMessages((prev) => {
        const known = new Set(prev.map((m) => m.id));
        const added = forActive.filter((m) => !known.has(m.id));
        if (added.length === 0) return prev;
        return [...prev, ...added].sort((a, b) => a.id - b.id);
      });
    }

    // 3. auto-follow the new session if we weren't pinned to an older one.
    //    "Pinned" = activeSession is set AND it's not the current top of the
    //    list (i.e., the user explicitly clicked an older row).
    setSessions((prev) => {
      if (!prev || prev.length === 0) return prev;
      const topNow = prev[0].sessionId;
      const wasOnTop = !activeSession || activeSession === topNow;
      if (wasOnTop && newestArrivedSession && newestArrivedSession !== activeSession) {
        // Defer the state update to avoid setState-in-render warnings.
        queueMicrotask(() => setActiveSession(newestArrivedSession));
      }
      return prev;
    });
  }, [live.newMessages, activeSession, id]);

  // Belt-and-braces: once a minute, refetch sessions in case a WS frame
  // was dropped during reconnect. Cheap query, idempotent merge.
  useEffect(() => {
    const t = window.setInterval(async () => {
      try {
        const s = await apiGet<ChatSession[] | { list: ChatSession[] }>(
          `/agent/${id}/sessions`,
        );
        const arr = Array.isArray(s) ? s : (s as { list: ChatSession[] }).list;
        if (arr) setSessions(arr);
      } catch { /* ignore */ }
    }, 60_000);
    return () => window.clearInterval(t);
  }, [id]);

  // assessment.updated is a slim envelope — refetch latest so the rail
  // does not render WS payload as a MedicalAssessment (and so manual
  // regenerate HTTP state is not double-applied from a second copy).
  useEffect(() => {
    if (live.assessmentTick <= 0 || regenBusy) return;
    let cancelled = false;
    apiGet<MedicalAssessment | null>(`/agent/${id}/assessment/latest`)
      .then((next) => {
        if (!cancelled && next) setLatest(next);
      })
      .catch(() => { /* ignore */ });
    return () => { cancelled = true; };
  }, [id, live.assessmentTick, regenBusy]);

  // Auto-scroll on new messages
  const scrollerRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!scrollerRef.current) return;
    scrollerRef.current.scrollTo({ top: scrollerRef.current.scrollHeight, behavior: "smooth" });
  }, [messages.length]);

  async function regenerate() {
    if (regenBusy || !isRoot) return;
    setRegenBusy(true);
    try {
      const next = await apiPost<MedicalAssessment>(`/agent/${id}/assessment/regenerate`);
      setLatest(next);
    } catch (e) {
      // surface failure but don't crash
      console.error("regenerate failed:", e);
    } finally {
      setRegenBusy(false);
    }
  }

  const grouped = useMemo(
    () => groupTimelineByDay(buildConversationTimeline(messages), dayLabel),
    [messages],
  );

  const activeSamSession = useMemo(
    () => (activeSamSessionId ? samDiscussionSession(samSessions, activeSamSessionId) : null),
    [activeSamSessionId, samSessions],
  );

  if (agentError) {
    return (
      <EmptyState
        title="Could not load this client"
        body={agentError}
        action={<Link href="/patients" className="btn-secondary">Back to roster</Link>}
      />
    );
  }
  if (!agent) {
    return (
      <div className="px-8 md:px-12 py-12">
        <div className="skeleton h-12 w-64 mb-6" />
        <div className="skeleton h-72 w-full" />
      </div>
    );
  }

  return (
    <>
      <header
        className="px-6 md:px-10 pt-4 pb-3 border-b border-slate-line/70"
        data-testid="client-detail-header"
        data-revel-loaded={revelStatusLoading ? "loading" : revelStatusError ? "error" : revelStatus ? "ready" : "empty"}
      >
        <button
          onClick={() => router.push("/patients")}
          className="inline-flex items-center gap-1.5 text-[12px] uppercase tracking-[0.12em] text-slate-muted hover:text-slate-deep transition mb-2"
        >
          <ChevronLeft size={14} /> Roster
        </button>
        <div className="flex items-start justify-between gap-6 min-w-0">
          <div className="min-w-0">
            <h1 className="display-1 text-slate-deep leading-[1.05]">{agent.agentName}</h1>
            <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-[12px] text-slate-muted">
              {latest?.status === "failed" || latest?.status === "unavailable" ? (
                <span
                  data-testid="assessment-status-failed"
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-chip text-[12px] tracking-tight bg-bone-soft border border-slate-line/70 text-slate-muted"
                >
                  <span className="w-1.5 h-1.5 rounded-full bg-slate-line" />
                  {latest.status === "unavailable" ? "Unavailable" : "Failed"}
                </span>
              ) : (
                <RiskBadge
                  level={latest?.riskLevel ?? null}
                  className="px-2.5 py-1 text-[12px]"
                />
              )}
              {latest?.confidence != null && latest?.status !== "failed" && latest?.status !== "unavailable" && (
                <>
                  <span className="text-slate-line" aria-hidden="true">·</span>
                  <span className="num">confidence {(latest.confidence * 100).toFixed(0)}%</span>
                </>
              )}
              {agent.langCode && (
                <>
                  <span className="text-slate-line" aria-hidden="true">·</span>
                  <span className="font-mono uppercase text-slate-muted">{agent.langCode}</span>
                </>
              )}
              <span className="text-slate-line" aria-hidden="true">·</span>
              <span className="font-mono text-[11px] text-slate-muted/70 truncate" title={agent.id}>
                id {agent.id.slice(0, 12)}…
              </span>
            </div>
          </div>
        </div>
      </header>

      <PrivateKnowledgePanel clientId={id} />

      <section className={PATIENT_DETAIL_SECTION}>
        {/* Left: connections, Revel, knowledge, devices, sessions */}
        <aside className={PATIENT_DETAIL_LEFT}>
          <div className="px-3 pt-4 pb-4 space-y-5 border-b border-slate-line/70">
            <div>
              <SectionLabel>Client</SectionLabel>
              <PanelAction icon={Pencil} label="Edit client" onClick={() => setEditOpen(true)} />
              <PanelAction icon={Plus} label="Attach Agent" onClick={() => setAttachChooserOpen(true)} />
            </div>
            <div>
              <ClientIntegrations
                agentId={id}
                botName={agent.botName}
                agentName={agent.agentName}
                knowledgeTick={knowledgeTick}
                onChanged={() => {
                  setKnowledgeTick((n) => n + 1);
                  if (activeSession) {
                    apiGet<ChatMessage[]>(`/agent/${id}/chat-history/${activeSession}`)
                      .then((m) => setMessages(m ?? []))
                      .catch(() => { /* keep current transcript */ });
                  }
                }}
              />
            </div>
            <div>
              <SectionLabel>Triggers</SectionLabel>
              <ClientTriggersList agentId={id} />
            </div>
            <div>
              <SectionLabel>Agents</SectionLabel>
              {devices.length === 0 && virtualBoundCount === 0 ? (
                <p className="px-2 py-1.5 text-[12px] text-slate-muted leading-relaxed">
                  No Agents bound to this client.
                </p>
              ) : null}
              {devices.length > 0 && (
                <ul className="space-y-2">
                  {devices.map((d) => {
                    const online = isWatcherOnline(d.lastConnectedAt);
                    return (
                      <li
                        key={d.id}
                        className="rounded-card border border-slate-line/70 bg-white/80 px-2.5 py-2"
                      >
                        <div className="text-[13px] tracking-tight text-slate-deep leading-snug">
                          {deviceTitle(d)}
                        </div>
                        <div className="mt-0.5 text-[11px] uppercase tracking-[0.12em] text-slate-muted">Solid</div>
                        <div className="mt-0.5 font-mono text-[11px] text-slate-muted truncate">
                          {d.macAddress}
                        </div>
                        <div className="mt-1.5 flex items-center gap-1.5 text-[11px]">
                          <span
                            className={classNames(
                              "w-1.5 h-1.5 rounded-full",
                              online ? "bg-teal" : "bg-slate-line",
                            )}
                            aria-hidden="true"
                          />
                          <span className={online ? "text-teal-deep" : "text-slate-muted"}>
                            {online ? "Online" : "Bound"}
                          </span>
                          {!online && d.lastConnectedAt ? (
                            <span className="text-slate-muted/80">
                              · {relativeTime(lastConnectedAtIso(d.lastConnectedAt))}
                            </span>
                          ) : null}
                        </div>
                        <DeviceIdEditor device={d} onSaved={refreshAgentAndDevices} />
                      </li>
                    );
                  })}
                </ul>
              )}
              <VirtualAgentBindings
                clientId={id}
                embedded
                attachOpen={virtualAttachOpen}
                onAttachOpenChange={setVirtualAttachOpen}
                onBoundChange={(rows) => setVirtualBoundCount(rows === null ? null : rows.length)}
                onViewSamDiscussion={(request) => {
                  setSamSessions(request.sessions);
                  setSamAgentLabel(virtualAgentLabel(request.agent) || SAM_DISCUSSION_AGENT_LABEL);
                  setCenterMode("sam");
                  setActiveSamSessionId(request.selectedSessionId);
                }}
              />
            </div>
          </div>

          <AskSamDiscussions
            clientId={id}
            selectedSessionId={centerMode === "sam" ? activeSamSessionId : null}
            pollWhileSelected={centerMode === "sam" && activeSamSessionId !== null}
            onSelectSession={(sessionId) => {
              setCenterMode("sam");
              setActiveSamSessionId(sessionId);
              setSamAgentLabel(SAM_DISCUSSION_AGENT_LABEL);
            }}
            onReviewChange={(review) => {
              setSamSessions(review.sessions);
            }}
          />

          <div className="px-3 pt-4 pb-2 flex items-baseline justify-between gap-2">
            <div className="kicker">Sessions</div>
            <span className="text-[11px] tracking-tight text-slate-muted num">
              {sessions?.length ?? 0}
            </span>
          </div>
          <div className="px-2 pb-3 flex-1 overflow-y-auto min-h-[8rem]">
            {!sessions && (
              <div className="px-2 py-3 text-[12px] text-slate-muted">Loading…</div>
            )}
            {sessions && sessions.length === 0 && (
              <div className="px-2 py-3 text-[13px] text-slate-muted leading-relaxed">
                No conversations yet. The first will appear here when the Watcher is used.
              </div>
            )}
            <ul className="space-y-0.5">
              {sessions?.map((s) => {
                const active = centerMode === "watcher" && s.sessionId === activeSession;
                return (
                  <li key={s.sessionId}>
                    <button
                      onClick={() => {
                        setCenterMode("watcher");
                        setActiveSamSessionId(null);
                        setActiveSession(s.sessionId);
                      }}
                      className={classNames(
                        "w-full text-left px-2.5 py-2 rounded-card border transition",
                        active
                          ? "bg-white border-slate-line text-slate-deep"
                          : "border-transparent text-slate hover:bg-white/70",
                      )}
                    >
                      <div className="flex items-baseline justify-between gap-2 text-[13px] tracking-tight">
                        <span className={active ? "text-slate-deep" : ""}>
                          {relativeTime(s.createdAt)}
                        </span>
                        <span className="text-[11px] text-slate-muted num shrink-0">
                          {s.messageCount}
                        </span>
                      </div>
                      <div className="mt-0.5 font-mono text-[10px] tracking-tight text-slate-muted/80 truncate">
                        {shortSessionId(s.sessionId)}
                      </div>
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>

          {isRoot && (
            <div className="mt-auto px-3 py-3 border-t border-slate-line/70">
              <button
                type="button"
                onClick={() => setDeleteOpen(true)}
                className="text-[12px] text-slate-muted hover:text-risk-urgent transition px-2 py-1"
              >
                Delete client
              </button>
            </div>
          )}
        </aside>

        {/* Center: Watcher chat transcript or Ask Sam discussion */}
        <div
          ref={scrollerRef}
          className={PATIENT_DETAIL_CENTER}
          data-testid="client-discussion-center"
          data-discussion-mode={centerMode}
        >
          {centerMode === "sam" ? (
            <div className="max-w-2xl mx-auto w-full" data-testid="sam-discussion-center">
              {!activeSamSessionId && (
                <EmptyState
                  icon={MessageCircle}
                  title="Select an Ask Ashley Discussion"
                  body={
                    samSessions.length > 0
                      ? SAM_CENTER_SELECT_PROMPT
                      : EMPTY_VIRTUAL_AGENT_DISCUSSION
                  }
                />
              )}
              {activeSamSessionId && !activeSamSession && (
                <EmptyState
                  icon={MessageCircle}
                  title="Select an Ask Ashley Discussion"
                  body={SAM_CENTER_SELECT_PROMPT}
                />
              )}
              {activeSamSession && activeSamSession.turns.length === 0 && (
                <EmptyState
                  icon={MessageCircle}
                  title="No messages in this session"
                  body="This Ask Ashley discussion has no completed answers yet."
                />
              )}
              {activeSamSession && activeSamSession.turns.length > 0 && (
                <SamTurnList session={activeSamSession} agentLabel={samAgentLabel} />
              )}
            </div>
          ) : (
            <>
              {loadingMsgs && (
                <div className="space-y-3 max-w-2xl">
                  {Array.from({ length: 4 }).map((_, i) => (
                    <div key={i} className="skeleton h-12 w-2/3" />
                  ))}
                </div>
              )}

              {!loadingMsgs && grouped.length === 0 && (
                <EmptyState
                  icon={MessageCircle}
                  title="No messages in this session"
                  body={
                    samSessions.length > 0
                      ? "When the client speaks to the Watcher, the conversation will stream in here. Or select an Ask Ashley Discussion in the left column."
                      : "When the client speaks to the Watcher, the conversation will stream in here."
                  }
                />
              )}

              {!loadingMsgs && grouped.map((group, gi) => (
                <div key={gi} className="mb-7 max-w-2xl mx-auto">
                  {group.day ? (
                    <div className="flex items-center gap-3 mb-3.5">
                      <div className="kicker">{group.day}</div>
                      <div className="flex-1 h-px grid-rule" />
                    </div>
                  ) : null}
                  <ol className="space-y-4" data-testid="conversation-timeline">
                    {group.items.map((item) => (
                      <TimelineRow key={item.key} item={item} />
                    ))}
                  </ol>
                </div>
              ))}
            </>
          )}
        </div>

        {/* Right: Nexus Assessment Engine */}
        <AssessmentEngineRail
          agentId={id}
          initialProfile={agent.assessmentProfile}
          latest={latest}
          isRoot={isRoot}
          regenBusy={regenBusy}
          onRegenerate={regenerate}
          liveHighlight={live.assessmentTick > 0}
          assessmentTick={live.assessmentTick}
          activeSession={activeSession}
        />
      </section>

      <DeletePatientModal
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
        agentId={id}
        agentName={agent.agentName ?? "this client"}
        onDeleted={(name, cascade) => {
          setDeleteOpen(false);
          toast.push(
            `${name} deleted. ${cascade.devicesUnbound} device${cascade.devicesUnbound === 1 ? "" : "s"} unbound, ${cascade.chatRowsDeleted} chat rows + ${cascade.assessmentsDeleted} assessments removed.`,
            "success",
          );
          router.push("/patients");
        }}
      />

      <EditClientWorkspace
        open={editOpen}
        onClose={() => setEditOpen(false)}
        agent={agent}
        devices={devices}
        onAttachDevice={() => {
          setEditOpen(false);
          setAttachChooserOpen(true);
        }}
        onSaved={async () => {
          setEditOpen(false);
          toast.push("Client updated.", "success");
          await refreshAgentAndDevices();
          setKnowledgeTick((n) => n + 1);
        }}
      />

      <AttachAgentChooserModal
        open={attachChooserOpen}
        onClose={() => setAttachChooserOpen(false)}
        onChooseSolid={() => {
          setAttachChooserOpen(false);
          setSolidAttachOpen(true);
        }}
        onChooseVirtual={() => {
          setAttachChooserOpen(false);
          setVirtualAttachOpen(true);
        }}
      />

      <AttachDeviceModal
        open={solidAttachOpen}
        onClose={() => setSolidAttachOpen(false)}
        agentId={id}
        onAttached={async (res) => {
          setSolidAttachOpen(false);
          if (res.previousAgentId) {
            toast.push("Device was unbound from previous client.", "info");
          } else {
            toast.push("Device attached.", "success");
          }
          await refreshAgentAndDevices();
        }}
      />
    </>
  );
}

function AttachAgentChooserModal({
  open, onClose, onChooseSolid, onChooseVirtual,
}: {
  open: boolean;
  onClose: () => void;
  onChooseSolid: () => void;
  onChooseVirtual: () => void;
}) {
  return (
    <Modal open={open} onClose={onClose} title="Attach Agent" size="md"
      footer={
        <button type="button" onClick={onClose} className="btn-secondary">Cancel</button>
      }
    >
      <div className="space-y-3">
        <p className="text-[13.5px] text-slate-muted leading-relaxed">
          Choose the agent type to attach. Solid and Virtual keep separate bind APIs.
        </p>
        <button
          type="button"
          onClick={onChooseSolid}
          className="w-full text-left rounded-card border border-slate-line/70 bg-white px-3.5 py-3 hover:border-slate-line transition"
          data-testid="attach-agent-choose-solid"
        >
          <div className="text-[14px] tracking-tight text-slate-deep">Solid Agent</div>
          <div className="mt-0.5 text-[12px] text-slate-muted leading-relaxed">
            Physical Watcher — uses the existing device attach workflow.
          </div>
        </button>
        <button
          type="button"
          onClick={onChooseVirtual}
          className="w-full text-left rounded-card border border-slate-line/70 bg-white px-3.5 py-3 hover:border-slate-line transition"
          data-testid="attach-agent-choose-virtual"
        >
          <div className="text-[14px] tracking-tight text-slate-deep">Virtual Agent</div>
          <div className="mt-0.5 text-[12px] text-slate-muted leading-relaxed">
            Software agent — uses the existing virtual-agent bind workflow.
          </div>
        </button>
      </div>
    </Modal>
  );
}

function DeviceIdEditor({
  device, onSaved,
}: {
  device: DeviceRow;
  onSaved: () => void;
}) {
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);

  function begin() {
    setValue(device.clientDeviceId ?? "");
    setEditing(true);
  }

  async function save() {
    if (busy) return;
    setBusy(true);
    try {
      await apiPatch(`/device/${device.id}/client-id`, {
        clientDeviceId: value.trim() || null,
      });
      setEditing(false);
      toast.push(value.trim() ? `Device ID set to ${value.trim()}` : "Device ID cleared", "success");
      onSaved();
    } catch (e) {
      toast.push(e instanceof ApiError ? e.message : "Could not update Device ID.", "error");
    } finally {
      setBusy(false);
    }
  }

  if (!editing) {
    return (
      <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-slate-muted">
        <span className="shrink-0">ID</span>
        <span className="font-mono truncate text-slate-deep/80">
          {device.clientDeviceId ?? "—"}
        </span>
        <button
          type="button"
          onClick={begin}
          aria-label="Edit device ID"
          className="p-0.5 rounded text-slate-muted/70 hover:text-slate-deep hover:bg-slate-line/40"
        >
          <Pencil size={11} />
        </button>
      </div>
    );
  }

  return (
    <div className="mt-1 flex items-center gap-1">
      <input
        className="input font-mono !h-6 !text-[11px] !px-1.5 min-w-0 flex-1"
        maxLength={64}
        autoFocus
        placeholder="external device id"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") save();
          if (e.key === "Escape") setEditing(false);
        }}
        disabled={busy}
      />
      <button
        type="button"
        onClick={save}
        disabled={busy}
        aria-label="Save device ID"
        className="p-1 rounded text-teal hover:bg-teal-tint"
      >
        {busy ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />}
      </button>
      <button
        type="button"
        onClick={() => setEditing(false)}
        disabled={busy}
        aria-label="Cancel"
        className="p-1 rounded text-slate-muted hover:bg-slate-line/40"
      >
        <X size={12} />
      </button>
    </div>
  );
}

interface AttachResponse {
  deviceId: string;
  eui: string;
  agentId: string;
  alias: string | null;
  previousAgentId: string | null;
  deviceType: string | null;
  firmwareType: string | null;
}

function AttachDeviceModal({
  open, onClose, agentId, onAttached,
}: {
  open: boolean;
  onClose: () => void;
  agentId: string;
  onAttached: (res: AttachResponse) => void;
}) {
  const [unbound, setUnbound] = useState<DeviceRow[] | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [alias, setAlias] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setSelectedId("");
    setAlias("");
    setBusy(false);
    setErr(null);
    setLoadErr(null);
    setUnbound(null);
    let cancelled = false;
    apiGet<DeviceRow[]>(UNBOUND_WATCHERS_PATH)
      .then((list) => {
        if (!cancelled) setUnbound(list);
      })
      .catch((e) => {
        if (cancelled) return;
        setLoadErr(e instanceof ApiError ? e.message : "Could not load unbound Watchers.");
        setUnbound([]);
      });
    return () => { cancelled = true; };
  }, [open]);

  const selected = unbound?.find((d) => d.id === selectedId) ?? null;
  const loading = unbound === null;
  const empty = unbound !== null && unbound.length === 0 && !loadErr;
  const canSubmit = canAttachWatcher({
    selectedId,
    unboundCount: unbound?.length ?? 0,
    busy,
    loading,
  });

  function onSelectWatcher(id: string) {
    setSelectedId(id);
    const next = unbound?.find((d) => d.id === id) ?? null;
    setAlias(watcherAliasPrefill(next));
  }

  async function submit() {
    if (!canSubmit || !selected) return;
    setBusy(true); setErr(null);
    try {
      const res = await apiPost<AttachResponse>(
        ATTACH_DEVICE_PATH,
        attachWatcherPayload(agentId, selected, alias),
      );
      onAttached(res);
    } catch (e) {
      setErr(attachWatcherErrorMessage(e));
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open} onClose={onClose} title="Attach a Watcher" size="md"
      footer={
        <>
          <button onClick={onClose} className="btn-secondary">Cancel</button>
          <button
            onClick={submit}
            disabled={!canSubmit}
            className="btn-primary"
            data-testid="attach-device-submit"
          >
            {busy && <Loader2 size={14} className="animate-spin" />}
            <Cpu size={14} /> Attach Agent
          </button>
        </>
      }
    >
      <div className="space-y-5">
        {loading && (
          <div className="text-[13px] text-slate-muted">Loading unbound Watchers…</div>
        )}
        {loadErr && (
          <div className="text-[13px] text-risk-urgent border border-risk-urgent/30 bg-risk-urgent/5 rounded-card px-3 py-2">
            {loadErr}
          </div>
        )}
        {empty && (
          <div
            className="text-[13.5px] text-slate-deep leading-relaxed border border-slate-line/80 bg-bone-soft/60 rounded-card px-3 py-3"
            data-testid="attach-unbound-empty"
          >
            {EMPTY_UNBOUND_WATCHERS}
          </div>
        )}
        {unbound && unbound.length > 0 && (
          <div>
            <label htmlFor="attach-watcher-select" className="label">Select Watcher</label>
            <select
              id="attach-watcher-select"
              className="input"
              value={selectedId}
              onChange={(e) => onSelectWatcher(e.target.value)}
              autoFocus
              data-testid="attach-watcher-select"
            >
              <option value="">Select a Watcher</option>
              {unbound.map((d) => (
                <option key={d.id} value={d.id}>
                  {formatWatcherOption(d)}
                </option>
              ))}
            </select>
          </div>
        )}
        {unbound && unbound.length > 0 && (
          <div>
            <label htmlFor="attach-alias" className="label">Device alias (optional)</label>
            <input
              id="attach-alias" className="input"
              placeholder="e.g. Client A — room 204"
              value={alias}
              onChange={(e) => setAlias(e.target.value)}
            />
          </div>
        )}
        {err && (
          <div className="text-[13px] text-risk-urgent border border-risk-urgent/30 bg-risk-urgent/5 rounded-card px-3 py-2">
            {err}
          </div>
        )}
      </div>
    </Modal>
  );
}

function DeletePatientModal({
  open, onClose, agentId, agentName, onDeleted,
}: {
  open: boolean;
  onClose: () => void;
  agentId: string;
  agentName: string;
  onDeleted: (name: string, cascade: { devicesUnbound: number; chatRowsDeleted: number; assessmentsDeleted: number }) => void;
}) {
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const matches = confirm.trim() === agentName.trim();

  // reset state every time the modal re-opens
  useEffect(() => {
    if (open) { setConfirm(""); setErr(null); setBusy(false); }
  }, [open]);

  async function submit() {
    if (!matches || busy) return;
    setBusy(true); setErr(null);
    try {
      const res = await apiDelete<{ agentName: string; cascade: { devicesUnbound: number; chatRowsDeleted: number; assessmentsDeleted: number } }>(`/agent/${agentId}`);
      onDeleted(res.agentName, res.cascade);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Delete failed.");
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open} onClose={onClose} title="Delete this client?" size="md"
      footer={
        <>
          <button onClick={onClose} className="btn-secondary">Cancel</button>
          <button onClick={submit} disabled={!matches || busy} className="btn-danger">
            {busy && <Loader2 size={14} className="animate-spin" />}
            <Trash2 size={14} /> Delete client
          </button>
        </>
      }
    >
      <div className="flex items-start gap-3 text-[14px] text-slate-deep leading-relaxed">
        <AlertTriangle size={18} className="text-risk-urgent shrink-0 mt-0.5" />
        <div>
          <p>
            <span className="font-medium">{agentName}</span> will be removed permanently from this dashboard, along with every conversation and risk assessment recorded for them.
          </p>
          <ul className="mt-3 space-y-1 text-[13px] text-slate-muted">
            <li>· Bound Watcher devices will be <span className="text-slate-deep">unbound</span> (the physical hardware row is kept so you can re-attach it).</li>
            <li>· All chat history rows will be <span className="text-risk-urgent">deleted</span>.</li>
            <li>· All medical assessments will be <span className="text-risk-urgent">deleted</span>.</li>
            <li>· Any admin scopes pointing at this client will be removed.</li>
          </ul>
          <p className="mt-4 text-[13px]">
            Type the client's name to confirm:
            <br />
            <span className="font-mono text-[13px] mt-2 text-slate-deep">{agentName}</span>
          </p>
          <input
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            className="input mt-2"
            placeholder={agentName}
            autoFocus
          />
        </div>
      </div>
      {err && (
        <div className="mt-4 text-[13px] text-risk-urgent border border-risk-urgent/30 bg-risk-urgent/5 rounded-card px-3 py-2">
          {err}
        </div>
      )}
    </Modal>
  );
}

export default function Page() {
  // We can't trust `useParams()` here. With output:'export' + try_files
  // fallback, Caddy serves the prerendered placeholder HTML for any
  // /patients/<unknown-id>/ URL. That placeholder was generated with
  // the dummy params {id: "_"} baked in, so useParams returns "_" on
  // first paint — and we'd hit /api/agent/_ → 404.
  //
  // Read the actual id from window.location.pathname instead. This matches
  // whatever the browser is currently showing, regardless of which static
  // HTML shell was served.
  const params = useParams<{ id: string }>();
  const [id, setId] = useState<string | null>(null);
  useEffect(() => {
    if (typeof window === "undefined") return;
    const m = window.location.pathname.match(/\/patients\/([^/]+)\/?$/);
    const fromUrl = m?.[1];
    // Prefer the URL value; fall back to useParams in case routing changes.
    setId(fromUrl ?? (params?.id as string | undefined) ?? null);
  }, [params?.id]);

  return (
    <RequireAuth>
      <ToastProvider>
        <AppShell>
          {id && id !== "_" && <PatientDetailView id={id} />}
          {id === "_" && (
            <div className="min-h-[60vh] grid place-items-center text-slate-muted text-[12px] uppercase tracking-[0.12em]">
              loading client…
            </div>
          )}
        </AppShell>
      </ToastProvider>
    </RequireAuth>
  );
}
