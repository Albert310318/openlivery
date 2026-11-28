"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { CheckCircle2, ExternalLink, Link2, Pencil, Plus, ShieldCheck, ShieldOff, UsersRound, X } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { assignedStationeryClients } from "@/lib/stationery";
import type { StationeryAssignedClient, StationeryAuthorizedSeller } from "@/types";
import styles from "./sellers.module.css";

type SellerDraft = { name: string; whatsapp_number: string };
type Seller = StationeryAuthorizedSeller & { quote_path: string };
const EMPTY_DRAFT: SellerDraft = { name: "", whatsapp_number: "" };
const stationeryName = (name: string) => name === "Papeleria Viteri" ? "Papeleria MV" : name;

export default function StationerySellersPage() {
  const [clients, setClients] = useState<StationeryAssignedClient[]>([]);
  const [clientId, setClientId] = useState("");
  const [sellers, setSellers] = useState<Seller[]>([]);
  const [editing, setEditing] = useState<StationeryAuthorizedSeller | null>(null);
  const [draft, setDraft] = useState<SellerDraft>(EMPTY_DRAFT);
  const [modalOpen, setModalOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    assignedStationeryClients()
      .then((rows) => { setClients(rows); setClientId(rows[0]?.id || ""); })
      .catch((reason) => setError(messageFrom(reason)));
  }, []);

  const reload = useCallback(async (id: string) => {
    if (!id) { setSellers([]); return; }
    setSellers(await api<Seller[]>(`/stationery/sellers?client_id=${encodeURIComponent(id)}`));
  }, []);

  useEffect(() => {
    setMessage(""); setError("");
    reload(clientId).catch((reason) => setError(messageFrom(reason)));
  }, [clientId, reload]);

  const activeCount = useMemo(() => sellers.filter((seller) => seller.is_active).length, [sellers]);

  function openCreate() {
    setEditing(null); setDraft(EMPTY_DRAFT); setError(""); setModalOpen(true);
  }

  function openEdit(seller: StationeryAuthorizedSeller) {
    setEditing(seller);
    setDraft({ name: seller.name, whatsapp_number: seller.whatsapp_number_normalized });
    setError(""); setModalOpen(true);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!clientId || busy) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const path = editing
        ? `/stationery/sellers/${editing.id}?client_id=${encodeURIComponent(clientId)}`
        : `/stationery/sellers?client_id=${encodeURIComponent(clientId)}`;
      await api(path, {
        method: editing ? "PUT" : "POST",
        body: JSON.stringify({ ...draft, ...(!editing ? { is_active: true } : {}) }),
      });
      setModalOpen(false);
      await reload(clientId);
      setMessage(editing ? "Datos de la vendedora actualizados." : "Vendedora autorizada correctamente.");
    } catch (reason) {
      setError(messageFrom(reason));
    } finally {
      setBusy(false);
    }
  }

  async function changeStatus(seller: StationeryAuthorizedSeller) {
    const next = !seller.is_active;
    if (!next && !confirm(`¿Desactivar el acceso de ${seller.name}? Su historial se conservará.`)) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await api(`/stationery/sellers/${seller.id}/status?client_id=${encodeURIComponent(clientId)}`, {
        method: "PATCH", body: JSON.stringify({ is_active: next }),
      });
      await reload(clientId);
      setMessage(next ? "Acceso de WhatsApp activado." : "Acceso desactivado. El registro y su historial se conservan.");
    } catch (reason) {
      setError(messageFrom(reason));
    } finally {
      setBusy(false);
    }
  }

  async function copyQuoteLink(seller: Seller) {
    if (!clientId || !seller.is_active) return;
    setBusy(true); setMessage("");
    try {
      await navigator.clipboard.writeText(`${window.location.origin}${seller.quote_path}`);
      setMessage(`Enlace de cotización de ${seller.name} copiado.`);
    } catch (reason) { setMessage(messageFrom(reason)); }
    finally { setBusy(false); }
  }

  return <div className="page">
    <div className="page-head"><div><span className="eyebrow">Papelería</span><h1>Vendedoras autorizadas</h1><p>Controla qué números pueden usar el agente interno por WhatsApp. Las vendedoras no tienen cuenta ni acceso al panel.</p></div></div>
    {message && <div className="alert alert-success">{message}</div>}
    {error && !modalOpen && <div className="alert">{error}</div>}
    <section className={`panel ${styles.toolbar}`}>
      <label>Empresa<select value={clientId} onChange={(event) => setClientId(event.target.value)}>{clients.map((client) => <option key={client.id} value={client.id}>{stationeryName(client.name)}</option>)}</select></label>
      <button className="button primary" onClick={openCreate} disabled={!clientId || busy}><Plus size={16} /> Agregar vendedora</button>
    </section>
    <section className="panel">
      <div className="panel-head"><div><h3><UsersRound size={18} /> Accesos de WhatsApp</h3><p>Solo los números activos de esta empresa serán autorizados.</p></div><div className={styles.summary}><span>{sellers.length} registradas</span><span>{activeCount} activas</span></div></div>
      <div className={styles.tableWrap}>{sellers.length ? <table><thead><tr><th>Vendedora</th><th>Enlace personal</th><th>Estado</th><th>Última modificación</th><th /></tr></thead><tbody>{sellers.map((seller) => <tr key={seller.id}><td><div className={styles.seller}><strong>{seller.name}</strong><small>{seller.whatsapp_number_normalized}</small></div></td><td><code>{seller.is_active ? `${typeof window === "undefined" ? "" : window.location.origin}${seller.quote_path}` : "Enlace deshabilitado"}</code></td><td><span className={`${styles.status} ${seller.is_active ? styles.active : styles.inactive}`}>{seller.is_active ? <ShieldCheck size={14} /> : <ShieldOff size={14} />}{seller.is_active ? "Activa" : "Inactiva"}</span></td><td className={styles.muted}>{new Date(seller.updated_at).toLocaleString("es-PE")}</td><td><div className={styles.actions}><button className="button small ghost" disabled={busy || !seller.is_active} onClick={() => copyQuoteLink(seller)}><Link2 size={14} /> Copiar enlace</button>{seller.is_active ? <a className="button small ghost" href={seller.quote_path} target="_blank" rel="noreferrer"><ExternalLink size={14} /> Abrir formulario</a> : <button className="button small ghost" disabled><ExternalLink size={14} /> Abrir formulario</button>}<button className="button small ghost" disabled={busy} onClick={() => openEdit(seller)}><Pencil size={14} /> Editar</button><button className={`button small ${seller.is_active ? "ghost" : "primary"}`} disabled={busy} onClick={() => changeStatus(seller)}>{seller.is_active ? <ShieldOff size={14} /> : <CheckCircle2 size={14} />}{seller.is_active ? "Desactivar" : "Activar"}</button></div></td></tr>)}</tbody></table> : <div className={styles.empty}>Aún no hay vendedoras registradas para esta papelería.</div>}</div>
    </section>
    {modalOpen && <div className={styles.modalBackdrop}><section className={styles.modal} role="dialog" aria-modal="true" aria-labelledby="seller-title"><header><div><h2 id="seller-title">{editing ? "Editar vendedora" : "Agregar vendedora"}</h2><p className={styles.hint}>El número se guardará en formato internacional E.164.</p></div><button className="icon-button" onClick={() => setModalOpen(false)} aria-label="Cerrar"><X size={17} /></button></header><form onSubmit={save}><label>Nombre<input value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} maxLength={160} required autoFocus /></label><label>Número WhatsApp<input value={draft.whatsapp_number} onChange={(event) => setDraft({ ...draft, whatsapp_number: event.target.value })} placeholder="+51 987 654 321" inputMode="tel" minLength={8} maxLength={40} required /><span className={styles.hint}>Incluye código de país. Ejemplo Perú: +51 987 654 321.</span></label>{error && <div className={styles.error}>{error}</div>}<div className={styles.modalActions}><button type="button" className="button ghost" onClick={() => setModalOpen(false)}>Cancelar</button><button className="button primary" disabled={busy}>{busy ? "Guardando…" : editing ? "Guardar cambios" : "Autorizar vendedora"}</button></div></form></section></div>}
  </div>;
}
