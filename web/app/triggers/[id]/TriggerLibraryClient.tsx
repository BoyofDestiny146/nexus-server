"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Plus, Trash2 } from "lucide-react";
import { apiDelete, apiGet, apiPost, apiPut, ApiError } from "@/lib/api";
import { parseTriggerLibraryId } from "@/lib/triggerLibraryPath";
import { defaultTriggerArguments, formatTriggerArguments } from "@/lib/triggerCommandArgs";
import { parseKeywords, zoneFromArguments } from "@/lib/triggerZones";
import { AppShell, PageHeader } from "@/components/AppShell";
import { RequireAuth } from "@/components/RequireAuth";
import { Modal } from "@/components/Modal";

interface TriggerAction {
  type: string;
  order?: number;
  condition?: string;
  text?: string;
  commandName?: string;
  arguments?: Record<string, unknown>;
  message?: string;
  severity?: string;
  minSeverity?: string;
  knowledgeBaseIds?: number[];
  question?: string;
  informationType?: string;
  requestMode?: string;
  metric?: string;
  sensorType?: string;
  registeredDeviceId?: string;
  deviceId?: string;
  messageText?: string;
  mediaId?: string;
}

interface TriggerItem {
  id: number;
  name: string;
  description?: string | null;
  phrases: string[];
  matchingMethod: string;
  commandName: string;
  arguments: Record<string, unknown>;
  spokenResponse?: string | null;
  priority: number;
  cooldownSeconds: number;
  enabled: boolean;
  zoneName?: string | null;
  actions?: TriggerAction[];
}

interface LibraryDetail {
  id: number;
  name: string;
  description?: string | null;
  enabled: boolean;
  revision: number;
  libraryType?: string;
  assignedAgents: Array<{ agentId: string; agentName: string; pendingReview: boolean }>;
  triggers: TriggerItem[];
  history?: Array<{ action: string; agentId?: string | null; createdAt?: string | null }>;
}

interface Meta {
  commands: string[];
  matchingMethods: string[];
  portalSensorTypes?: string[];
  portalSensorTypeLabels?: Record<string, string>;
  portalMetrics?: Record<string, string[]>;
}

const HOMEY_SENSOR_TYPES = new Set([
  "homey",
  "smokeAlarm",
  "doorWindow",
  "motionDetector",
  "heatDetector",
  "airQualitySensor",
  "tempHumidity",
  "vibrationSensor",
  "waterLeakSensor",
  "smartButton",
]);

const SENSOR_LABELS: Record<string, string> = {
  j_style: "J-Style",
  bio_ev: "Bio-EV",
  brief: "Brief",
  homey: "Homey",
  smokeAlarm: "Smoke alarm",
  doorWindow: "Door / window",
  motionDetector: "Motion detector",
  heatDetector: "Heat detector",
  airQualitySensor: "Air quality sensor",
  tempHumidity: "Temperature / humidity",
  vibrationSensor: "Vibration sensor",
  waterLeakSensor: "Water leak sensor",
  smartButton: "Smart button",
  unknown: "Unknown",
};

const METRIC_LABELS: Record<string, string> = {
  heartRate: "Heart rate",
  bloodPressure: "Blood pressure",
  spo2: "Blood oxygen",
  skinTemperatureC: "Skin temperature",
  hrv: "HRV",
  steps: "Steps",
  battery: "Battery",
  calories: "Calories",
  distance: "Distance",
  charging: "Charging",
  activity: "Activity",
  sleep: "Sleep",
  briefTemperature: "Brief temperature",
  briefHumidity: "Brief humidity",
  sensorTemperature: "Sensor temperature",
  remainingBattery: "Remaining battery",
  positionForwardBackward: "Forward / backward position",
  positionLeftRight: "Left / right position",
  positionRotation: "Rotation",
  activityStatus: "Activity status",
  nh3DensityPpm: "Ammonia density",
  fallDetected: "Recorded fall flag",
  minG: "Minimum g",
  impactG: "Impact g",
  lowGDurationMs: "Low-g duration",
  impactAfterLowGMs: "Impact after low-g",
  pitchDelta: "Pitch delta",
  rollDelta: "Roll delta",
  settleDelayMs: "Settle delay",
  settledMeanG: "Settled mean g",
  settledStdG: "Settled standard g",
  settledPitch: "Settled pitch",
  settledRoll: "Settled roll",
  measure_temperature: "Temperature",
  measure_humidity: "Humidity",
  measure_battery: "Battery",
  alarm_motion: "Motion alarm state",
  alarm_contact: "Contact alarm state",
  alarm_smoke: "Smoke alarm state",
  alarm_heat: "Heat alarm state",
  alarm_water: "Water alarm state",
  alarm_tamper: "Tamper alarm state",
  alarm_generic: "Alarm state",
  measure_luminance: "Luminance",
  measure_pressure: "Pressure",
  measure_co2: "Carbon dioxide",
  measure_pm25: "PM2.5",
  measure_tvoc: "TVOC",
  measure_noise: "Noise",
  measure_gust_strength: "Gust strength",
  measure_wind_strength: "Wind strength",
  measure_ultraviolet: "Ultraviolet",
  measure_gust_angle: "Gust angle",
  measure_wind_angle: "Wind angle",
  measure_rain: "Rain",
};

