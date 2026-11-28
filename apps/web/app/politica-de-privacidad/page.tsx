import type { Metadata } from "next";

import { PrivacyPolicyPage } from "@/components/privacy-policy-page";

export const metadata: Metadata = {
  title: "Política de Privacidad | Atiende y Vende",
  description: "Conoce cómo Atiende y Vende trata y protege los datos personales utilizados en atención, pedidos, inteligencia artificial y conexiones con redes sociales.",
  alternates: { canonical: "/politica-de-privacidad" },
};

export default function PublicPrivacyPolicyPage() {
  return <PrivacyPolicyPage />;
}
