import type { Metadata } from "next";
import { LegalPage } from "@/components/legal-page";

export const metadata: Metadata = { title: "Eliminación de Datos — Atiende y Vende" };
export default function DataDeletionPage() { return <LegalPage type="data_deletion" />; }