function metricsForSensor(meta: Meta | null, sensorType: string): string[] {
  const table = meta?.portalMetrics || {};
  if (table[sensorType]?.length) return table[sensorType];
  if (sensorType === "brief" && table.bio_ev?.length) return table.bio_ev;
  if (HOMEY_SENSOR_TYPES.has(sensorType) && table.homey?.length) return table.homey;
  return [];
}

const MESSAGE_COMMANDS = new Set(["revel_show_message", "nexus_show_message"]);
const MEDIA_COMMANDS = new Set(["revel_show_image", "nexus_show_image", "revel_play_video", "nexus_play_video"]);

const EMPTY = {
  name: "",
  description: "",
  phrases: "",
  matchingMethod: "keyword",
  zoneName: "",
  commandName: "nexus_show_zone",
  arguments: '{\n  "v": 1,\n  "zone": ""\n}',
  spokenResponse: "",
  messageText: "",
  mediaId: "",
  runAssessment: true,
  notifyCaregiver: false,
  notifyMessage: "",
  severity: "elevated",
  minSeverity: "elevated",
  portalLookup: false,
  knowledgeBaseIds: "",
  portalQuestion: "",
  portalRequest: false,
  requestMode: "structured",
  informationType: "latest_sensor_measurement",
  sensorType: "j_style",
  metric: "heartRate",
  registeredDeviceId: "",
  showAdvanced: false,
  priority: 0,
  cooldownSeconds: 0,
  enabled: true,
};

export default function TriggerLibraryClient() {
  return (
    <RequireAuth>
      <AppShell>
        <LibraryView />
      </AppShell>
    </RequireAuth>
  );
}

