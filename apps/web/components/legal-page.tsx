"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { AlertTriangle, ArrowLeft, CalendarDays, FileText } from "lucide-react";
import { api } from "@/lib/api";
import { BrandLogo } from "@/components/brand";
import { LegalFooter } from "@/components/legal-footer";

export type LegalDocumentType = "privacy" | "terms" | "data_deletion" | "cookies";
type Section = { title: string; paragraphs: string[] };
export type LegalDocument = {
  type: LegalDocumentType;
  version: string;
  status: "draft" | "pending_review" | "published";
  effective_at: string | null;
  updated_at: string;
  content: { title: string; summary: string; sections: Section[] };
};
export type PublicLegal = {
  operator: { trade_name: string; legal_name: string | null; tax_id: string | null; address: string | null; privacy_email: string | null; support_email: string | null };
  review_status: "pending" | "reviewed";
  pending_requirements: string[];
  documents: LegalDocument[];
};

const labels = { draft: "En preparación legal", pending_review: "En revisión jurídica", published: "Publicado" };

export function LegalPage({ type }: { type: LegalDocumentType }) {
  const [data, setData] = useState<PublicLegal | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    api<PublicLegal>("/legal/public").then(setData).catch(() => setFailed(true));
  }, []);

  const document = data?.documents.find((item) => item.type === type);
  const date = document?.effective_at || document?.updated_at;

  return (
    <main className="legal-page">
      <header className="legal-topbar">
        <Link href="/" className="legal-brand" aria-label="Atiende y Vende, inicio"><BrandLogo variant="compact" /><strong>Atiende y Vende (AYY)</strong></Link>
        <Link href="/" className="legal-back"><ArrowLeft size={15} /> Volver al inicio</Link>
      </header>
      <div className="legal-layout">
        {!document || !data ? (
          <section className="legal-loading" aria-live="polite">
            <FileText size={30} />
            <h1>{failed ? "Documento temporalmente no disponible" : "Cargando documento legal…"}</h1>
            <p>{failed ? "No se pudo consultar la configuración legal local. Inténtalo nuevamente." : "Consultando la versión y estado vigentes."}</p>
          </section>
        ) : <>
          <aside className="legal-index" aria-label="Índice del documento">
            <span>Contenido</span>
            {document.content.sections.map((section, index) => <a href={`#seccion-${index + 1}`} key={section.title}>{section.title.replace(/^\d+\.\s*/, "")}</a>)}
          </aside>
          <article className="legal-document">
            <div className="legal-heading">
              <span className="legal-kicker">Información legal · AYY</span>
              <h1>{document.content.title}</h1>
              <p>{document.content.summary}</p>
              <div className="legal-meta">
                <span><FileText size={15} /> Versión {document.version}</span>
                <span><CalendarDays size={15} /> {date ? new Date(date).toLocaleDateString("es-PE", { dateStyle: "long" }) : "Sin fecha de vigencia"}</span>
                <span className={`legal-status ${document.status}`}>{labels[document.status]}</span>
              </div>
            </div>
            {(document.status !== "published" || data.pending_requirements.length > 0) && <div className="legal-warning compact" role="status"><AlertTriangle size={17} /><div><strong>Documento en preparación legal</strong><p>No es una versión final: la identificación obligatoria del responsable o la revisión jurídica siguen pendientes.</p></div></div>}
            {(data.operator.legal_name || data.operator.tax_id || data.operator.address || data.operator.privacy_email || data.operator.support_email) && <section className="operator-card">
              <h2>Identificación pública del operador</h2>
              <dl>
                <div><dt>Marca comercial</dt><dd>{data.operator.trade_name}</dd></div>
                {data.operator.legal_name && <div><dt>Razón social / nombre legal</dt><dd>{data.operator.legal_name}</dd></div>}
                {data.operator.tax_id && <div><dt>RUC / identificación aplicable</dt><dd>{data.operator.tax_id}</dd></div>}
                {data.operator.address && <div><dt>Domicilio legal o comercial</dt><dd>{data.operator.address}</dd></div>}
                {data.operator.privacy_email && <div><dt>Privacidad</dt><dd><a href={`mailto:${data.operator.privacy_email}`}>{data.operator.privacy_email}</a></dd></div>}
                {data.operator.support_email && <div><dt>Soporte</dt><dd><a href={`mailto:${data.operator.support_email}`}>{data.operator.support_email}</a></dd></div>}
              </dl>
            </section>}
            {document.content.sections.map((section, index) => <section className="legal-section" id={`seccion-${index + 1}`} key={section.title}><h2>{section.title}</h2>{section.paragraphs.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}</section>)}
          </article>
        </>}
      </div>
      <LegalFooter />
    </main>
  );
}
