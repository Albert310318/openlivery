"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { CalendarClock, ExternalLink, RefreshCw, RotateCcw, XCircle } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { MarketingFrame, marketingHref, statusLabels, useMarketingClient } from "@/components/marketing-context";
import type { MarketingPost } from "@/types";

const filters = [
  ["all", "Todas"], ["draft", "Borradores"], ["scheduled", "Programadas"],
  ["published", "Publicadas"], ["failed", "Fallidas"],
] as const;

function effectiveStatus(post: MarketingPost) {
  if (post.destinations.some((item) => item.status === "publishing")) return "publishing";
  if (post.destinations.some((item) => ["failed", "requires_reconnect", "needs_user_action"].includes(item.status))) return "failed";
  return post.status;
}

function scheduleInput(value: string, timeZone: string) {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date(value));
  const fields = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${fields.year}-${fields.month}-${fields.day}T${fields.hour}:${fields.minute}`;
}

export default function PublicationsPage() {
  const { client, loading, error } = useMarketingClient();
  const [posts, setPosts] = useState<MarketingPost[]>([]);
  const [filter, setFilter] = useState<(typeof filters)[number][0]>("all");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");
  const [scheduleFor, setScheduleFor] = useState("");
  const [scheduleAt, setScheduleAt] = useState("");
  const [timezone, setTimezone] = useState("America/Lima");
  const [minimumSchedule] = useState(() => new Date(Date.now() + 60000).toISOString().slice(0, 16));
  const load = useCallback(() => client ? Promise.all([
    api<MarketingPost[]>(`/marketing/posts?client_id=${client.id}`),
    api<{ timezone: string }>(`/marketing/calendar?client_id=${client.id}`),
  ]).then(([loadedPosts, calendar]) => { setPosts(loadedPosts); setTimezone(calendar.timezone || "America/Lima"); }).catch((reason) => setMessage(messageFrom(reason))) : Promise.resolve(), [client]);
  useEffect(() => { void load(); }, [load]);
  const visible = useMemo(() => posts.filter((post) => filter === "all" || (filter === "draft" ? ["draft", "pending_approval", "approved"].includes(effectiveStatus(post)) : effectiveStatus(post) === filter)), [posts, filter]);

  async function schedule(post: MarketingPost) {
    if (!client || !scheduleAt) return;
    const [localDate, localTime] = scheduleAt.split("T");
    if (!window.confirm(`¿Programar para ${localDate} a las ${localTime} (${timezone})?`)) return;
    setBusy(post.id);
    try {
      await api(`/marketing/posts/${post.id}/schedule?client_id=${client.id}`, { method: "POST", body: JSON.stringify({ local_date: localDate, local_time: localTime, timezone }) });
      setScheduleFor(""); setScheduleAt(""); setMessage("Publicación programada correctamente."); await load();
    } catch (reason) { setMessage(messageFrom(reason)); } finally { setBusy(""); }
  }
  async function cancel(post: MarketingPost) {
    if (!client) return;
    setBusy(post.id);
    try { await api(`/marketing/posts/${post.id}/cancel-schedule?client_id=${client.id}`, { method: "POST" }); setMessage("Programación cancelada; la publicación continúa aprobada."); await load(); }
    catch (reason) { setMessage(messageFrom(reason)); } finally { setBusy(""); }
  }
  async function retry(post: MarketingPost) {
    if (!client || !window.confirm("¿Reintentar únicamente los destinos fallidos seguros?")) return;
    setBusy(post.id);
    try { await api(`/marketing/posts/${post.id}/retry?client_id=${client.id}`, { method: "POST" }); setMessage("Reintento encolado sin duplicar los destinos ya publicados."); await load(); }
    catch (reason) { setMessage(messageFrom(reason)); } finally { setBusy(""); }
  }

  if (loading) return <div className="page"><p>Cargando publicaciones…</p></div>;
  if (error || !client) return <div className="page"><div className="alert">{error || "Empresa no disponible."}</div></div>;
  return <MarketingFrame clientId={client.id} title="Centro de publicaciones" description="Controla borradores, aprobaciones, programación y resultados independientes por red.">
    {message && <div className="alert alert-info">{message}</div>}
    <div className="publication-filter" role="tablist">{filters.map(([value, label]) => <button key={value} className={filter === value ? "active" : ""} onClick={() => setFilter(value)}>{label}<span>{posts.filter((post) => value === "all" || (value === "draft" ? ["draft", "pending_approval", "approved"].includes(effectiveStatus(post)) : effectiveStatus(post) === value)).length}</span></button>)}</div>
    <div className="publication-center-list">{visible.map((post) => {
      const status = effectiveStatus(post);
      const failed = post.destinations.some((item) => item.status === "failed");
      return <article className="publication-center-card" key={post.id}>
        <span className="publication-center-thumb">{post.image_url ? <img src={post.image_url} alt="" /> : <CalendarClock size={20} />}</span>
        <div className="publication-center-main"><div><strong>{post.internal_title || "Publicación sin título"}</strong><em className={`marketing-status ${status}`}>{status === "publishing" ? "Publicando" : statusLabels[status] || "Fallida"}</em></div><p>{post.copy || "Sin descripción"}</p><small>{post.scheduled_at ? new Date(post.scheduled_at).toLocaleString("es-PE", { dateStyle: "medium", timeStyle: "short", timeZone: timezone }) : "Sin programación"} · {post.destinations.length} destino(s)</small>
          {post.destinations.length > 0 && <div className="publication-destinations">{post.destinations.map((item) => <span key={item.id}><b>{item.network}</b> {item.display_name} · {item.status}{item.permalink && <a href={item.permalink} target="_blank" rel="noreferrer" aria-label="Abrir publicación"><ExternalLink size={12} /></a>}</span>)}</div>}
          {scheduleFor === post.id && <div className="publication-scheduler"><input type="datetime-local" value={scheduleAt} min={minimumSchedule} onChange={(event) => setScheduleAt(event.target.value)} /><span className="field-help">Zona horaria: {timezone}</span><button className="button primary small" disabled={!scheduleAt || busy === post.id} onClick={() => schedule(post)}>Confirmar hora</button><button className="button ghost small" onClick={() => setScheduleFor("")}>Cerrar</button></div>}
        </div>
        <div className="publication-center-actions"><Link className="button ghost small" href={marketingHref(`/marketing/create/${post.id}`, client.id)}>Editar / revisar</Link>{["approved", "scheduled"].includes(post.status) && <button className="button ghost small" onClick={() => { setScheduleFor(post.id); setScheduleAt(post.scheduled_at ? scheduleInput(post.scheduled_at, timezone) : ""); }}><CalendarClock size={14} /> {post.status === "scheduled" ? "Reprogramar" : "Programar"}</button>}{post.status === "scheduled" && <button className="button ghost small" disabled={busy === post.id} onClick={() => cancel(post)}><XCircle size={14} /> Cancelar</button>}{failed && <button className="button ghost small" disabled={busy === post.id} onClick={() => retry(post)}><RotateCcw size={14} /> Reintentar fallidos</button>}</div>
      </article>;
    })}{!visible.length && <div className="marketing-empty"><RefreshCw size={20} /><span>No hay publicaciones en esta categoría.</span></div>}</div>
  </MarketingFrame>;
}
