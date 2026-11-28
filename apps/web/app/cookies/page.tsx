import type { Metadata } from "next";
import { LegalPage } from "@/components/legal-page";

export const metadata: Metadata = { title: "Política de Cookies — Atiende y Vende" };
export default function CookiesPage() { return <LegalPage type="cookies" />; }
