"use client";

/**
 * VoiceSelector — per-device voice + speed picker, shown in a centered modal.
 *
 * Renders Agent Personality, Triggers bind, Voice / Speed / Length, Preview, volume, test
 * message, Test Voice, power/sleep, Unbind, and Delete / Reset Device.
 * Personality from GET /api/device/{mac}/personality (MariaDB, never
 * voice_config.json). Voice catalog from GET /api/voices; current voice from
 * GET /api/device/{mac}/voice. Save attempts personality and voice independently.
 * The modal closes only when both succeed. A partial failure is reported
 * without claiming a full save.
 */

import { useEffect, useRef, useState } from "react";
import { Volume2, Loader2, Check, AlertTriangle, Wifi, Trash2, Play, Unlink2 } from "lucide-react";
import { apiGet, apiPut, apiPost, apiBinary, apiDelete, ApiError } from "@/lib/api";
import { classNames } from "@/lib/format";
import { Modal } from "@/components/Modal";
import { AgentTriggersPanel } from "@/components/AgentTriggersPanel";
import { AgentPortalPanel } from "@/components/AgentPortalPanel";
import { AgentPrivateKnowledgePanel } from "@/components/AgentPrivateKnowledgePanel";
import { AgentProfileImportPanel } from "@/components/AgentProfileImportPanel";
import type { AgentDetail, AgentPersonality, DevicePersonalityAssignment, DeviceVoice, VoiceCatalog } from "@/lib/types";
import { PERSONALITY_SECTION_ORDER } from "@/lib/types";
import { groupedVoiceOptions, voiceLabel } from "@/lib/voiceCatalog";
import {
  coercePower,
  DEFAULT_POWER,
  powerHelp,
  SLEEP_MODES,
  SLEEP_TIMEOUTS,
  type DevicePowerSettings,
} from "@/lib/devicePower";

interface Props {
  mac: string;
  deviceId: string;
  agentId?: string | null;
  onDeleted?: () => void;
  open: boolean;
  onClose: () => void;
}

type SaveStatus = "idle" | "saving" | "saved" | "error";
type PreviewStatus = "idle" | "loading" | "playing" | "error";

const DEFAULT_TEST_MESSAGE = "Hello, this is a test message from CareConnect.";

const selectClass =
  "bg-white border border-slate-line/80 rounded-card px-2.5 py-1.5 text-[13px] text-slate-deep tracking-tight focus:outline-none focus:border-teal focus:ring-2 focus:ring-teal/15 transition";

