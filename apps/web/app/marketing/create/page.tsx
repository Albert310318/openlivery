"use client";

import { FormEvent, useEffect, useRef, useState, type CSSProperties } from "react";
import { useParams } from "next/navigation";
import { useRouter } from "next/navigation";
import { AlertTriangle, CalendarClock, Eye, Image as ImageIcon, RefreshCw, WandSparkles } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { useToast } from "@/components/toast";
import { buildMarketingProposal, MarketingFrame, useMarketingClient } from "@/components/marketing-context";
import type { MarketingAsset, MarketingBrandKit, MarketingCapabilities, MarketingConnection, MarketingPost, MarketingProduct, MarketingPromotion, MarketingSocialDestination } from "@/types";

type FormState = {
  internal_title: string;
  copy: string;
  cta: string;
  hashtags: string;
  promotion_id: string;
  product_id: string;
  asset_id: string;
  intervention_level: MarketingPost["intervention_level"];
  format: MarketingPost["format"];
};

const emptyForm = (): FormState => ({ internal_title: "", copy: "", cta: "", hashtags: "", promotion_id: "", product_id: "", asset_id: "", intervention_level: "original", format: "1080x1080" });

function scheduleParts(value: string, timeZone: string) {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date(value));
  const fields = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return { date: `${fields.year}-${fields.month}-${fields.day}`, time: `${fields.hour}:${fields.minute}` };
}