function LibraryView() {
  const params = useParams<{ id: string }>();
  const [id, setId] = useState<string | null>(null);
  const [library, setLibrary] = useState<LibraryDetail | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<TriggerItem | null>(null);
  const [form, setForm] = useState(EMPTY);
  const careLibrary = library?.libraryType === "care_wellness";

  useEffect(() => {
    if (typeof window === "undefined") return;
    const fromUrl = parseTriggerLibraryId(window.location.pathname, window.location.search);
    const nextId = fromUrl ?? (params?.id && params.id !== "_" ? params.id : null);
    setId(nextId);
    if (!nextId) setError("Library id is missing.");
  }, [params?.id]);

  const reload = useCallback(async () => {
    if (!id || id === "_") return;
    try {
      const [detail, info] = await Promise.all([
        apiGet<LibraryDetail>(`/trigger-libraries/${id}`),
        apiGet<Meta>("/trigger-libraries/meta"),
      ]);
      setLibrary(detail);
      setMeta(info);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Failed to load library.");
    }
  }, [id]);

  useEffect(() => { void reload(); }, [reload]);

  function openCreate() {
    setEditing(null);
    setForm({
      ...EMPTY,
      matchingMethod: "keyword",
    });
    setEditorOpen(true);
  }

  function changeCommand(commandName: string) {
    const defaults = defaultTriggerArguments(commandName);
    setForm({
      ...form,
      commandName,
      arguments: formatTriggerArguments(commandName),
      messageText: typeof defaults.text === "string" ? defaults.text : form.messageText,
      mediaId: typeof defaults.mediaId === "string" ? defaults.mediaId : form.mediaId,
    });
  }

  function openEdit(item: TriggerItem) {
    const notify = (item.actions || []).find((action) => action.type === "caregiver_notification");
    const portal = (item.actions || []).find((action) => action.type === "portal_information");
    const portalRequest = (item.actions || []).find((action) => action.type === "portal_information_request");
    const assessment = (item.actions || []).find((action) => action.type === "care_wellness_assessment");
    setEditing(item);
    setForm({
      name: item.name,
      description: item.description || "",
      phrases: item.phrases.join("\n"),
      matchingMethod: item.matchingMethod,
      zoneName: item.zoneName || zoneFromArguments(item.arguments) || "",
      commandName: item.commandName,
      arguments: JSON.stringify(item.arguments || {}, null, 2),
      spokenResponse: item.spokenResponse || "",
      messageText: String(item.arguments?.text || ""),
      mediaId: String(item.arguments?.mediaId || ""),
      runAssessment: Boolean(assessment) || careLibrary,
      notifyCaregiver: Boolean(notify),
      notifyMessage: notify?.message || "",
      severity: notify?.severity || "elevated",
      minSeverity: notify?.minSeverity || "elevated",
      portalLookup: Boolean(portal),
      knowledgeBaseIds: (portal?.knowledgeBaseIds || []).join(", "),
      portalQuestion: portal?.question || "",
      portalRequest: Boolean(portalRequest),
      requestMode: portalRequest?.requestMode === "conversational" ? "conversational" : "structured",
      informationType: portalRequest?.informationType || "latest_sensor_measurement",
      sensorType: portalRequest ? (portalRequest.sensorType || "") : "j_style",
      metric: portalRequest ? (portalRequest.metric || "") : "heartRate",
      registeredDeviceId: portalRequest?.registeredDeviceId || portalRequest?.deviceId || "",
      showAdvanced: false,
      priority: item.priority,
      cooldownSeconds: item.cooldownSeconds,
      enabled: item.enabled,
    });
    setEditorOpen(true);
  }

  function careActions() {
    const actions: TriggerAction[] = [];
    if (form.spokenResponse.trim()) {
      actions.push({ type: "spoken_response", order: 10, condition: "always", text: form.spokenResponse.trim() });
    }
    if (form.runAssessment) {
      actions.push({ type: "care_wellness_assessment", order: 20, condition: "always" });
    }
    if (form.portalLookup) {
      actions.push({
        type: "portal_information",
        order: 30,
        condition: "always",
        knowledgeBaseIds: form.knowledgeBaseIds.split(",").map((part) => Number(part.trim())).filter((value) => value > 0),
        question: form.portalQuestion.trim(),
      });
    }
    if (form.portalRequest) {
      const portalAction: TriggerAction = {
        type: "portal_information_request",
        order: 35,
        condition: "always",
        informationType: form.informationType,
      };
      if (form.requestMode === "conversational") {
        portalAction.requestMode = "conversational";
      }
      if (form.informationType === "latest_sensor_measurement") {
        if (form.sensorType) portalAction.sensorType = form.sensorType;
        if (form.metric) portalAction.metric = form.metric;
        if (form.registeredDeviceId.trim()) portalAction.registeredDeviceId = form.registeredDeviceId.trim();
      }
      actions.push(portalAction);
    }
    if (form.notifyCaregiver) {
      actions.push({
        type: "caregiver_notification",
        order: 40,
        condition: "min_severity",
        minSeverity: form.minSeverity,
        severity: form.severity,
        message: form.notifyMessage.trim(),
      });
    }
    return actions;
  }

  async function save() {
    const keywords = parseKeywords(form.phrases);
    const triggerName = form.name.trim() || form.description.trim() || keywords[0] || "";
    let parsed: Record<string, unknown> = {};
    if (!careLibrary) {
      if (form.showAdvanced) {
        try {
          parsed = JSON.parse(form.arguments || "{}");
        } catch {
          setError("Arguments must be valid JSON.");
          return;
        }
        if (MESSAGE_COMMANDS.has(form.commandName)) parsed = { ...parsed, v: parsed.v ?? 1, text: form.messageText };
        if (MEDIA_COMMANDS.has(form.commandName)) parsed = { ...parsed, v: parsed.v ?? 1, mediaId: form.mediaId };
      } else {
        parsed = { v: 1, zone: form.zoneName.trim() };
      }
    }
    const body = careLibrary
      ? {
          name: triggerName,
          description: form.description || null,
          phrases: keywords,
          matchingMethod: form.matchingMethod,
          spokenResponse: form.spokenResponse || null,
          priority: Number(form.priority) || 0,
          cooldownSeconds: Number(form.cooldownSeconds) || 0,
          enabled: form.enabled,
          actions: careActions(),
        }
      : {
          name: triggerName,
          description: form.description || null,
          phrases: keywords,
          matchingMethod: form.matchingMethod || "keyword",
          integration: "revel",
          zoneName: form.showAdvanced ? undefined : form.zoneName.trim(),
          commandName: form.showAdvanced ? form.commandName : "nexus_show_zone",
          arguments: parsed,
          messageText: form.messageText,
          mediaId: form.mediaId,
          spokenResponse: form.spokenResponse || null,
          priority: Number(form.priority) || 0,
          cooldownSeconds: Number(form.cooldownSeconds) || 0,
          enabled: form.enabled,
        };
    try {
      if (editing) await apiPut(`/trigger-libraries/${id}/triggers/${editing.id}`, body);
      else await apiPost(`/trigger-libraries/${id}/triggers`, body);
      setEditorOpen(false);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save trigger.");
    }
  }

  return (
    <>
      <PageHeader
        kicker="Library"
        title={library?.name || "Trigger library"}
        subtitle={careLibrary
          ? "Care & Wellness triggers use phrases and structured actions. Bind or copy does not grant extra portal access."
          : "Master triggers stay in this library. Assign keeps a live association. Copy makes independent agent-owned triggers."}
        actions={<Link href="/triggers" className="btn-ghost text-[12px]">← Triggers</Link>}
      />
      <section className="px-8 md:px-12 py-8 space-y-6">
        {error && <div className="card p-6 border-risk-urgent/30 bg-risk-urgent/5 text-risk-urgent text-[14px]">{error}</div>}
        {!library && !error && (
          <div className="card p-8 text-[13px] text-slate-muted">Loading library…</div>
        )}
        {library && (
          <>
            <div className="card p-5">
              <div className="text-[12px] uppercase tracking-[0.12em] text-slate-muted">Assigned agents</div>
              <p className="mt-2 text-[13px] text-slate-muted">
                {library.libraryType === "care_wellness" ? "Care & Wellness" : "Device Interaction"}
              </p>
              {library.assignedAgents.length === 0 ? (
                <p className="mt-2 text-[13px] text-slate-muted">No agents use this library yet. Assign it from the agent Triggers section.</p>
              ) : (
                <ul className="mt-2 space-y-1 text-[13px]">
                  {library.assignedAgents.map((agent) => (
                    <li key={agent.agentId}>
                      {agent.agentName} {agent.pendingReview ? "· review required" : ""}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="flex justify-between items-center">
              <div className="kicker">Triggers</div>
              <button type="button" className="btn-primary" onClick={openCreate}><Plus size={16} /> Add trigger</button>
            </div>
            <div className="card overflow-hidden">
              {library.triggers.length === 0 ? (
                <div className="px-5 py-4 text-[13px] text-slate-muted">No triggers in this library.</div>
              ) : (
                <ul className="divide-y divide-slate-line/50">
                  {library.triggers.map((item) => (
                    <li key={item.id} className="px-5 py-3 flex items-center justify-between gap-3">
                      <button type="button" className="text-left" onClick={() => openEdit(item)}>
                        <div className="text-slate-deep">{item.name}</div>
                        <div className="text-[12px] text-slate-muted">{item.phrases.join(" · ")} · {careLibrary ? "Care & Wellness" : (item.zoneName || item.commandName)} · {item.enabled ? "Enabled" : "Disabled"}</div>
                      </button>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          className="btn-ghost text-[12px]"
                          onClick={() => void apiPut(`/trigger-libraries/${id}/triggers/${item.id}`, { enabled: !item.enabled }).then(reload)}
                        >
                          {item.enabled ? "Disable" : "Enable"}
                        </button>
                        <button type="button" className="btn-ghost" onClick={() => void apiDelete(`/trigger-libraries/${id}/triggers/${item.id}`).then(reload)} aria-label={`Delete ${item.name}`}>
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        )}
      </section>

      <Modal open={editorOpen} title={editing ? "Edit trigger" : "New trigger"} onClose={() => setEditorOpen(false)}>
        <div className="space-y-3">
          <input className="input" placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <textarea className="input min-h-24" placeholder={careLibrary ? "One phrase per line" : "Keywords, one per line"} value={form.phrases} onChange={(e) => setForm({ ...form, phrases: e.target.value })} aria-label={careLibrary ? "Phrases" : "Keywords"} />
          {!careLibrary && (
            <input className="input" placeholder="Description" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} aria-label="Description" />
          )}
          {careLibrary && (
            <select className="input" value={form.matchingMethod} onChange={(e) => setForm({ ...form, matchingMethod: e.target.value })}>
              {(meta?.matchingMethods || ["exact", "keyword", "ai_intent"]).map((item) => <option key={item} value={item}>{item}</option>)}
            </select>
          )}
          {careLibrary ? (
            <>
              <label className="flex items-center gap-2 text-[13px]">
                <input type="checkbox" checked={form.runAssessment} onChange={(e) => setForm({ ...form, runAssessment: e.target.checked })} />
                Run Care & Wellness assessment
              </label>
              <label className="flex items-center gap-2 text-[13px]">
                <input type="checkbox" checked={form.portalLookup} onChange={(e) => setForm({ ...form, portalLookup: e.target.checked })} />
                Look up portal information
              </label>
              {form.portalLookup && (
                <>
                  <input className="input" placeholder="Knowledge base ids already assigned to the client" value={form.knowledgeBaseIds} onChange={(e) => setForm({ ...form, knowledgeBaseIds: e.target.value })} aria-label="Knowledge base ids" />
                  <input className="input" placeholder="Optional retrieval question" value={form.portalQuestion} onChange={(e) => setForm({ ...form, portalQuestion: e.target.value })} />
                </>
              )}
              <label className="flex items-center gap-2 text-[13px]">
                <input type="checkbox" checked={form.portalRequest} onChange={(e) => setForm({ ...form, portalRequest: e.target.checked, runAssessment: e.target.checked ? form.runAssessment : form.runAssessment })} />
                Request Portal information
              </label>
              {form.portalRequest && (
                <>
                  <select className="input" value={form.requestMode} onChange={(e) => setForm({ ...form, requestMode: e.target.value })} aria-label="Portal request mode">
                    <option value="structured">Structured</option>
                    <option value="conversational">Conversational</option>
                  </select>
                  <select className="input" value={form.informationType} onChange={(e) => setForm({ ...form, informationType: e.target.value })} aria-label="Portal information type">
                    <option value="latest_sensor_measurement">Latest recorded sensor measurement</option>
                    <option value="caregiver_assignment">Caregiver assignment</option>
                  </select>
                  {form.informationType === "latest_sensor_measurement" && (
                    <>
                      <select className="input" value={form.sensorType} onChange={(e) => {
                        const sensorType = e.target.value;
                        const metrics = metricsForSensor(meta, sensorType);
                        setForm({ ...form, sensorType, metric: sensorType ? (metrics[0] || "") : "" });
                      }} aria-label="Portal sensor type">
                        <option value="">Not configured</option>
                        {(meta?.portalSensorTypes || Object.keys(SENSOR_LABELS)).map((sensorType) => (
                          <option key={sensorType} value={sensorType}>{meta?.portalSensorTypeLabels?.[sensorType] || SENSOR_LABELS[sensorType] || sensorType}</option>
                        ))}
                      </select>
                      <select className="input" value={form.metric} onChange={(e) => setForm({ ...form, metric: e.target.value })} aria-label="Portal metric">
                        <option value="">Not configured</option>
                        {(form.sensorType ? metricsForSensor(meta, form.sensorType) : []).map((metric) => (
                          <option key={metric} value={metric}>{METRIC_LABELS[metric] || metric}</option>
                        ))}
                      </select>
                      <input className="input" placeholder="Optional authorized registered device id" value={form.registeredDeviceId} onChange={(e) => setForm({ ...form, registeredDeviceId: e.target.value })} aria-label="Authorized registered device id" />
                    </>
                  )}
                  <p className="text-[12px] text-slate-muted">Appointments, daily schedules, and reminders stay on Google Calendar and Calendar Display. Sensor type and metric values are the BridgingCare contract names. Structured mode keeps the existing latest-measurement and caregiver request. Conversational mode sends the current recognized question. Existing triggers stay Structured unless this field is changed. Do not store another resident&apos;s device id in a reusable master library. This is a request and response, not an escalation or caregiver notification.</p>
                </>
              )}
              <label className="flex items-center gap-2 text-[13px]">
                <input type="checkbox" checked={form.notifyCaregiver} onChange={(e) => setForm({ ...form, notifyCaregiver: e.target.checked })} />
                Configure caregiver notification
              </label>
              {form.notifyCaregiver && (
                <>
                  <input className="input" placeholder="Notification message" value={form.notifyMessage} onChange={(e) => setForm({ ...form, notifyMessage: e.target.value })} aria-label="Notification message" />
                  <select className="input" value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })} aria-label="Notification severity">
                    {["low", "moderate", "elevated", "urgent"].map((item) => <option key={item} value={item}>{item}</option>)}
                  </select>
                  <select className="input" value={form.minSeverity} onChange={(e) => setForm({ ...form, minSeverity: e.target.value })} aria-label="Minimum severity to notify">
                    {["low", "moderate", "elevated", "urgent"].map((item) => <option key={item} value={item}>{item}</option>)}
                  </select>
                  <p className="text-[12px] text-slate-muted">Notification waits until the assessment finishes. Delivery stays simulated.</p>
                </>
              )}
            </>
          ) : (
            <>
              <label className="block text-[12px] text-slate-muted" htmlFor="zone-name">Zone name</label>
              <input id="zone-name" className="input" placeholder="Zone name" value={form.zoneName} onChange={(e) => setForm({ ...form, zoneName: e.target.value })} aria-label="Zone name" />
              <button type="button" className="btn-ghost text-[12px]" onClick={() => setForm({ ...form, showAdvanced: !form.showAdvanced })}>
                {form.showAdvanced ? "Hide advanced JSON" : "Advanced JSON"}
              </button>
              {form.showAdvanced && (
                <>
                  <select className="input" value={form.commandName} onChange={(e) => changeCommand(e.target.value)} aria-label="Command">
                    {(meta?.commands || []).map((item) => <option key={item} value={item}>{item}</option>)}
                  </select>
                  {MESSAGE_COMMANDS.has(form.commandName) && (
                    <input className="input" placeholder="Message text" value={form.messageText} onChange={(e) => setForm({ ...form, messageText: e.target.value })} aria-label="Message text" />
                  )}
                  {MEDIA_COMMANDS.has(form.commandName) && (
                    <input className="input" placeholder="Media id" value={form.mediaId} onChange={(e) => setForm({ ...form, mediaId: e.target.value })} aria-label="Media id" />
                  )}
                  <textarea className="input min-h-20 font-mono text-[12px]" value={form.arguments} onChange={(e) => setForm({ ...form, arguments: e.target.value })} aria-label="Arguments JSON" />
                </>
              )}
            </>
          )}
          <input className="input" placeholder={careLibrary ? "Optional spoken response" : "Optional spoken response. Leave blank for a friendly display reply. {content} {zone} {trigger} {question}"} value={form.spokenResponse} onChange={(e) => setForm({ ...form, spokenResponse: e.target.value })} aria-label="Spoken response" />
          {!careLibrary && (
            <p className="text-[12px] text-slate-muted">If this is blank, Nexus speaks a friendly reply from the matched trigger, intended display content, and command result. Command acceptance is not treated as confirmed display execution.</p>
          )}
          <label className="flex items-center gap-2 text-[13px]">
            <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
            Enabled
          </label>
          <div className="flex justify-end gap-2">
            <button type="button" className="btn-secondary" onClick={() => setEditorOpen(false)}>Cancel</button>
            <button type="button" className="btn-primary" onClick={() => void save()}>Save</button>
          </div>
        </div>
      </Modal>
    </>
  );
}
