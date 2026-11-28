"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { ArrowRight, Bot, Building2, Check, LoaderCircle, ShieldCheck } from "lucide-react";
import { Alert } from "@/components/ui";
import { api, messageFrom } from "@/lib/api";
import { PortalEmailVerification, type VerificationPending } from "@/components/portal-email-verification";
import { BrandLogo } from "@/components/brand";
import { LegalFooter } from "@/components/legal-footer";
import type { PublicLegal } from "@/components/legal-page";

export default function RegistrationPage() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pending, setPending] = useState<VerificationPending | null>(null);
  const [legal, setLegal] = useState<PublicLegal | null>(null);
  const [legalLoaded, setLegalLoaded] = useState(false);

  useEffect(() => { api<PublicLegal>("/legal/public").then(setLegal).catch(() => setLegal(null)).finally(() => setLegalLoaded(true)); }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const data = new FormData(event.currentTarget);
    const password = String(data.get("password") || "");
    const confirmation = String(data.get("password_confirmation") || "");
    const terms = legal?.documents.find((item) => item.type === "terms" && item.status === "published");
    const privacy = legal?.documents.find((item) => item.type === "privacy" && item.status === "published");
    const legalRequired = Boolean(terms && privacy);
    if (password !== confirmation) {
      setError("Las contraseñas no coinciden.");
      setBusy(false);
      return;
    }
    try {
      const result = await api<VerificationPending>("/auth/register", {
        method: "POST",
        body: JSON.stringify({
          agency_name: data.get("agency_name"),
          industry: data.get("industry"),
          name: data.get("name"),
          whatsapp: data.get("whatsapp"),
          email: data.get("email"),
          password,
          legal_accepted: legalRequired ? data.get("legal_accepted") === "on" : false,
          terms_version: terms?.version || null,
          privacy_version: privacy?.version || null,
        }),
      });
      setPending(result);
    } catch (err) {
      setError(messageFrom(err));
      setBusy(false);
    }
  }

  return (
    <main className="access-page agency-access">
      <header className="access-topbar">
        <div className="access-brand"><BrandLogo variant="compact" /><strong>Atiende y Vende</strong></div>
        <small>Atiende y Vende — Inteligencia aplicada a las ventas</small>
      </header>
      <div className="access-layout registration-layout">
        <section className="access-intro">
          <span className="access-eyebrow">Empieza con AYV</span>
          <h1>Configura tu empresa y empieza a vender mejor.</h1>
          <p>Registra tu empresa para preparar tu espacio comercial y dar el siguiente paso: configurar tu negocio y tu primer agente.</p>
          <div className="registration-preview">
            <div><span className="preview-icon"><Building2 size={17} /></span><p><strong>Tu empresa</strong><small>Contexto comercial en un solo lugar</small></p><Check size={17} /></div>
            <div><span className="preview-icon"><Bot size={17} /></span><p><strong>Tu agente</strong><small>El siguiente paso después del registro</small></p><ArrowRight size={17} /></div>
          </div>
        </section>
        <section className="access-form-wrap">
          {pending ? <PortalEmailVerification pending={pending} onBack={() => setPending(null)} backLabel="Volver al registro" /> : <div className="access-card registration-card">
            <span className="access-card-label"><ShieldCheck size={15} /> Registro seguro</span>
            <h2>Crea tu cuenta AYV</h2>
            <p>Completa tus datos para comenzar con tu empresa.</p>
            <form onSubmit={submit} className="access-form registration-form">
              <div className="registration-grid">
                <label>Nombre de la empresa<input name="agency_name" required minLength={2} autoFocus /></label>
                <label>Rubro/industria<input name="industry" required minLength={2} /></label>
                <label>Nombre del responsable<input name="name" required minLength={2} autoComplete="name" /></label>
                <label>WhatsApp<input name="whatsapp" required type="tel" inputMode="tel" autoComplete="tel" placeholder="+51 987 654 321" /></label>
              </div>
              <label>Correo electrónico<input name="email" required type="email" autoComplete="email" /></label>
              <div className="registration-grid">
                <label>Contraseña<input name="password" required type="password" minLength={8} autoComplete="new-password" /></label>
                <label>Confirmar contraseña<input name="password_confirmation" required type="password" minLength={8} autoComplete="new-password" /></label>
              </div>
              {!legalLoaded ? <div className="legal-transition-note" role="status"><span>Consultando las versiones legales…</span></div> : legal?.documents.some((item) => item.type === "terms" && item.status === "published") && legal.documents.some((item) => item.type === "privacy" && item.status === "published") ? <label className="legal-acceptance"><input name="legal_accepted" required type="checkbox" /> <span>He leído y acepto los <Link href="/terminos" target="_blank" rel="noopener noreferrer">Términos y Condiciones</Link> y conozco la <Link href="/privacidad" target="_blank" rel="noopener noreferrer">Política de Privacidad</Link>.</span></label> : <div className="legal-transition-note" role="status"><strong>Documentos legales en transición</strong><span>Los textos están pendientes de completar y revisión legal. Puedes crear tu cuenta; no registraremos una aceptación contractual mientras no exista una versión publicada.</span></div>}
              {error && <Alert>{error}</Alert>}
              <button className="button primary full" disabled={busy || !legalLoaded}>{busy && <LoaderCircle className="spin" size={17} />}Crear mi cuenta</button>
            </form>
            <p className="registration-login">¿Ya tienes una cuenta? <Link href="/login">Iniciar sesión</Link></p>
          </div>}
        </section>
      </div>
      <LegalFooter />
    </main>
  );
}
