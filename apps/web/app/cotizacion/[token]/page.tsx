"use client";

import { ChangeEvent, FormEvent, useEffect, useRef, useState } from "react";
import { Camera, CheckCircle2, LoaderCircle, Plus, Trash2 } from "lucide-react";
import styles from "./quote.module.css";

type Presentation = { id: string; label: string; physical_quantity?: number | null };
type Attribute = { key: string; label: string; options: string[] };
type Product = { id: string; product: string; brand: string; attributes: Attribute[]; presentations: Presentation[] };
type Extracted = { quantity: number | null; description: string | null; brand: string | null; presentation: string | null; original_text: string; needs_review: boolean; ambiguities: string[]; illegible_fragments: string[]; suggestions: Product[]; catalog_item: (Product & { presentation_id: string | null }) | null };
type Line = { id: number; quantity: string; product: string; selected?: Product; presentationId: string; attributes: Record<string, string>; preferenceNote: string; originalText?: string; extractedBrand?: string; extractedPresentation?: string; warning?: string; suggestions?: Product[] };
type Context = { business_name: string; seller_name: string; whatsapp: string };
const emptyLine = (): Line => ({ id: Date.now() + Math.random(), quantity: "1", product: "", presentationId: "", attributes: {}, preferenceNote: "" });

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api${url}`, options);
  if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(body.detail || "No se pudo completar la solicitud."); }
  return response.json();
}

export default function PublicQuotePage({ params }: { params: Promise<{ token: string }> }) {
  const [token, setToken] = useState(""); const [context, setContext] = useState<Context | null>(null);
  const [lines, setLines] = useState<Line[]>([emptyLine()]); const [choices, setChoices] = useState<Record<number, Product[]>>({});
  const [form, setForm] = useState({ document_type: "DNI", document_number: "", buyer_name: "", whatsapp_number: "" });
  const [loading, setLoading] = useState(true); const [sending, setSending] = useState(false); const [message, setMessage] = useState(""); const [code, setCode] = useState("");
  const imageInput = useRef<HTMLInputElement>(null);
  const searchVersion = useRef<Record<number, number>>({});
  useEffect(() => { params.then(({ token: value }) => { setToken(value); return request<Context>(`/stationery/public/links/${encodeURIComponent(value)}`); }).then(setContext).catch((error) => setMessage(error.message)).finally(() => setLoading(false)); }, [params]);
  function patchLine(id: number, patch: Partial<Line>) { setLines((current) => current.map((line) => line.id === id ? { ...line, ...patch } : line)); }
  async function search(line: Line, value: string) {
    patchLine(line.id, { product: value, selected: undefined, presentationId: "", attributes: {} });
    const version = (searchVersion.current[line.id] || 0) + 1; searchVersion.current[line.id] = version;
    setChoices((c) => ({ ...c, [line.id]: [] }));
    if (value.trim().length < 2 || !token) return;
    const query = new URLSearchParams({ q: value });
    if (line.extractedBrand) query.set("brand", line.extractedBrand);
    if (line.extractedPresentation) query.set("presentation", line.extractedPresentation);
    try { const matches = await request<Product[]>(`/stationery/public/links/${encodeURIComponent(token)}/catalog?${query}`); if (searchVersion.current[line.id] === version) setChoices((c) => ({ ...c, [line.id]: matches })); }
    catch { if (searchVersion.current[line.id] === version) setChoices((c) => ({ ...c, [line.id]: [] })); }
  }
  function pick(line: Line, product: Product) { patchLine(line.id, { product: product.product, selected: product, presentationId: product.presentations.length === 1 ? product.presentations[0].id : "", attributes: {} }); setChoices((c) => ({ ...c, [line.id]: [] })); }
  async function readImages(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files || []); if (!files.length || !token) return;
    setMessage("Leyendo la lista y verificando coincidencias en el catálogo activo…");
    try {
      const extracted = await Promise.all(files.map(async (file) => { const body = new FormData(); body.append("file", file); return request<{ lines: Extracted[] }>(`/stationery/public/links/${encodeURIComponent(token)}/extract`, { method: "POST", body }); }));
      const imported = extracted.flatMap((value) => value.lines.map((item) => {
        const warning = [...item.ambiguities, ...item.illegible_fragments].filter(Boolean).join(" "); const matched = item.catalog_item;
        return { ...emptyLine(), quantity: item.quantity === null ? "" : String(item.quantity), product: matched?.product || item.description || "", selected: matched || undefined, presentationId: matched?.presentation_id || "", originalText: item.original_text, extractedBrand: item.brand || "", extractedPresentation: item.presentation || "", warning: item.needs_review || !matched ? warning || "Revisa esta línea: quedará pendiente para la vendedora.": undefined, suggestions: item.suggestions };
      }));
      setLines((current) => [...current.filter((line) => line.product || line.selected || line.originalText), ...imported]);
      setChoices((current) => ({ ...current, ...Object.fromEntries(imported.filter((line) => line.suggestions?.length).map((line) => [line.id, line.suggestions])) }));
      setMessage("Lista transcrita. Las filas resaltadas requieren revisión; puedes enviarlas para confirmación de tu vendedora.");
    } catch (error) { setMessage(error instanceof Error ? error.message : "No se pudo leer la imagen. Tus datos y productos siguen en el formulario."); }
    finally { if (imageInput.current) imageInput.current.value = ""; }
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (lines.some((line) => !Number(line.quantity) || (!line.selected && !(line.product || line.originalText)))) { setMessage("Completa la cantidad y el producto de cada fila. Si no se identifica, conserva el texto original para revisión."); return; }
    setSending(true); setMessage("");
    try { const result = await request<{ request_code: string }>(`/stationery/public/links/${encodeURIComponent(token)}/requests`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...form, lines: lines.map((line) => ({ quantity: Number(line.quantity), catalog_item_id: line.selected?.id || null, presentation_id: line.presentationId || null, attributes: line.attributes, preference_note: line.preferenceNote || null, original_text: line.originalText || line.product, description: line.product || null, brand: line.selected?.brand || line.extractedBrand || null, presentation: line.extractedPresentation || null })) }) }); setCode(result.request_code); }
    catch (error) { setMessage(error instanceof Error ? error.message : "No se pudo enviar. Revisa los campos; no se ha borrado nada."); }
    finally { setSending(false); }
  }
  if (loading) return <main className={styles.loading}><LoaderCircle className={styles.spin} /> Cargando solicitud…</main>;
  if (!context) return <main className={styles.loading}>{message || "El enlace no está disponible."}</main>;
  if (code) return <main className={styles.success}><CheckCircle2 size={46} /><h1>¡Solicitud recibida!</h1><p>Tu código es <strong>{code}</strong>. {context.seller_name} revisará los productos antes de enviarte una cotización.</p><a href={`https://wa.me/${context.whatsapp.replace(/\D/g, "")}`} target="_blank" rel="noreferrer">Volver a WhatsApp de {context.seller_name}</a></main>;
  return <main className={styles.page}><header className={styles.header}><div className={styles.logo}>MV</div><div><strong>{context.business_name || "Papelería MV"}</strong><span>Atiende y Vende</span></div></header><section className={styles.hero}><p>Hola, te atiende <strong>{context.seller_name}</strong></p><h1>Solicita tu cotización</h1><p>Completa tu lista. No mostramos precios: tu vendedora validará la cotización antes de enviártela.</p></section><form onSubmit={submit} className={styles.form}><section><h2>1. Tus datos</h2><div className={styles.dataGrid}><label>Tipo de documento<select value={form.document_type} onChange={(e) => setForm({ ...form, document_type: e.target.value, document_number: "" })}><option>DNI</option><option>RUC</option></select></label><label>Número de documento<input required inputMode="numeric" maxLength={form.document_type === "DNI" ? 8 : 11} value={form.document_number} onChange={(e) => setForm({ ...form, document_number: e.target.value.replace(/\D/g, "") })} /></label><label className={styles.wide}>Nombre completo o razón social<input required value={form.buyer_name} onChange={(e) => setForm({ ...form, buyer_name: e.target.value })} /></label><label className={styles.wide}>WhatsApp<input required inputMode="tel" placeholder="+51 999 999 999" value={form.whatsapp_number} onChange={(e) => setForm({ ...form, whatsapp_number: e.target.value })} /></label></div></section><section><div className={styles.sectionHead}><div><h2>2. Tu lista</h2><p>Busca un producto o carga tu lista. Solo se eligen automáticamente coincidencias inequívocas del catálogo activo.</p></div><button type="button" className={styles.upload} onClick={() => imageInput.current?.click()}><Camera size={17} /> Cargar lista escolar</button><input ref={imageInput} className={styles.hidden} type="file" accept="image/jpeg,image/png,image/webp,image/gif" capture="environment" multiple onChange={readImages} /></div><div className={styles.lines}>{lines.map((line, index) => <article className={styles.line} key={line.id}><label>Cant.<input aria-label={`Cantidad ${index + 1}`} type="number" min="1" required value={line.quantity} onChange={(e) => patchLine(line.id, { quantity: e.target.value })} /></label><label className={styles.product}>Producto<input aria-label={`Producto ${index + 1}`} value={line.product} onChange={(e) => search(line, e.target.value)} placeholder="Ej. cuaderno" />{choices[line.id]?.length ? <div className={styles.results}>{choices[line.id].map((product) => <button type="button" key={product.id} onClick={() => pick(line, product)}><strong>{product.product}</strong>{product.brand && <span>{product.brand}</span>}</button>)}</div> : null}</label>{line.selected?.brand && <p className={styles.brand}>{line.selected.brand}</p>}{line.selected && line.selected.presentations.length > 1 && <label>Presentación comercial<select value={line.presentationId} onChange={(e) => patchLine(line.id, { presentationId: e.target.value })}><option value="">Indistinto — confirma vendedora</option>{line.selected.presentations.map((p) => <option key={p.id} value={p.id}>{p.label}{p.physical_quantity ? ` · ${p.physical_quantity} unidades` : ""}</option>)}</select></label>}{line.selected?.attributes.filter((attribute) => attribute.options.length > 1).map((attribute) => <label key={attribute.key}>{attribute.label}<select value={line.attributes[attribute.key] || ""} onChange={(e) => patchLine(line.id, { attributes: { ...line.attributes, [attribute.key]: e.target.value } })}><option value="">Indistinto</option>{attribute.options.map((option) => <option key={option} value={option}>{option}</option>)}</select></label>)}<label className={styles.wide}>Preferencias u observaciones (opcional)<input value={line.preferenceNote} onChange={(e) => patchLine(line.id, { preferenceNote: e.target.value })} maxLength={500} placeholder="Ej. color, tamaño o modelo solicitado" /></label><button type="button" className={styles.remove} aria-label="Eliminar fila" onClick={() => setLines((current) => current.length === 1 ? [emptyLine()] : current.filter((item) => item.id !== line.id))}><Trash2 size={18} /></button>{line.originalText && <p className={styles.original}>Texto original: {line.originalText}</p>}{line.warning && <p className={styles.warning}>{line.warning}</p>}</article>)}</div><button type="button" className={styles.add} onClick={() => setLines((current) => [...current, emptyLine()])}><Plus size={17} /> Agregar producto</button></section>{message && <p className={styles.message} role="alert">{message}</p>}<button className={styles.submit} disabled={sending}>{sending ? <><LoaderCircle className={styles.spin} size={18} /> Enviando…</> : "Solicitar cotización"}</button></form></main>;
}
