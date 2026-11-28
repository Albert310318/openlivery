import type { Metadata } from "next";
import { LegalPage } from "@/components/legal-page";

export const metadata: Metadata = { title: "Términos y Condiciones — Atiende y Vende" };
export default function TermsPage() { return <LegalPage type="terms" />; }
