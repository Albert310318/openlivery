"use client";

import { ChangeEvent, useCallback, useEffect, useState } from "react";
import { ArchiveRestore, CheckCircle2, Copy, FileSpreadsheet, Pencil, Search, Upload } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { assignedStationeryClients } from "@/lib/stationery";
import type { StationeryAssignedClient, StationeryCatalogItem, StationeryCatalogPage, StationeryCatalogVersion, StationeryImportPreview } from "@/types";
import styles from "./catalog.module.css";

type DraftPresentation = { label: string; quantity: number; price: string };
const stationeryName = (name: string) => name === "Papeleria Viteri" ? "Papeleria MV" : name;

export default function StationeryCatalogAdminPage() {
  const [clients, setClients] = useState<StationeryAssignedClient[]>([]);
  const [clientId, setClientId] = useState("");
  const [versions, setVersions] = useState<StationeryCatalogVersion[]>([]);
  const [selectedVersion, setSelectedVersion] = useState("");
  const [catalog, setCatalog] = useState<StationeryCatalogPage | null>(null);
  const [query, setQuery] = useState("");
  const [preview, setPreview] = useState<StationeryImportPreview | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [editing, setEditing] = useState<StationeryCatalogItem | null>(null);
  const [draft, setDraft] = useState({ code: "", description: "", brand: "", is_available: true, presentations: [] as DraftPresentation[] });
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    assignedStationeryClients().then((rows) => { setClients(rows); setClientId(rows[0]?.id || ""); }).catch((error) => setMessage(messageFrom(error)));
  }, []);

  const reloadVersions = useCallback(async (id: string) => {
    const rows = await api<StationeryCatalogVersion[]>(`/stationery/catalog/versions?client_id=${encodeURIComponent(id)}`);
    setVersions(rows);
    setSelectedVersion((current) => current && rows.some((row) => row.id === current) ? current : rows.find((row) => row.status === "active")?.id || rows[0]?.id || "");
  }, []);

  useEffect(() => { if (clientId) reloadVersions(clientId).catch((error) => setMessage(messageFrom(error))); }, [clientId, reloadVersions]);

  const reloadCatalog = useCallback(async () => {
    if (!clientId) return;
    const version = selectedVersion ? `&version_id=${encodeURIComponent(selectedVersion)}` : "";
    setCatalog(await api<StationeryCatalogPage>(`/stationery/catalog?client_id=${encodeURIComponent(clientId)}${version}&q=${encodeURIComponent(query)}&limit=100`));
  }, [clientId, selectedVersion, query]);

  useEffect(() => { reloadCatalog().catch((error) => setMessage(messageFrom(error))); }, [reloadCatalog]);

  async function previewFile(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0] || null;
    setFile(selected); setPreview(null); setMessage("");
    if (!selected || !clientId) return;
    const body = new FormData(); body.append("file", selected);
    setBusy(true);
    try { setPreview(await api<StationeryImportPreview>(`/stationery/catalog/preview?client_id=${encodeURIComponent(clientId)}`, { method: "POST", body })); }
    catch (error) { setMessage(messageFrom(error)); }
    finally { setBusy(false); }
  }

  async function persistImport() {
    if (!file || !clientId || !preview?.valid) return;
    const body = new FormData(); body.append("file", file);
    setBusy(true); setMessage("");
    try {
      const imported = await api<StationeryImportPreview>(`/stationery/catalog/import?client_id=${encodeURIComponent(clientId)}`, { method: "POST", body });
      setMessage(`Versión ${imported.version?.version_number} validada y guardada. Aún no está activa.`);
      setPreview(null); setFile(null); await reloadVersions(clientId);
    } catch (error) { setMessage(messageFrom(error)); }
    finally { setBusy(false); }
  }

  async function activate(version: StationeryCatalogVersion) {
    if (!confirm(`¿Activar la versión ${version.version_number}? La versión activa actual quedará archivada.`)) return;
    setBusy(true);
    try { await api(`/stationery/catalog/versions/${version.id}/activate?client_id=${clientId}`, { method: "POST" }); await reloadVersions(clientId); setMessage(`Versión ${version.version_number} activada.`); }
    catch (error) { setMessage(messageFrom(error)); }
    finally { setBusy(false); }
  }

  async function copyVersion(version: StationeryCatalogVersion) {
    setBusy(true);
    try { const copy = await api<StationeryCatalogVersion>(`/stationery/catalog/versions/${version.id}/copy?client_id=${clientId}`, { method: "POST" }); await reloadVersions(clientId); setSelectedVersion(copy.id); setMessage(`Copia editable creada como versión ${copy.version_number}.`); }
    catch (error) { setMessage(messageFrom(error)); }
    finally { setBusy(false); }
  }

  function beginEdit(item: StationeryCatalogItem) {
    setEditing(item);
    setDraft({ code: item.code, description: item.description, brand: item.brand, is_available: item.is_available, presentations: item.presentations.map((p) => ({ label: p.label, quantity: p.quantity, price: p.price })) });
  }

  async function saveItem() {
    if (!editing) return;
    setBusy(true);
    try { await api(`/stationery/catalog/items/${editing.id}?client_id=${clientId}`, { method: "PATCH", body: JSON.stringify(draft) }); setEditing(null); await reloadCatalog(); setMessage("Producto actualizado y registrado en auditoría."); }
    catch (error) { setMessage(messageFrom(error)); }
    finally { setBusy(false); }
  }

  const currentVersion = versions.find((row) => row.id === selectedVersion);
  return <div className="page">
    <div className="page-head"><div><span className="eyebrow">Papelería</span><h1>Catálogo</h1><p>Importa, valida y administra precios por presentación sin afectar cotizaciones anteriores.</p></div></div>
    {message && <div className="alert alert-info">{message}</div>}
    <section className={`panel ${styles.toolbar}`}><label>Empresa<select value={clientId} onChange={(e) => { setClientId(e.target.value); setPreview(null); }}>{clients.map((client) => <option value={client.id} key={client.id}>{stationeryName(client.name)}</option>)}</select></label><label>Versión<select value={selectedVersion} onChange={(e) => setSelectedVersion(e.target.value)}><option value="">Catálogo activo</option>{versions.map((version) => <option value={version.id} key={version.id}>v{version.version_number} · {version.status}</option>)}</select></label></section>

    <section className="panel"><div className="panel-head"><div><h3><FileSpreadsheet size={18} /> Importar Excel</h3><p>Primero se genera una vista previa. Guardar una versión no la activa.</p></div></div><div className={styles.importRow}><label className={styles.file}><Upload size={18} /><span>{file?.name || "Seleccionar archivo .xlsx"}</span><input type="file" accept=".xlsx" onChange={previewFile} /></label>{busy && <span>Validando…</span>}</div>
      {preview && <div className={styles.preview}><strong className={preview.valid ? styles.ok : styles.error}>{preview.valid ? "Archivo válido" : "Se encontraron errores"}</strong>{preview.valid ? <><div className={styles.stats}><span>{preview.total_products} productos</span><span>{preview.available_products} disponibles</span><span>{preview.unavailable_products} no disponibles</span><span>{preview.total_presentations} precios/presentaciones</span></div><div className={styles.actions}><button className="button primary" disabled={busy} onClick={persistImport}><CheckCircle2 size={16} /> Guardar versión validada</button></div></> : <ul>{preview.errors.map((error) => <li key={error}>{error}</li>)}</ul>}</div>}
    </section>

    <section className="panel"><div className="panel-head"><div><h3>Historial de versiones</h3><p>Las versiones activas son inmutables; crea una copia antes de editar.</p></div></div><div className={styles.versions}>{versions.map((version) => <article key={version.id} className={version.id === selectedVersion ? styles.selected : ""}><div><strong>v{version.version_number}</strong><span className={styles[version.status]}>{version.status}</span><small>{version.row_count} productos · {new Date(version.created_at).toLocaleString("es-PE")}</small></div><div>{version.status !== "active" && <button className="button small" disabled={busy} onClick={() => activate(version)}><ArchiveRestore size={15} /> Activar</button>}<button className="button small ghost" disabled={busy} onClick={() => copyVersion(version)}><Copy size={15} /> Copiar</button></div></article>)}</div></section>

    <section className="panel"><div className="panel-head"><div><h3>Productos {currentVersion ? `· v${currentVersion.version_number}` : ""}</h3><p>{catalog?.total ?? 0} coincidencias. Los códigos y presentaciones se conservan literalmente.</p></div><div className={styles.search}><Search size={16} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Código o descripción" /></div></div><div className={styles.tableWrap}><table><thead><tr><th>Código</th><th>Descripción</th><th>Marca</th><th>Disponibilidad</th><th>Presentaciones y precios</th><th /></tr></thead><tbody>{catalog?.items.map((item) => <tr key={item.id}><td><code>{item.code}</code></td><td>{item.description}</td><td>{item.brand || "—"}</td><td>{item.is_available ? "S · Disponible" : "N · No disponible"}</td><td>{item.presentations.map((p) => <span className={styles.price} key={p.id}>{p.label} {p.quantity} = {p.price}</span>)}</td><td><button className="icon-button" disabled={currentVersion?.status === "active"} title={currentVersion?.status === "active" ? "Copia esta versión para editar" : "Editar"} onClick={() => beginEdit(item)}><Pencil size={16} /></button></td></tr>)}</tbody></table></div></section>

    {editing && <div className={styles.modalBackdrop}><section className={styles.modal}><h2>Editar producto</h2><label>Código<input value={draft.code} onChange={(e) => setDraft({ ...draft, code: e.target.value })} /></label><label>Descripción<input value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} /></label><label>Marca<input value={draft.brand} onChange={(e) => setDraft({ ...draft, brand: e.target.value })} /></label><label className={styles.check}><input type="checkbox" checked={draft.is_available} onChange={(e) => setDraft({ ...draft, is_available: e.target.checked })} /> Disponible (Hay S)</label><h3>Presentaciones</h3>{draft.presentations.map((p, index) => <div className={styles.presentationEdit} key={index}><input aria-label="Presentación" value={p.label} onChange={(e) => setDraft({ ...draft, presentations: draft.presentations.map((row, i) => i === index ? { ...row, label: e.target.value } : row) })} /><input aria-label="Cantidad" type="number" min="1" value={p.quantity} onChange={(e) => setDraft({ ...draft, presentations: draft.presentations.map((row, i) => i === index ? { ...row, quantity: Number(e.target.value) } : row) })} /><input aria-label="Precio" inputMode="decimal" value={p.price} onChange={(e) => setDraft({ ...draft, presentations: draft.presentations.map((row, i) => i === index ? { ...row, price: e.target.value } : row) })} /></div>)}<div className={styles.actions}><button className="button ghost" onClick={() => setEditing(null)}>Cancelar</button><button className="button primary" disabled={busy} onClick={saveItem}>Guardar cambios</button></div></section></div>}
  </div>;
}
