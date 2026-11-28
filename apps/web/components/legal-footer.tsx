import Link from "next/link";

const links = [
  ["Política de Privacidad", "/politica-de-privacidad"],
  ["Términos", "/terminos"],
  ["Eliminación de datos", "/eliminacion-de-datos"],
  ["Cookies", "/cookies"],
] as const;

export function LegalFooter({ compact = false }: { compact?: boolean }) {
  return (
    <footer className={`legal-footer${compact ? " compact" : ""}`}>
      <nav aria-label="Información legal">
        {links.map(([label, href]) => <Link href={href} key={href}>{label}</Link>)}
      </nav>
      <small>© {new Date().getFullYear()} Atiende y Vende. Todos los derechos reservados.</small>
    </footer>
  );
}
