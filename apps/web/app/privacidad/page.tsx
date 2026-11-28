import type { Metadata } from "next";
import { LegalPage } from "@/components/legal-page";

export const metadata: Metadata = { title: "Política de Privacidad — Atiende y Vende" };
export default function PrivacyPage() { return <LegalPage type="privacy" />; }
