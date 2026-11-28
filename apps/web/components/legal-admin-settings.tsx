"use client";

import { FormEvent, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, FileCheck2, LoaderCircle, Save } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { useToast } from "@/components/toast";
import type { User } from "@/types";
import type { PublicLegal } from "@/components/legal-page";

type AdminLegal = PublicLegal & { internal_notes: string };
const documentNames: Record<string, string> = { privacy: "Privacidad", terms: "Términos", data_deletion: "Eliminación de datos", cookies: "Cookies" };

export function LegalAdminSettings() {
  const toast = useToast();
  const [data, setData] = useState<AdminLegal | null>(null);
  const [allowed, setAllowed] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<User>("/auth/me").then((user) => {
      if (!user.is_vendiq_admin) return;
      setAllowed(true);
      return api<AdminLegal>("/legal/admin").then(setData);
    }).catch(() => {});
  }, []);

  async function saveSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    const form = new FormData(event.currentTarget);
    const nullable = (name: string) => String(form.get(name) || "").trim() || null;
    try {
      const updated = await api<AdminLegal>("/legal/admin/settings", { method: "PUT", body: JSON.stringify({
        trade_name: form.get("trade_name"),
        public_legal_name: nullable("public_legal_name"),
        public_tax_id: nullable("public_tax_id"),
        public_address: nullable("public_address"),
        public_privacy_email: nullable("public_privacy_email"),
        public_support_email: nullable("public_support_email"),
        internal_notes: form.get("internal_notes"),
        review_status: form.get("review_status"),
      }) });
      setData(updated);
      toast.success("Información legal guardada.");
    } catch (error) { toast.error(messageFrom(error)); } finally { setBusy(false); }
  }

  async function saveDocument(event: FormEvent<HTMLFormElement>, type: string) {
    event.preventDefault();
    setBusy(true);
    const form = new FormData(event.currentTarget);
    try {
      const updated = await api<AdminLegal>(`/legal/admin/documents/${type}`, { method: "PUT", body: JSON.stringify({ version: form.get("version"), status: form.get("status") }) });
      setData(updated);
      toast.success(`Versión de ${documentNames[type]} guardada.`);
    } catch (error) { toast.error(messageFrom(error)); } finally { setBusy(false); }
  }

  if (!allowed) return null;
  if (!data) return <section className="section-block legal-admin"><div className="section-heading"><div><h2>Información legal</h2><p>Cargando configuración restringida…</p></div></div></section>;

  return <section className="section-block legal-admin" aria-labelledby="legal-admin-title">
    <div className="section-heading"><div><h2 id="legal-admin-title">Información legal</h2><p>Solo visible para el administrador general de AYY. Los campos públicos nunca se completan desde perfiles personales.</p></div></div>
    <div className={`legal-requirements ${data.pending_requirements.length ? "pending" : "complete"}`}>
      {data.pending_requirements.length ? <AlertTriangle size={20} /> : <CheckCircle2 size={20} />}
      <div><strong>{data.pending_requirements.length ? "Requisitos pendientes" : "Datos mínimos completos"}</strong>{data.pending_requirements.length ? <ul>{data.pending_requirements.map((item) => <li key={item}>{item}</li>)}</ul> : <p>La publicación sigue siendo una decisión sujeta a validación jurídica.</p>}</div>
    </div>
    <form className="form-section" onSubmit={saveSettings}>
      <div className="section-copy"><h2>Operador y contactos</h2><p>Separa la información que verá el público de las notas internas.</p></div>
      <div className="form-fields">
        <label>Marca comercial pública<input name="trade_name" required defaultValue={data.operator.trade_name} /></label>
        <div className="form-grid"><label>Razón social / nombre legal<input name="public_legal_name" defaultValue={data.operator.legal_name || ""} placeholder="Pendiente de completar" /></label><label>RUC / identificación aplicable<input name="public_tax_id" defaultValue={data.operator.tax_id || ""} placeholder="Pendiente de completar" /></label></div>
        <label>Domicilio legal o comercial<textarea name="public_address" defaultValue={data.operator.address || ""} placeholder="Pendiente de completar" /></label>
        <div className="form-grid"><label>Correo público de privacidad<input name="public_privacy_email" type="email" defaultValue={data.operator.privacy_email || ""} /></label><label>Correo público de soporte<input name="public_support_email" type="email" defaultValue={data.operator.support_email || ""} /></label></div>
        <label>Notas internas (no públicas)<textarea name="internal_notes" defaultValue={data.internal_notes} /></label>
        <label>Estado de revisión<select name="review_status" defaultValue={data.review_status}><option value="pending">Pendiente de revisión jurídica</option><option value="reviewed">Revisión jurídica registrada</option></select></label>
        <button className="button primary align-start" disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <Save size={16} />} Guardar información legal</button>
      </div>
    </form>
    <div className="legal-version-grid">
      {data.documents.map((document) => <form className="legal-version-card" key={`${document.type}-${document.version}`} onSubmit={(event) => saveDocument(event, document.type)}>
        <div><FileCheck2 size={19} /><h3>{documentNames[document.type]}</h3></div>
        <label>Versión<input name="version" required pattern="[A-Za-z0-9._-]+" defaultValue={document.version} /></label>
        <label>Estado<select name="status" defaultValue={document.status}><option value="draft">Borrador</option><option value="pending_review">Pendiente de revisión</option><option value="published">Publicado</option></select></label>
        <small>Al cambiar el identificador se crea una versión nueva y se conserva la anterior. Una versión publicada es inmutable.</small>
        <button className="button ghost" disabled={busy}>Guardar versión</button>
      </form>)}
    </div>
  </section>;
}
