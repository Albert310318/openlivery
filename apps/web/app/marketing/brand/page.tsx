"use client";

import { FormEvent, useEffect, useState } from "react";
import { Palette, Sparkles, Upload } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { MarketingFrame, useMarketingClient } from "@/components/marketing-context";
import type { MarketingBrandKit } from "@/types";

const styles = ["Profesional", "Minimalista", "Moderno", "Elegante", "Divertido", "Gastronómico"];

export default function MarketingBrandPage() {
  const { client, loading, error } = useMarketingClient();
  const [kit, setKit] = useState<MarketingBrandKit | null>(null);
  const [message, setMessage] = useState("");
  const [logo, setLogo] = useState<File | null>(null);
  const [saving, setSaving] = useState(false);
  const [businessName, setBusinessName] = useState("");
  const [businessDescription, setBusinessDescription] = useState("");

  useEffect(() => { if (client) api<MarketingBrandKit>(`/marketing/brand-kit?client_id=${client.id}`).then(setKit).catch((reason) => setMessage(messageFrom(reason))); }, [client]);
  useEffect(() => { if (client) { setBusinessName(client.name); setBusinessDescription(client.description || ""); } }, [client]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!client || !kit) return;
    setSaving(true);
    try {
      await api(`/clients/${client.id}`, { method: "PATCH", body: JSON.stringify({ name: businessName.trim(), description: businessDescription.trim() }) });
      const updated = await api<MarketingBrandKit>(`/marketing/brand-kit?client_id=${client.id}`, {
        method: "PUT",
        body: JSON.stringify({
          primary_color: kit.primary_color, secondary_color: kit.secondary_color, accent_color: kit.accent_color,
          visual_style: kit.visual_style, whatsapp: kit.whatsapp, address: kit.address, website: kit.website,
          short_brand_text: kit.short_brand_text, default_cta: kit.default_cta,
          weekly_posts_count: Number(kit.weekly_posts_count), auto_publish_without_approval: false,
          ai_generation_enabled: kit.ai_generation_enabled, ai_monthly_limit: Number(kit.ai_monthly_limit),
        }),
      });
      setKit(updated);
      if (logo) {
        const body = new FormData(); body.append("client_id", client.id); body.append("file", logo);
        setKit(await api<MarketingBrandKit>("/marketing/brand-kit/logo", { method: "POST", body }));
        setLogo(null);
      }
      setMessage("Kit de marca y controles de IA guardados.");
    } catch (reason) { setMessage(messageFrom(reason)); }
    finally { setSaving(false); }
  }

  if (loading) return <div className="page"><p>Cargando…</p></div>;
  if (error || !client || !kit) return <div className="page"><div className="alert">{error || "Cargando kit de marca…"}</div></div>;
  const update = (key: keyof MarketingBrandKit, value: string | number | boolean) => setKit({ ...kit, [key]: value });

  const usagePercent = kit.ai_monthly_limit ? Math.min(100, Math.round((kit.ai_monthly_used / kit.ai_monthly_limit) * 100)) : 0;
  return <MarketingFrame clientId={client.id} title="Kit de marca" description="Una identidad consistente para cada publicación, campaña y creatividad.">
    <form className="brand-studio" onSubmit={save}>
      <section className="brand-card"><header><span><Palette size={18} /></span><div><h2>Identidad del negocio</h2><p>Información base que AYV utilizará para presentar tu marca.</p></div></header><div className="brand-card-body">
        <div className="brand-logo-row"><label className="brand-logo-drop"><input type="file" accept="image/jpeg,image/png,image/webp" onChange={(e) => setLogo(e.target.files?.[0] || null)} />{kit.logo_url ? <img src={kit.logo_url} alt="Logo actual" /> : <span><Upload size={21} /></span>}<div><strong>{logo ? logo.name : kit.logo_url ? "Cambiar logotipo" : "Subir logotipo"}</strong><small>PNG, JPG o WebP. Usa una versión nítida y legible.</small></div></label><div className="brand-color-preview" style={{ background: `linear-gradient(135deg, ${kit.primary_color}, ${kit.secondary_color})` }}><small>Vista de paleta</small><strong>{businessName || "Tu marca"}</strong></div></div>
        <div className="form-grid"><label>Nombre comercial<input required maxLength={180} value={businessName} onChange={(e) => setBusinessName(e.target.value)} /></label><label>Descripción comercial<input maxLength={500} value={businessDescription} onChange={(e) => setBusinessDescription(e.target.value)} placeholder="Describe brevemente el negocio" /></label></div>
        <div className="brand-color-grid"><label>Color principal<div className="brand-color-input"><input type="color" value={kit.primary_color} onChange={(e) => update("primary_color", e.target.value)} /><span>{kit.primary_color}</span></div></label><label>Color secundario<div className="brand-color-input"><input type="color" value={kit.secondary_color} onChange={(e) => update("secondary_color", e.target.value)} /><span>{kit.secondary_color}</span></div></label><label>Color de acento<div className="brand-color-input"><i style={{ background: kit.accent_color || "#eef0f4" }} /><input value={kit.accent_color} onChange={(e) => update("accent_color", e.target.value)} placeholder="#F59E0B" /></div></label></div>
        <label>Estilo visual<select value={kit.visual_style} onChange={(e) => update("visual_style", e.target.value)}>{styles.map((style) => <option key={style}>{style}</option>)}</select><small className="field-help">Orienta el tono visual de las propuestas generadas.</small></label>
      </div></section>
      <section className="brand-card"><header><span><Upload size={18} /></span><div><h2>Configuración comercial</h2><p>Datos reales que pueden incorporarse al contenido.</p></div></header><div className="brand-card-body"><div className="form-grid"><label>WhatsApp comercial<input value={kit.whatsapp} onChange={(e) => update("whatsapp", e.target.value)} placeholder="Número comercial confirmado" /></label><label>Llamada a la acción<input value={kit.default_cta} onChange={(e) => update("default_cta", e.target.value)} placeholder="Escríbenos por WhatsApp" /></label></div><div className="form-grid"><label>Dirección opcional<input value={kit.address} onChange={(e) => update("address", e.target.value)} /></label><label>Sitio web opcional<input value={kit.website} onChange={(e) => update("website", e.target.value)} /></label></div><label>Texto corto de marca<textarea rows={3} value={kit.short_brand_text} onChange={(e) => update("short_brand_text", e.target.value)} placeholder="Una descripción real y breve del negocio" /></label><label>Frecuencia semanal<input type="number" min="1" max="14" value={kit.weekly_posts_count} onChange={(e) => update("weekly_posts_count", Number(e.target.value))} /><small className="field-help">Objetivo editorial; nunca publica automáticamente.</small></label></div></section>
      <section className="brand-card brand-ai-card"><header><span><Sparkles size={18} /></span><div><h2>IA para Marketing</h2><p>Controla disponibilidad y consumo sin revelar la credencial OpenAI.</p></div></header><div className="brand-card-body"><label className="switch-row compact"><span><strong>Permitir generación con IA</strong><small>Activa imágenes y textos únicamente para esta empresa.</small></span><input type="checkbox" checked={kit.ai_generation_enabled} onChange={(e) => update("ai_generation_enabled", e.target.checked)} /></label><div className="ai-usage-grid"><label><span>Límite mensual</span><input type="number" min="0" max="1000" value={kit.ai_monthly_limit} onChange={(e) => update("ai_monthly_limit", Number(e.target.value))} /></label><div className="ai-usage-card"><span>Uso del mes</span><strong>{kit.ai_monthly_used}<small> / {kit.ai_monthly_limit}</small></strong><div><i style={{ width: `${usagePercent}%` }} /></div><small>{usagePercent}% consumido</small></div></div></div></section>
      {message && <div className="alert alert-info">{message}</div>}
      <div className="brand-savebar"><span>Los cambios se aplican a futuras creatividades.</span><button className="button primary" disabled={saving}>{saving ? "Guardando…" : "Guardar kit de marca"}</button></div>
    </form>
  </MarketingFrame>;
}