export function VoiceSelector({ mac, deviceId, agentId, onDeleted, open, onClose }: Props) {
  const [catalog, setCatalog] = useState<VoiceCatalog | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [selectedVoice, setSelectedVoice] = useState<string>("");
  const [selectedSpeed, setSelectedSpeed] = useState<string>("");
  const [selectedLength, setSelectedLength] = useState<string>("");
  const [selectedVolume, setSelectedVolume] = useState<number>(80);
  const [personalities, setPersonalities] = useState<AgentPersonality[]>([]);
  const [selectedPersonalityId, setSelectedPersonalityId] = useState<string>("");
  const [personalityUnavailable, setPersonalityUnavailable] = useState(false);
  const [testMessage, setTestMessage] = useState<string>(DEFAULT_TEST_MESSAGE);
  const [power, setPower] = useState<DevicePowerSettings>(DEFAULT_POWER);
  const [powerApplyState, setPowerApplyState] = useState<DeviceVoice["powerApplyState"]>("unset");
  const [powerSaveMessage, setPowerSaveMessage] = useState<string | null>(null);
  const [botName, setBotName] = useState("");

  const [saveStatus, setSaveStatus] = useState<SaveStatus>("idle");
  const [saveError, setSaveError] = useState<string | null>(null);

  const [previewStatus, setPreviewStatus] = useState<PreviewStatus>("idle");
  const [previewError, setPreviewError] = useState<string | null>(null);

  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const [unbindOpen, setUnbindOpen] = useState(false);
  const [unbindBusy, setUnbindBusy] = useState(false);
  const [unbindError, setUnbindError] = useState<string | null>(null);

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const blobUrlRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const [cat, dev, personalityList, assignment] = await Promise.all([
          apiGet<VoiceCatalog>("/voices"),
          apiGet<DeviceVoice>(`/device/${encodeURIComponent(mac)}/voice`),
          apiGet<{ personalities: AgentPersonality[] }>("/personalities").catch(() => ({ personalities: [] })),
          apiGet<DevicePersonalityAssignment>(
            `/device/${encodeURIComponent(mac)}/personality`,
          ),
        ]);
        if (cancelled) return;
        setCatalog(cat);
        setPersonalities(personalityList.personalities || []);
        setSelectedPersonalityId(assignment?.personalityId || "");
        setPersonalityUnavailable(Boolean(assignment?.personalityUnavailable));
        setSelectedVoice(dev.voice || cat.default);
        setSelectedSpeed(dev.speed || cat.default_speed);
        setSelectedLength(dev.response_length || cat.default_length || "brief");
        setSelectedVolume(typeof dev.volume === "number" ? Math.max(0, Math.min(100, dev.volume)) : 80);
        setPower(coercePower({
          sleepTimeoutSec: typeof dev.sleepTimeoutSec === "number" ? dev.sleepTimeoutSec : DEFAULT_POWER.sleepTimeoutSec,
          listenScreenOff: typeof dev.listenScreenOff === "boolean" ? dev.listenScreenOff : DEFAULT_POWER.listenScreenOff,
          sleepMode: dev.sleepMode === "deep_sleep" ? "deep_sleep" : "screen_off",
        }));
        setPowerApplyState(dev.powerApplyState ?? "unset");
        setPowerSaveMessage(null);
      } catch (e) {
        if (cancelled) return;
        setLoadError(e instanceof ApiError ? e.message : "Failed to load voice settings.");
      }
    }

    load();
    return () => { cancelled = true; };
  }, [mac]);

  useEffect(() => {
    let cancelled = false;
    setBotName("");
    if (!agentId) return;
    apiGet<AgentDetail>(`/agent/${encodeURIComponent(agentId)}`)
      .then((agent) => {
        if (!cancelled) setBotName((agent.botName || "").trim());
      })
      .catch(() => {
        if (!cancelled) setBotName("");
      });
    return () => { cancelled = true; };
  }, [agentId]);

  useEffect(() => {
    return () => {
      stopAudio();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function stopAudio() {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }
    if (blobUrlRef.current) {
      URL.revokeObjectURL(blobUrlRef.current);
      blobUrlRef.current = null;
    }
  }

  async function playPreview(text?: string) {
    setPreviewStatus("loading");
    setPreviewError(null);
    stopAudio();

    try {
      const blob = await apiBinary("/voice/preview", {
        method: "POST",
        body: JSON.stringify({
          voice: selectedVoice,
          speed: selectedSpeed,
          text: text && text.trim() ? text : undefined,
        }),
      });
      const url = URL.createObjectURL(blob);
      blobUrlRef.current = url;
      const audio = new Audio(url);
      audio.volume = Math.max(0, Math.min(1, selectedVolume / 100));
      audioRef.current = audio;

      audio.onended = () => {
        setPreviewStatus("idle");
        stopAudio();
      };
      audio.onerror = () => {
        setPreviewStatus("error");
        setPreviewError("Audio playback failed.");
        stopAudio();
      };

      setPreviewStatus("playing");
      await audio.play();
    } catch (e) {
      setPreviewStatus("error");
      setPreviewError(e instanceof ApiError ? e.message : "Preview failed.");
    }
  }

  function updatePower(patch: Partial<DevicePowerSettings>) {
    setPower((prev) => {
      const next = { ...prev, ...patch };
      if (patch.sleepMode === "deep_sleep") next.listenScreenOff = false;
      if (patch.listenScreenOff === true) next.sleepMode = "screen_off";
      return coercePower(next);
    });
    setSaveStatus("idle");
    setPowerSaveMessage(null);
  }

  async function handleSave() {
    if (saveStatus === "saving") return;
    setSaveStatus("saving");
    setSaveError(null);
    let personalityOk = false;
    let voiceOk = false;
    let voiceSaved: DeviceVoice | null = null;
    let personalityErr: string | null = null;
    let voiceErr: string | null = null;
    try {
      await apiPut<DevicePersonalityAssignment>(
        `/device/${encodeURIComponent(mac)}/personality`,
        { personalityId: selectedPersonalityId.trim() || null },
      );
      personalityOk = true;
    } catch (e) {
      personalityErr = e instanceof ApiError ? e.message : "Agent Personality save failed.";
    }
    try {
      voiceSaved = await apiPut<DeviceVoice>(
        `/device/${encodeURIComponent(mac)}/voice`,
        {
          voice: selectedVoice,
          speed: selectedSpeed,
          response_length: selectedLength,
          volume: selectedVolume,
          sleepTimeoutSec: power.sleepTimeoutSec,
          listenScreenOff: power.listenScreenOff,
          sleepMode: power.sleepMode,
        },
      );
      voiceOk = true;
    } catch (e) {
      voiceErr = e instanceof ApiError ? e.message : "Voice settings save failed.";
    }
    if (personalityOk && voiceOk && voiceSaved) {
      setPowerApplyState(voiceSaved.powerApplyState ?? "unset");
      setPowerSaveMessage(voiceSaved.powerSaveMessage ?? null);
      setSaveStatus("saved");
      onClose();
      return;
    }
    const parts: string[] = [];
    if (personalityOk) {
      parts.push("Agent Personality was saved.");
    } else {
      parts.push(
        personalityErr
          ? `Agent Personality was not saved: ${personalityErr}`
          : "Agent Personality was not saved.",
      );
    }
    if (voiceOk) {
      parts.push("Voice settings were saved.");
    } else {
      parts.push(
        voiceErr
          ? `Voice settings were not saved: ${voiceErr}`
          : "Voice settings were not saved.",
      );
    }
    if (voiceOk && voiceSaved) {
      setPowerApplyState(voiceSaved.powerApplyState ?? "unset");
      setPowerSaveMessage(voiceSaved.powerSaveMessage ?? null);
    }
    setSaveStatus("error");
    setSaveError(parts.join(" "));
  }

  async function handleUnbind() {
    if (unbindBusy) return;
    setUnbindBusy(true);
    setUnbindError(null);
    try {
      await apiPost(`/device/${encodeURIComponent(deviceId)}/unbind`);
      setUnbindOpen(false);
      onDeleted?.();
    } catch (e) {
      setUnbindError(e instanceof ApiError ? e.message : "Unbind failed.");
      setUnbindBusy(false);
    }
  }

  async function handleDelete() {
    if (deleteBusy) return;
    setDeleteBusy(true);
    setDeleteError(null);
    try {
      await apiDelete(`/device/${encodeURIComponent(deviceId)}`);
      setDeleteOpen(false);
      onDeleted?.();
    } catch (e) {
      setDeleteError(e instanceof ApiError ? e.message : "Delete failed.");
      setDeleteBusy(false);
    }
  }

  const nestedConfirmOpen = unbindOpen || deleteOpen;
  const closeBlocked = saveStatus === "saving" || unbindBusy || deleteBusy || nestedConfirmOpen;

  function requestClose() {
    if (closeBlocked) return;
    onClose();
  }

  const personalitySelectId = `personality-${mac}`;
  const voiceSelectId = `voice-${mac}`;
  const speedSelectId = `speed-${mac}`;
  const lengthSelectId = `length-${mac}`;
  const volumeId = `volume-${mac}`;
  const testMsgId = `test-msg-${mac}`;

  const selectedVoiceObj = catalog?.voices.find((v) => v.id === selectedVoice);
  const isEdgeVoice = selectedVoiceObj ? !selectedVoiceObj.local : false;
  const previewBusy = previewStatus === "loading" || previewStatus === "playing";
  const bound = Boolean(agentId);
  const saving = saveStatus === "saving";
  const title = botName ? `Control for ${botName}` : "Control";

  const footer = (
    <div className="flex w-full flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-2">
        {bound && catalog && (
          <button
            type="button"
            onClick={() => { setUnbindError(null); setUnbindOpen(true); }}
            className="btn-secondary text-[12px] px-3 py-1.5 gap-1.5"
            aria-label="Unbind this Watcher from the current client"
          >
            <Unlink2 size={13} strokeWidth={1.75} />
            Unbind
          </button>
        )}
        {catalog && (
          <button
            type="button"
            onClick={() => { setDeleteError(null); setDeleteOpen(true); }}
            className="btn-danger text-[12px] px-3 py-1.5 gap-1.5"
            aria-label="Delete / Reset Device"
          >
            <Trash2 size={13} strokeWidth={1.75} />
            Delete / Reset Device
          </button>
        )}
      </div>
      <div className="flex items-center gap-2 ml-auto">
        <button
          type="button"
          onClick={requestClose}
          disabled={closeBlocked}
          className="btn-secondary text-[12px] px-3 py-1.5"
        >
          Cancel
        </button>
        <button
          type="button"
          onClick={handleSave}
          disabled={saving || !catalog}
          className={classNames(
            "btn-primary text-[12px] px-3 py-1.5 gap-1.5",
            saving && "opacity-60 pointer-events-none",
            saveStatus === "saved" && "bg-teal-deep",
          )}
          aria-label="Save voice settings for this device"
        >
          {saving ? (
            <Loader2 size={13} className="animate-spin" strokeWidth={1.75} />
          ) : saveStatus === "saved" ? (
            <Check size={13} strokeWidth={2} />
          ) : null}
          {saving ? "Saving…" : saveStatus === "saved" ? "Saved" : "Save"}
        </button>
      </div>
    </div>
  );

  return (
    <>
      <Modal
        open={open}
        onClose={requestClose}
        title={title}
        size="xl"
        centered
        panelClassName="bg-bone-soft"
        footer={footer}
      >
        {loadError && (
          <div className="space-y-4">
            <div className="flex items-center gap-1.5 text-[12px] text-risk-urgent py-1">
              <AlertTriangle size={13} strokeWidth={1.75} />
              {loadError}
            </div>
            {agentId && (
              <>
                <AgentPortalPanel agentId={agentId} />
                <AgentPrivateKnowledgePanel kind="solid" deviceId={deviceId} />
                <AgentProfileImportPanel kind="solid" deviceId={deviceId} />
                <AgentTriggersPanel agentId={agentId} />
              </>
            )}
          </div>
        )}

        {!loadError && !catalog && (
          <div className="flex flex-col gap-3 py-1">
            <div className="flex items-center gap-3">
              <div className="skeleton h-7 w-40 rounded-card" />
              <div className="skeleton h-7 w-28 rounded-card" />
              <div className="skeleton h-7 w-16 rounded-card" />
              <div className="skeleton h-7 w-12 rounded-card" />
            </div>
            <div className="skeleton h-8 w-full rounded-card" />
            <div className="skeleton h-16 w-full rounded-card" />
          </div>
        )}

        {catalog && (
          <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-1 min-w-0">
              <label
                htmlFor={personalitySelectId}
                className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium"
              >
                Agent Personality
              </label>
              <select
                id={personalitySelectId}
                value={selectedPersonalityId}
                onChange={(e) => {
                  setSelectedPersonalityId(e.target.value);
                  setPersonalityUnavailable(false);
                  setSaveStatus("idle");
                }}
                className={selectClass}
                aria-label="Agent Personality"
              >
                <option value="">Use Client Default</option>
                {selectedPersonalityId &&
                !personalities.some((p) => p.id === selectedPersonalityId) ? (
                  <option value={selectedPersonalityId}>Currently assigned</option>
                ) : null}
                {PERSONALITY_SECTION_ORDER.map((section) => {
                  const rows = personalities.filter((p) => {
                    const cat = String(p.category || "custom");
                    const key = ["system", "sales", "care"].includes(cat) ? cat : "custom";
                    return key === section.key && p.isActive;
                  });
                  if (rows.length === 0) return null;
                  return (
                    <optgroup key={section.key} label={section.label}>
                      {rows.map((p) => (
                        <option key={p.id} value={p.id}>{p.name}</option>
                      ))}
                    </optgroup>
                  );
                })}
              </select>
              {personalityUnavailable ? (
                <div className="text-[11px] text-slate-muted">
                  The previously assigned personality is no longer available. Using the client default until you save a new choice.
                </div>
              ) : (
                <div className="text-[11px] text-slate-muted">
                  This Watcher only. Other devices on the same client keep their own assignment. Applies on the next conversation.
                </div>
              )}
            </div>
            <div className="flex flex-col gap-1 min-w-0">
              <div className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium">
                Portal information
              </div>
              {agentId ? (
                <AgentPortalPanel agentId={agentId} />
              ) : (
                <div className="text-[11px] text-slate-muted">
                  Bind this Watcher to a client before configuring Portal information.
                </div>
              )}
            </div>
            <div className="flex flex-col gap-1 min-w-0">
              <AgentPrivateKnowledgePanel kind="solid" deviceId={deviceId} />
            </div>
            <div className="flex flex-col gap-1 min-w-0">
              <AgentProfileImportPanel kind="solid" deviceId={deviceId} />
            </div>
            <div className="flex flex-col gap-1 min-w-0">
              <div className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium">
                Triggers
              </div>
              {agentId ? (
                <AgentTriggersPanel agentId={agentId} />
              ) : (
                <div className="text-[11px] text-slate-muted">
                  Bind this Watcher to a client before binding a trigger library.
                </div>
              )}
            </div>
            <div className="flex flex-wrap items-end gap-3">
              <div className="flex flex-col gap-1 min-w-0">
                <label
                  htmlFor={voiceSelectId}
                  className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium"
                >
                  Voice
                </label>
                <select
                  id={voiceSelectId}
                  value={selectedVoice}
                  onChange={(e) => {
                    setSelectedVoice(e.target.value);
                    setSaveStatus("idle");
                  }}
                  className={classNames(selectClass, "min-w-[160px]")}
                  aria-label="Voice"
                >
                  {groupedVoiceOptions(catalog.voices, selectedVoice).map((group) => (
                    <optgroup key={group.key} label={group.label}>
                      {group.voices.map((v) => (
                        <option key={v.id} value={v.id}>
                          {voiceLabel(v)}{v.recommended ? " ★" : ""}{!v.local ? " (Edge)" : ""}
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </select>
                {isEdgeVoice ? (
                  <span className="flex items-center gap-1 text-[11px] text-slate-muted">
                    <Wifi size={10} strokeWidth={1.75} />
                    needs internet
                  </span>
                ) : (
                  <span className="h-[16px]" aria-hidden />
                )}
              </div>

              <div className="flex flex-col gap-1 min-w-0">
                <label
                  htmlFor={speedSelectId}
                  className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium"
                >
                  Speed
                </label>
                <select
                  id={speedSelectId}
                  value={selectedSpeed}
                  onChange={(e) => {
                    setSelectedSpeed(e.target.value);
                    setSaveStatus("idle");
                  }}
                  className={classNames(selectClass, "min-w-[140px]")}
                  aria-label="Speed"
                >
                  {catalog.speeds.map((s) => (
                    <option key={s.id} value={s.id}>{s.label}</option>
                  ))}
                </select>
                <span className="h-[16px]" aria-hidden />
              </div>

              <div className="flex flex-col gap-1 min-w-0">
                <label
                  htmlFor={lengthSelectId}
                  className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium"
                >
                  Length
                </label>
                <select
                  id={lengthSelectId}
                  value={selectedLength}
                  onChange={(e) => {
                    setSelectedLength(e.target.value);
                    setSaveStatus("idle");
                  }}
                  className={classNames(selectClass, "min-w-[140px]")}
                  aria-label="Response length"
                >
                  {(catalog.lengths || []).map((l) => (
                    <option key={l.id} value={l.id}>{l.label}</option>
                  ))}
                </select>
                <span className="h-[16px]" aria-hidden />
              </div>

              <div className="flex items-end pb-[20px] ml-auto">
                <button
                  type="button"
                  onClick={() => playPreview()}
                  disabled={previewBusy}
                  className={classNames(
                    "btn-secondary text-[12px] px-3 py-1.5 gap-1.5",
                    previewBusy && "opacity-60 pointer-events-none",
                  )}
                  aria-label="Preview voice"
                  title="Play a short preview with the selected voice and speed"
                >
                  {previewStatus === "loading" ? (
                    <Loader2 size={13} className="animate-spin" strokeWidth={1.75} />
                  ) : (
                    <Volume2 size={13} strokeWidth={1.75} />
                  )}
                  {previewStatus === "playing" ? "Playing…" : previewStatus === "loading" ? "Synthesising…" : "Preview"}
                </button>
              </div>
            </div>

            <div className="flex flex-wrap items-end gap-3">
              <div className="flex flex-col gap-1 min-w-[220px] flex-1">
                <label
                  htmlFor={volumeId}
                  className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium"
                >
                  Volume (%)
                </label>
                <div className="flex items-center gap-3">
                  <input
                    id={volumeId}
                    type="range"
                    min={0}
                    max={100}
                    value={selectedVolume}
                    onChange={(e) => {
                      setSelectedVolume(Number(e.target.value));
                      setSaveStatus("idle");
                    }}
                    className="flex-1 accent-teal h-1.5 cursor-pointer"
                    aria-label="Volume"
                  />
                  <input
                    type="number"
                    min={0}
                    max={100}
                    value={selectedVolume}
                    onChange={(e) => {
                      const n = Number(e.target.value);
                      if (Number.isNaN(n)) return;
                      setSelectedVolume(Math.max(0, Math.min(100, Math.round(n))));
                      setSaveStatus("idle");
                    }}
                    className="input !h-8 !px-2 !text-[13px] w-16 num"
                    aria-label="Volume percent"
                  />
                </div>
              </div>

              <div className="flex flex-col gap-1 min-w-[240px] flex-[2]">
                <label
                  htmlFor={testMsgId}
                  className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium"
                >
                  Test message
                </label>
                <input
                  id={testMsgId}
                  type="text"
                  value={testMessage}
                  onChange={(e) => setTestMessage(e.target.value)}
                  className="input !h-8 !text-[13px]"
                  placeholder={DEFAULT_TEST_MESSAGE}
                  aria-label="Test message"
                />
              </div>

              <button
                type="button"
                onClick={() => playPreview(testMessage)}
                disabled={previewBusy}
                className={classNames(
                  "btn-secondary text-[12px] px-3 py-1.5 gap-1.5 mb-0.5",
                  previewBusy && "opacity-60 pointer-events-none",
                )}
                aria-label="Test voice with custom message"
              >
                {previewStatus === "loading" ? (
                  <Loader2 size={13} className="animate-spin" strokeWidth={1.75} />
                ) : (
                  <Play size={13} strokeWidth={1.75} />
                )}
                Test Voice
              </button>
            </div>

            <div className="flex flex-col gap-2 pt-1">
              <div className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium">
                Power / Sleep
              </div>
              <div className="flex flex-wrap items-end gap-3">
                <div className="flex flex-col gap-1 min-w-0">
                  <label
                    htmlFor={`sleep-timeout-${mac}`}
                    className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium"
                  >
                    Sleep after inactivity
                  </label>
                  <select
                    id={`sleep-timeout-${mac}`}
                    value={power.sleepTimeoutSec}
                    onChange={(e) => updatePower({ sleepTimeoutSec: Number(e.target.value) })}
                    className={classNames(selectClass, "min-w-[140px]")}
                  >
                    {SLEEP_TIMEOUTS.map((t) => (
                      <option key={t.sec} value={t.sec}>{t.label}</option>
                    ))}
                  </select>
                </div>
                <div className="flex flex-col gap-1 min-w-0">
                  <label
                    htmlFor={`listen-screen-${mac}`}
                    className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium"
                  >
                    Listen while screen is off
                  </label>
                  <select
                    id={`listen-screen-${mac}`}
                    value={power.listenScreenOff ? "on" : "off"}
                    onChange={(e) => updatePower({ listenScreenOff: e.target.value === "on" })}
                    className={classNames(selectClass, "min-w-[120px]")}
                  >
                    <option value="on">On</option>
                    <option value="off">Off</option>
                  </select>
                </div>
                <div className="flex flex-col gap-1 min-w-0 flex-1">
                  <label
                    htmlFor={`sleep-mode-${mac}`}
                    className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium"
                  >
                    Sleep mode
                  </label>
                  <select
                    id={`sleep-mode-${mac}`}
                    value={power.sleepMode}
                    onChange={(e) => updatePower({ sleepMode: e.target.value as DevicePowerSettings["sleepMode"] })}
                    className={classNames(selectClass, "min-w-[150px]")}
                  >
                    {SLEEP_MODES.map((m) => (
                      <option key={m.id} value={m.id}>{m.label}</option>
                    ))}
                  </select>
                </div>
              </div>
              <p className="text-[12px] text-slate-muted leading-snug max-w-2xl">
                {powerHelp(power)}
                {power.sleepMode === "deep_sleep" ? " Deep sleep disconnects Wi-Fi and voice listening until the Watcher wakes." : ""}
              </p>
              {powerApplyState === "applied" && (
                <p className="text-[12px] text-teal-deep">Applied</p>
              )}
              {powerApplyState === "pending_offline" && (
                <p className="text-[12px] text-slate-muted">Pending device reconnect</p>
              )}
              {powerApplyState === "pending_ack" && (
                <p className="text-[12px] text-slate-muted">Waiting for Watcher to apply</p>
              )}
            </div>

            {!previewError && !saveError && previewStatus === "idle" && saveStatus === "idle" && (
              <div className="flex items-center gap-1.5 text-[12px] text-teal-deep">
                <Check size={12} strokeWidth={2} />
                {powerSaveMessage || "Voice settings ready. Click Test Voice to hear a sample."}
              </div>
            )}
            {saveStatus === "saved" && powerSaveMessage && (
              <div className="flex items-center gap-1.5 text-[12px] text-teal-deep">
                <Check size={12} strokeWidth={2} />
                {powerSaveMessage}
              </div>
            )}

            {previewError && (
              <div className="flex items-center gap-1.5 text-[12px] text-risk-urgent">
                <AlertTriangle size={12} strokeWidth={1.75} />
                {previewError}
              </div>
            )}
            {saveError && (
              <div className="flex items-center gap-1.5 text-[12px] text-risk-urgent">
                <AlertTriangle size={12} strokeWidth={1.75} />
                {saveError}
              </div>
            )}
          </div>
        )}
      </Modal>

      <Modal
        open={unbindOpen}
        onClose={() => { if (!unbindBusy) setUnbindOpen(false); }}
        title="Unbind this Watcher?"
        size="md"
        zClassName="z-[90]"
        footer={
          <>
            <button
              type="button"
              onClick={() => setUnbindOpen(false)}
              disabled={unbindBusy}
              className="btn-secondary"
            >
              Cancel
            </button>
            <button type="button" onClick={handleUnbind} disabled={unbindBusy} className="btn-primary">
              {unbindBusy && <Loader2 size={14} className="animate-spin" />}
              <Unlink2 size={14} />
              Unbind
            </button>
          </>
        }
      >
        <div className="flex items-start gap-3 text-[14px] text-slate-deep leading-relaxed">
          <Unlink2 size={18} className="text-teal-deep shrink-0 mt-0.5" />
          <p>
            This will remove the Watcher from the current client and return it to the unbound device pool. The client/person will not be deleted.
          </p>
        </div>
        {unbindError && (
          <div className="mt-4 text-[13px] text-risk-urgent border border-risk-urgent/30 bg-risk-urgent/5 rounded-card px-3 py-2">
            {unbindError}
          </div>
        )}
      </Modal>

      <Modal
        open={deleteOpen}
        onClose={() => { if (!deleteBusy) setDeleteOpen(false); }}
        title="Delete / Reset Device?"
        size="md"
        zClassName="z-[90]"
        footer={
          <>
            <button
              type="button"
              onClick={() => setDeleteOpen(false)}
              disabled={deleteBusy}
              className="btn-secondary"
            >
              Cancel
            </button>
            <button type="button" onClick={handleDelete} disabled={deleteBusy} className="btn-danger">
              {deleteBusy && <Loader2 size={14} className="animate-spin" />}
              <Trash2 size={14} />
              Delete / Reset Device
            </button>
          </>
        }
      >
        <div className="flex items-start gap-3 text-[14px] text-slate-deep leading-relaxed">
          <AlertTriangle size={18} className="text-risk-urgent shrink-0 mt-0.5" />
          <p>
            This will remove the Watcher from CareConnect. The client/person will not be deleted. If the Watcher reconnects, Nexus will automatically register it again as an unbound device.
          </p>
        </div>
        {deleteError && (
          <div className="mt-4 text-[13px] text-risk-urgent border border-risk-urgent/30 bg-risk-urgent/5 rounded-card px-3 py-2">
            {deleteError}
          </div>
        )}
      </Modal>
    </>
  );
}
