import Link from "next/link";
import { ArrowLeft, CalendarDays, FileText, ShieldCheck } from "lucide-react";

import { BrandLogo } from "@/components/brand";
import { LegalFooter } from "@/components/legal-footer";
import {
  PRIVACY_POLICY_UPDATED_AT,
  PRIVACY_POLICY_VERSION,
  privacyPolicySections,
} from "@/lib/legal/privacy-policy";

export function PrivacyPolicyPage() {
  return (
    <main className="legal-page">
      <header className="legal-topbar">
        <Link href="/" className="legal-brand" aria-label="Atiende y Vende, inicio">
          <BrandLogo variant="compact" />
          <strong>Atiende y Vende (AYY)</strong>
        </Link>
        <Link href="/" className="legal-back"><ArrowLeft size={15} /> Volver al inicio</Link>
      </header>

      <div className="legal-layout">
        <aside className="legal-index" aria-label="Índice de la política">
          <span>Contenido</span>
          {privacyPolicySections.map((section, index) => (
            <a href={`#seccion-${index + 1}`} key={section.title}>
              {section.title.replace(/^\d+\.\s*/, "")}
            </a>
          ))}
        </aside>

        <article className="legal-document">
          <div className="legal-heading">
            <span className="legal-kicker"><ShieldCheck size={15} /> Privacidad y protección de datos</span>
            <h1>Política de Privacidad</h1>
            <p>Información sobre el tratamiento de datos personales en la plataforma Atiende y Vende.</p>
            <div className="legal-meta">
              <span><FileText size={15} /> Versión {PRIVACY_POLICY_VERSION}</span>
              <span><CalendarDays size={15} /> Actualizada el {PRIVACY_POLICY_UPDATED_AT}</span>
            </div>
          </div>

          {privacyPolicySections.map((section, index) => (
            <section className="legal-section" id={`seccion-${index + 1}`} key={section.title}>
              <h2>{section.title}</h2>
              {section.paragraphs.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
              {index === 11 && <p><Link href="/eliminacion-de-datos" className="legal-inline-link">Consultar instrucciones para solicitudes y eliminación de datos</Link></p>}
              {index === 13 && <p><Link href="/cookies" className="legal-inline-link">Consultar la Política de Cookies</Link></p>}
              {index === 14 && <p><a href="mailto:manager.ayv@gmail.com" className="legal-inline-link">manager.ayv@gmail.com</a></p>}
            </section>
          ))}
        </article>
      </div>

      <LegalFooter />
    </main>
  );
}
