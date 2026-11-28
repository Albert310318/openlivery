"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { CalendarDays, ChevronLeft, ChevronRight, Clock3, XCircle } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { MarketingFrame, marketingHref, statusLabels, useMarketingClient } from "@/components/marketing-context";
import type { MarketingPost } from "@/types";

type CalendarPayload = { posts: MarketingPost[]; timezone: string; worker_enabled: boolean };

function effectiveStatus(post: MarketingPost) {
  if (post.destinations.some((item) => item.status === "publishing")) return "publishing";
  if (post.destinations.some((item) => item.status === "requires_reconnect")) return "requires_reconnect";
  if (post.destinations.some((item) => ["failed", "needs_user_action"].includes(item.status))) return "failed";
  return post.status;
}

function dateKey(value: string, timeZone: string) {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(value));
  const fields = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${fields.year}-${fields.month}-${fields.day}`;
}

export default function MarketingCalendarPage() {
  const { client, loading, error } = useMarketingClient();
  const [posts, setPosts] = useState<MarketingPost[]>([]);
  const [timezone, setTimezone] = useState("America/Lima");
  const [workerEnabled, setWorkerEnabled] = useState(false);
  const [message, setMessage] = useState("");
  const [view, setView] = useState<"month" | "week">("month");
  const [anchor, setAnchor] = useState(() => new Date());

  const load = useCallback(() => {
    if (!client) return Promise.resolve();
    return api<CalendarPayload>(`/marketing/calendar?client_id=${client.id}`).then((data) => {
      setPosts(data.posts); setTimezone(data.timezone || "America/Lima"); setWorkerEnabled(data.worker_enabled);
    }).catch((reason) => setMessage(messageFrom(reason)));
  }, [client]);
  useEffect(() => { void load(); }, [load]);

  const scheduled = useMemo(() => posts.filter((post) => post.scheduled_at), [posts]);
  const backlog = useMemo(() => posts.filter((post) => !post.scheduled_at && !["published", "failed"].includes(post.status)), [posts]);
  const days = useMemo(() => {
    if (view === "week") {
      const start = new Date(anchor); start.setDate(start.getDate() - ((start.getDay() + 6) % 7));
      return Array.from({ length: 7 }, (_, index) => { const day = new Date(start); day.setDate(start.getDate() + index); return day; });
    }
    const first = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
    const gridStart = new Date(first); gridStart.setDate(1 - ((first.getDay() + 6) % 7));
    return Array.from({ length: 42 }, (_, index) => { const day = new Date(gridStart); day.setDate(gridStart.getDate() + index); return day; });
  }, [anchor, view]);

  async function cancel(post: MarketingPost) {
    if (!client || !window.confirm("¿Cancelar esta programación? La publicación conservará su aprobación.")) return;
    try { await api(`/marketing/posts/${post.id}/cancel-schedule?client_id=${client.id}`, { method: "POST" }); setMessage("Programación cancelada."); await load(); }
    catch (reason) { setMessage(messageFrom(reason)); }
  }
  function move(direction: number) {
    setAnchor((current) => { const next = new Date(current); if (view === "month") next.setMonth(next.getMonth() + direction); else next.setDate(next.getDate() + direction * 7); return next; });
  }

  if (loading) return <div className="page"><p>Cargando calendario…</p></div>;
  if (error || !client) return <div className="page"><div className="alert">{error || "Empresa no disponible."}</div></div>;
  return <MarketingFrame clientId={client.id} title="Calendario de Marketing" description={`Fechas mostradas en ${timezone}; AYV conserva la programación en UTC.`}>
    {!workerEnabled && <div className="alert alert-info">El worker automático está desactivado en este entorno. Las publicaciones quedarán en cola hasta que un operador lo habilite de forma controlada.</div>}
    {message && <div className="alert alert-info">{message}</div>}
    <section className="panel marketing-calendar-panel">
      <div className="calendar-toolbar"><div><button className="icon-button" onClick={() => move(-1)} aria-label="Periodo anterior"><ChevronLeft size={18} /></button><button className="button ghost small" onClick={() => setAnchor(new Date())}>Hoy</button><button className="icon-button" onClick={() => move(1)} aria-label="Periodo siguiente"><ChevronRight size={18} /></button></div><strong>{anchor.toLocaleDateString("es-PE", { month: "long", year: "numeric" })}</strong><div className="calendar-view-switch"><button className={view === "month" ? "active" : ""} onClick={() => setView("month")}>Mes</button><button className={view === "week" ? "active" : ""} onClick={() => setView("week")}>Semana</button></div></div>
      <div className={`marketing-calendar-grid ${view}`}>{days.map((day) => {
        const key = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
        const entries = scheduled.filter((post) => post.scheduled_at && dateKey(post.scheduled_at, timezone) === key);
        return <div className={`calendar-day ${view === "month" && day.getMonth() !== anchor.getMonth() ? "muted" : ""}`} key={key}><header><span>{day.toLocaleDateString("es-PE", { weekday: view === "week" ? "short" : undefined })}</span><b>{day.getDate()}</b></header>{entries.map((post) => { const status = effectiveStatus(post); return <article className="calendar-post" key={post.id}>{post.image_url ? <img src={post.image_url} alt="" /> : <CalendarDays size={15} />}<div><Link href={marketingHref(`/marketing/create/${post.id}`, client.id)}>{post.internal_title}</Link><small><Clock3 size={11} /> {new Date(post.scheduled_at!).toLocaleTimeString("es-PE", { timeZone: timezone, hour: "2-digit", minute: "2-digit" })}</small><em className={`marketing-status ${status}`}>{status === "requires_reconnect" ? "Requiere reconexión" : status === "publishing" ? "Publicando" : statusLabels[status] || "Fallida"}</em></div>{post.status === "scheduled" && <button className="icon-button" onClick={() => cancel(post)} aria-label="Cancelar programación"><XCircle size={14} /></button>}</article>; })}</div>;
      })}</div>
    </section>
    {backlog.length > 0 && <section className="panel"><div className="panel-head"><div><h3>Contenido sin fecha</h3><p>Borradores y publicaciones aprobadas pendientes de programación.</p></div></div><div className="marketing-card-list">{backlog.map((post) => <Link className="marketing-item-card" href={marketingHref(`/marketing/create/${post.id}`, client.id)} key={post.id}><span className="marketing-item-icon"><CalendarDays size={18} /></span><div><strong>{post.internal_title}</strong><small>{statusLabels[post.status]}</small></div></Link>)}</div></section>}
  </MarketingFrame>;
}