export default function CreateMarketingPostPage() {
  const router = useRouter();
  const toast = useToast();
  const params = useParams<{ id?: string }>();
  const editingId = typeof params?.id === "string" ? params.id : "";
  const { client, loading, error } = useMarketingClient();
  const [products, setProducts] = useState<MarketingProduct[]>([]);
  const [promotions, setPromotions] = useState<MarketingPromotion[]>([]);
  const [assets, setAssets] = useState<MarketingAsset[]>([]);
  const [brandKit, setBrandKit] = useState<MarketingBrandKit | null>(null);
  const [capabilities, setCapabilities] = useState<MarketingCapabilities>({ image_provider_configured: false, image_provider: "not_configured" });
  const [connections, setConnections] = useState<MarketingConnection[]>([]);
  const [selectedDestinations, setSelectedDestinations] = useState<string[]>([]);
  const [tiktokCompliance, setTiktokCompliance] = useState(false);
  const [tiktokMode, setTiktokMode] = useState<"direct" | "upload">("upload");
  const [tiktokPrivacy, setTiktokPrivacy] = useState("");
  const [, setTiktokPrivacyOptions] = useState<string[]>([]);
  const [message, setMessage] = useState("");
  const [idea, setIdea] = useState("");
  const [creativeStyle, setCreativeStyle] = useState<"Profesional" | "Promocional" | "Minimalista" | "Creativo">("Profesional");
  const [generating, setGenerating] = useState(false);
  const [saved, setSaved] = useState<MarketingPost | null>(null);
  const [scheduleDate, setScheduleDate] = useState("");
  const [scheduleTime, setScheduleTime] = useState("");
  const [scheduleTimezone, setScheduleTimezone] = useState("America/Lima");
  const [scheduling, setScheduling] = useState(false);
  const [form, setForm] = useState<FormState>(emptyForm);
  const automaticValues = useRef<Record<string, string>>({});
  const automaticAsset = useRef("");

  useEffect(() => {
    if (!client) return;
    Promise.all([
      api<MarketingProduct[]>(`/marketing/products?client_id=${client.id}`),
      api<MarketingPromotion[]>(`/marketing/promotions?client_id=${client.id}`),
      api<MarketingAsset[]>(`/marketing/assets?client_id=${client.id}`),
      api<MarketingBrandKit>(`/marketing/brand-kit?client_id=${client.id}`),
      api<MarketingCapabilities>("/marketing/capabilities"),
      api<MarketingConnection[]>(`/marketing/networks?client_id=${client.id}`),
      api<{ timezone: string }>(`/marketing/calendar?client_id=${client.id}`),
    ]).then(([loadedProducts, loadedPromotions, loadedAssets, loadedKit, loadedCapabilities, loadedConnections, calendar]) => {
      setProducts(loadedProducts);
      setPromotions(loadedPromotions);
      setAssets(loadedAssets);
      setBrandKit(loadedKit);
      setCapabilities(loadedCapabilities);
      setConnections(loadedConnections);
      setScheduleTimezone(calendar.timezone || "America/Lima");
    }).catch((reason) => setMessage(messageFrom(reason)));
  }, [client]);

  useEffect(() => {
    if (!client || !editingId) return;
    api<MarketingPost>(`/marketing/posts/${editingId}?client_id=${client.id}`).then((post) => {
      setSaved(post);
      setForm({
        internal_title: post.internal_title, copy: post.copy, cta: post.cta, hashtags: post.hashtags,
        promotion_id: post.promotion_id || "", product_id: post.product_id || "", asset_id: post.asset_id || "",
        intervention_level: post.intervention_level, format: post.format,
      });
      setSelectedDestinations(post.destinations.map((item) => item.destination_id));
      if (post.scheduled_at) {
        const parts = scheduleParts(post.scheduled_at, scheduleTimezone);
        setScheduleDate(parts.date);
        setScheduleTime(parts.time);
      }
      const tiktok = post.destinations.find((item) => item.network === "tiktok");
      if (tiktok) {
        setTiktokCompliance(tiktok.compliance_confirmed);
        setTiktokMode(tiktok.publish_mode === "direct" ? "direct" : "upload");
        setTiktokPrivacy(tiktok.privacy_level || "");
      }
    }).catch((reason) => setMessage(messageFrom(reason)));
  }, [client, editingId, scheduleTimezone]);

  const selectedPromotion = promotions.find((item) => item.id === form.promotion_id) || null;
  const selectedProduct = products.find((item) => item.id === form.product_id) || null;
  const selectedAsset = assets.find((item) => item.id === form.asset_id && item.is_active) || null;
  const proposal = client ? buildMarketingProposal(client.name, selectedPromotion, selectedProduct, brandKit) : { internal_title: "", copy: "", cta: "", hashtags: "" };

  function applyProposal(force = false) {
    if (!client || (!selectedPromotion && !selectedProduct)) {
      setMessage("Selecciona una promoción o un producto para preparar una propuesta.");
      return;
    }
    const nextProposal = buildMarketingProposal(client.name, selectedPromotion, selectedProduct, brandKit);
    setForm((current) => {
      const next = { ...current };
      for (const field of ["internal_title", "copy", "cta", "hashtags"] as const) {
        if (force || !current[field].trim() || current[field] === automaticValues.current[field]) next[field] = nextProposal[field];
      }
      return next;
    });
    automaticValues.current = nextProposal;
    setSaved((current) => current ? { ...current, status: "draft", approved_at: null } : null);
    setMessage("Propuesta preparada con información real de tu negocio. Puedes editarla antes de guardar.");
  }

  useEffect(() => {
    if (!client || (!selectedPromotion && !selectedProduct) || !brandKit) return;
    const nextProposal = buildMarketingProposal(client.name, selectedPromotion, selectedProduct, brandKit);
    setForm((current) => {
      const next = { ...current };
      for (const field of ["internal_title", "copy", "cta", "hashtags"] as const) {
        if (!current[field].trim() || current[field] === automaticValues.current[field]) next[field] = nextProposal[field];
      }
      if (!current.asset_id || current.asset_id === automaticAsset.current) {
        const preferredAsset = selectedPromotion?.asset_id || "";
        next.asset_id = preferredAsset;
        automaticAsset.current = preferredAsset;
      }
      return next;
    });
    automaticValues.current = nextProposal;
  }, [brandKit, client, form.product_id, form.promotion_id, products, promotions, selectedProduct, selectedPromotion]);

  function change(key: keyof FormState, value: string) {
    if (["internal_title", "copy", "cta", "hashtags"].includes(key)) automaticValues.current[key] = "";
    if (key === "asset_id") automaticAsset.current = "";
    setSaved((current) => current ? { ...current, status: "draft", approved_at: null } : null);
    setForm((current) => ({ ...current, [key]: value }));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!client) return;
    setMessage("");
    try {
      const allDestinations = connections.flatMap((item) => item.destinations);
      const destinations = selectedDestinations.flatMap((id) => {
        const destination = allDestinations.find((item) => item.id === id);
        if (!destination) return [];
        return { destination_id: id, caption: [form.copy, form.cta, form.hashtags].filter(Boolean).join("\n\n"), publish_mode: destination.network === "tiktok" ? tiktokMode : "direct", privacy_level: destination.network === "tiktok" && tiktokMode === "direct" ? tiktokPrivacy || null : null, is_aigc: form.intervention_level === "ai_creative", compliance_confirmed: destination.network === "tiktok" ? tiktokCompliance : true };
      });
      const activePostId = editingId || saved?.id;
      const endpoint = activePostId ? `/marketing/posts/${activePostId}?client_id=${client.id}` : `/marketing/posts?client_id=${client.id}`;
      const post = await api<MarketingPost>(endpoint, { method: activePostId ? "PATCH" : "POST", body: JSON.stringify({ ...form, promotion_id: form.promotion_id || null, product_id: form.product_id || null, asset_id: form.asset_id || null, scheduled_at: null, target_networks: [], destinations }) });
      setSaved(post);
      setMessage("La publicación fue guardada como borrador.");
      toast.success("La publicación fue guardada como borrador.");
    } catch (reason) {
      console.error("No se pudo guardar el borrador de Marketing", reason);
      const detail = messageFrom(reason);
      setMessage(detail || "No se pudo guardar la publicación. Revisa los datos e inténtalo nuevamente.");
    }
  }

  async function generateWithAI() {
    if (!client || generating) return;
    if (!brandKit?.ai_generation_enabled) {
      setMessage("La generación con IA está desactivada para esta empresa. Actívala en Kit de marca.");
      return;
    }
    if (brandKit.ai_monthly_used >= brandKit.ai_monthly_limit) {
      setMessage("Esta empresa alcanzó su límite mensual de generaciones con IA.");
      return;
    }
    if (!idea.trim() || (!form.product_id && !form.promotion_id)) {
      setMessage("Escribe qué quieres promocionar y selecciona un producto o promoción registrada.");
      return;
    }
    setGenerating(true);
    setMessage("");
    try {
      const post = await api<MarketingPost>(`/marketing/posts/generate-ai?client_id=${client.id}`, {
        method: "POST",
        body: JSON.stringify({ idea: idea.trim(), post_id: saved?.id || editingId || null, product_id: form.product_id || null, promotion_id: form.promotion_id || null, format: form.format, style: creativeStyle }),
      });
      setSaved(post);
      setForm((current) => ({ ...current, internal_title: post.internal_title, copy: post.copy, cta: post.cta, hashtags: post.hashtags, intervention_level: "ai_creative", asset_id: "" }));
      setMessage("Propuesta generada y guardada como borrador. Revísala antes de aprobar o publicar.");
    } catch (reason) {
      console.error("No se pudo generar el contenido de Marketing", reason);
      setMessage(messageFrom(reason));
    }
    finally { setGenerating(false); }
  }

  async function submitForApproval() {
    if (!client || !saved) return;
    try {
      setSaved(await api<MarketingPost>(`/marketing/posts/${saved.id}/submit?client_id=${client.id}`, { method: "POST" }));
      setMessage("Publicación enviada a aprobación.");
    } catch (reason) { setMessage(messageFrom(reason)); }
  }

  async function approve() {
    if (!client || !saved) return;
    try {
      if (!previewImage) { setMessage("Debes seleccionar o subir una imagen antes de aprobar."); return; }
      if (!selectedDestinations.length) { setMessage("Debes seleccionar al menos una cuenta conectada para publicar."); return; }
      if (saved.status === "draft") await api(`/marketing/posts/${saved.id}/submit?client_id=${client.id}`, { method: "POST" });
      const approved = await api<MarketingPost>(`/marketing/posts/${saved.id}/approve?client_id=${client.id}`, { method: "POST" });
      setSaved(approved); setMessage("La publicación fue aprobada."); toast.success("La publicación fue aprobada.");
    }
    catch (reason) { setMessage(messageFrom(reason)); }
  }

  async function publishNow() {
    if (!client || !saved) return;
    if (!previewImage) {
      setMessage("Debes seleccionar o subir una imagen antes de publicar.");
      return;
    }
    if (!selectedDestinations.length || !saved.destinations.length) {
      setMessage("Debes seleccionar al menos una cuenta conectada para publicar.");
      return;
    }
    if (!window.confirm(`Confirma publicar ahora en ${saved.destinations.length} cuenta(s) destino con la vista previa actual.`)) return;
    try {
      const published = await api<MarketingPost>(`/marketing/posts/${saved.id}/publish-now?client_id=${client.id}`, { method: "POST", body: JSON.stringify({ confirm: true }) });
      setSaved(published);
      const failures = published.destinations.filter((item) => item.status !== "published");
      if (failures.length) { setMessage("No se pudo publicar en una o más cuentas. Revisa los destinos fallidos desde Publicaciones."); toast.error("No se pudo publicar en una o más cuentas."); }
      else { toast.success("La publicación se envió correctamente."); router.push(`/marketing/publications?client_id=${encodeURIComponent(client.id)}`); }
    }
    catch (reason) {
      console.error("No se pudo publicar el contenido de Marketing", reason);
      setMessage(messageFrom(reason));
    }
  }

  async function schedulePublication() {
    if (!client || !saved) return;
    if (!previewImage) { setMessage("Debes seleccionar o subir una imagen antes de programar."); return; }
    if (!saved.destinations.length) { setMessage("Debes seleccionar al menos una cuenta conectada para programar."); return; }
    if (!scheduleDate || !scheduleTime) { setMessage("Selecciona la fecha y la hora de publicación."); return; }
    if (!["approved", "scheduled"].includes(saved.status)) { setMessage("Aprueba la publicación antes de programarla."); return; }
    if (!window.confirm(`¿Programar esta publicación para ${scheduleDate} a las ${scheduleTime} (${scheduleTimezone})?`)) return;
    setScheduling(true);
    try {
      const scheduled = await api<MarketingPost>(`/marketing/posts/${saved.id}/schedule?client_id=${client.id}`, {
        method: "POST",
        body: JSON.stringify({ local_date: scheduleDate, local_time: scheduleTime, timezone: scheduleTimezone }),
      });
      setSaved(scheduled);
      toast.success("La publicación fue programada correctamente.");
      router.push(`/marketing/publications?client_id=${encodeURIComponent(client.id)}`);
    } catch (reason) { setMessage(messageFrom(reason)); }
    finally { setScheduling(false); }
  }

  if (loading) return <div className="page"><p>Cargando…</p></div>;
  if (error || !client) return <div className="page"><div className="alert">{error || "Empresa no disponible."}</div></div>;

  const previewImage = saved?.image_url || selectedAsset?.image_url || selectedProduct?.image_url || null;
  const previewTitle = form.internal_title || proposal.internal_title || "Título de tu publicación";
  const previewCopy = form.copy || proposal.copy || "Aquí verás una propuesta basada en datos reales.";
  const previewCta = form.cta || proposal.cta || "CTA";
  const price = selectedPromotion?.price_promotional ?? selectedPromotion?.price_normal ?? selectedProduct?.price ?? null;
  const priceLabel = price === null || price === "" ? "" : `S/ ${Number(price).toFixed(2)}`;
  const previewStyle = { "--preview-primary": brandKit?.primary_color || "#635BFF", "--preview-secondary": brandKit?.secondary_color || "#17213B", "--preview-accent": brandKit?.accent_color || brandKit?.primary_color || "#635BFF" } as CSSProperties;
  const formatClass = `flyer-preview-${form.format.replace("x", "-")}`;
  const availableDestinations = connections.flatMap((item) => item.destinations.filter((destination) => destination.status === "connected" && destination.is_selected && Object.values(destination.capabilities).some(Boolean)));
  const selectedAccounts = availableDestinations.filter((item) => selectedDestinations.includes(item.id));

  async function toggleDestination(destination: MarketingSocialDestination) {
    setSaved((current) => current ? { ...current, status: "draft", approved_at: null } : null);
    const selecting = !selectedDestinations.includes(destination.id);
    setSelectedDestinations((current) => selecting ? [...current, destination.id] : current.filter((id) => id !== destination.id));
    if (selecting && destination.network === "tiktok" && client) {
      try {
        const payload = await api<{ data?: { privacy_level_options?: string[] } }>(`/marketing/destinations/${destination.id}/creator-info?client_id=${client.id}`);
        const options = payload.data?.privacy_level_options || [];
        setTiktokPrivacyOptions(options);
        setMessage(options.length ? `TikTok permite actualmente: ${options.join(", ")}. Elige una de estas opciones para publicación directa.` : "TikTok no devolvió opciones de privacidad disponibles; usa borradores o reconecta la cuenta.");
      } catch (reason) { setMessage(messageFrom(reason)); }
    }
  }

  return <MarketingFrame clientId={client.id} title={editingId ? "Revisar publicación" : "Crear publicación"} description="Crea, revisa y publica únicamente después de una confirmación final."><div className="marketing-composer"><form className="panel marketing-form" onSubmit={submit}><div className="panel-head"><div><h3><WandSparkles size={17} /> Contenido de la publicación</h3><p>La IA solo usa productos, promociones y marca registrados para esta empresa.</p></div><button type="button" className="button ghost small" onClick={() => applyProposal(true)} disabled={!selectedPromotion && !selectedProduct}><RefreshCw size={14} /> Preparar texto</button></div><label>¿Qué quieres promocionar?<textarea value={idea} onChange={(event) => setIdea(event.target.value)} placeholder="Ejemplo: destacar nuestro pollo a la brasa para el almuerzo" maxLength={1000} /></label><div className="form-grid"><label>Promoción<select value={form.promotion_id} onChange={(e) => change("promotion_id", e.target.value)}><option value="">Sin promoción</option>{promotions.filter((item) => item.lifecycle !== "expired").map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label><label>Producto<select value={form.product_id} onChange={(e) => change("product_id", e.target.value)}><option value="">Sin producto</option>{products.filter((item) => item.is_available).map((item) => <option key={item.id} value={item.id}>{item.name} · S/ {Number(item.price).toFixed(2)}</option>)}</select></label></div><div className="form-grid"><label>Formato<select value={form.format} onChange={(e) => change("format", e.target.value)}><option value="1080x1080">1:1 · Feed universal</option><option value="1080x1350">4:5 · Feed vertical</option><option value="1080x1920">9:16 · Stories y Reels</option></select></label><label>Estilo<select value={creativeStyle} onChange={(e) => setCreativeStyle(e.target.value as typeof creativeStyle)}><option>Profesional</option><option>Promocional</option><option>Minimalista</option><option>Creativo</option></select></label></div><small className="field-help">OpenAI genera lienzos nativos 1024×1024 o 1024×1536; la vista previa marca el encuadre final para cada red.</small><button type="button" className="button primary" onClick={generateWithAI} disabled={generating || !capabilities.image_provider_configured}><WandSparkles size={16} /> {generating ? "Generando…" : saved?.image_generation_status === "ready" ? "Regenerar con IA" : "Generar con IA"}</button>{!capabilities.image_provider_configured && <div className="alert alert-info"><AlertTriangle size={15} /> Configura el proveedor OpenAI de la agencia para generar imágenes y textos.</div>}<label>Título interno<input value={form.internal_title} onChange={(e) => change("internal_title", e.target.value)} placeholder="Título para identificar el borrador" required /></label><label>Foto de biblioteca<select value={form.asset_id} onChange={(e) => change("asset_id", e.target.value)}><option value="">Usar imagen generada o ninguna</option>{assets.filter((item) => item.is_active).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select><small className="field-help"><ImageIcon size={13} /> Una foto elegida reemplaza la imagen generada al guardar.</small></label><label>Descripción<textarea value={form.copy} onChange={(e) => change("copy", e.target.value)} /></label><label>Llamada a la acción<input value={form.cta} onChange={(e) => change("cta", e.target.value)} /></label><label>Hashtags<input value={form.hashtags} onChange={(e) => change("hashtags", e.target.value)} /></label><fieldset className="destination-picker"><legend>Cuentas destino</legend>{availableDestinations.length ? availableDestinations.filter((destination) => destination.network !== "tiktok").map((destination) => <label className="check-row" key={destination.id}><input type="checkbox" checked={selectedDestinations.includes(destination.id)} onChange={() => toggleDestination(destination)} /><span>{destination.display_name}{destination.username ? ` · @${destination.username}` : ""} <small>{destination.network}</small></span></label>) : <p className="field-help">Puedes guardar el borrador ahora. Debes conectar al menos una cuenta en Redes conectadas antes de publicar.</p>}</fieldset>{message && <div className="alert alert-info">{message}</div>}<div className="form-footer"><button className="button secondary">Guardar borrador</button>{saved?.status === "draft" && <button type="button" className="button secondary" onClick={submitForApproval}>Enviar a aprobación</button>}{saved?.status === "pending_approval" && <button type="button" className="button secondary" onClick={approve}>Aprobar versión final</button>}</div>{saved && ["approved", "scheduled"].includes(saved.status) && <div className="publication-actions">{!saved.destinations.length && <span className="field-help">Debes conectar al menos una cuenta en Redes conectadas antes de publicar.</span>}<button type="button" className="button primary" disabled={!saved.destinations.length || saved.status === "scheduled"} onClick={publishNow}>Publicar ahora…</button><div className="publication-scheduler"><div className="form-grid"><label>Fecha<input type="date" value={scheduleDate} min={new Date().toISOString().slice(0, 10)} onChange={(event) => setScheduleDate(event.target.value)} /></label><label>Hora<input type="time" value={scheduleTime} onChange={(event) => setScheduleTime(event.target.value)} /></label></div><span className="field-help">Zona horaria: <strong>{scheduleTimezone}</strong>. AYV procesará la hora en UTC aunque cierres esta página.</span><button type="button" className="button secondary" disabled={scheduling || !saved.destinations.length} onClick={schedulePublication}><CalendarClock size={16} /> {saved.status === "scheduled" ? "Reprogramar publicación" : "Programar publicación"}</button></div></div>}</form><aside className="panel marketing-preview"><div className="panel-head"><div><h3><Eye size={17} /> Vista previa editable</h3><p>Imagen y texto final antes de confirmar.</p></div></div>{previewImage ? <img className={`network-preview-image ${formatClass}`} style={previewStyle} src={previewImage} alt={selectedAsset?.name || selectedProduct?.name || "Creatividad publicitaria"} /> : <div className="flyer-preview-empty"><ImageIcon size={22} /> Genera o selecciona una imagen.</div>}<div className="network-preview-copy"><strong>{previewTitle}</strong>{priceLabel && <small>{priceLabel}</small>}<p>{previewCopy}</p><em>{previewCta}</em><p>{form.hashtags}</p></div>{selectedAccounts.map((destination) => <div className="network-preview-destination" key={destination.id}><b>{destination.network}</b><span>{destination.display_name}</span></div>)}{saved && <div className="marketing-preview-note">Estado: {saved.status}</div>}{saved?.destinations.map((destination) => <div className="network-preview-destination" key={destination.id}><span>{destination.display_name}</span><b>{destination.status}{destination.error_message ? ` · ${destination.error_message}` : ""}</b></div>)}</aside></div></MarketingFrame>;
}
