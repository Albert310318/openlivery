"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { CalendarDays, Image, LayoutDashboard, LibraryBig, Link2, Megaphone, Palette, Plus, Tag } from "lucide-react";
import { api } from "@/lib/api";
import { currentClient } from "@/lib/clients";
import type { Client, MarketingBrandKit, MarketingProduct, MarketingPromotion, User } from "@/types";

export function useMarketingClient() {
  const params = useSearchParams();
  const requested = params.get("client_id");
  const [user, setUser] = useState<User | null>(null);
  const [client, setClient] = useState<Client | null>(null);
  const [clients, setClients] = useState<Client[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    setLoading(true);
    api<User>("/auth/me").then(async (me) => {
      setUser(me);
      if (me.is_vendiq_admin) {
        const available = await api<Client[]>("/clients");
        setClients(available);
        setClient(available.find((item) => item.id === requested) || available[0] || null);
      } else {
        setClient(await currentClient());
      }
    }).catch((reason) => setError(reason instanceof Error ? reason.message : "No se pudo cargar Marketing")).finally(() => setLoading(false));
  }, [requested]);

  return { user, client, clients, loading, error };
}

export function marketingHref(path: string, clientId?: string | null) {
  return clientId ? `${path}?client_id=${encodeURIComponent(clientId)}` : path;
}

const links = [
  ["/marketing", "Dashboard", LayoutDashboard],
  ["/marketing/create", "Crear publicación", Plus],
  ["/marketing/publications", "Publicaciones", LibraryBig],
  ["/marketing/promotions", "Promociones", Tag],
  ["/marketing/library", "Biblioteca", Image],
  ["/marketing/brand", "Kit de marca", Palette],
  ["/marketing/calendar", "Calendario", CalendarDays],
  ["/marketing/networks", "Redes conectadas", Link2],
] as const;

export function MarketingNav({ clientId }: { clientId?: string | null }) {
  const pathname = usePathname();
  return <nav className="marketing-nav" aria-label="Marketing"><div className="marketing-nav-title"><Megaphone size={16} /> Marketing</div>{links.map(([href, label, Icon]) => <Link key={href} href={marketingHref(href, clientId)} className={pathname === href ? "active" : ""}><Icon size={16} /> {label}</Link>)}</nav>;
}

export function MarketingFrame({ children, clientId, title, description, action }: { children: ReactNode; clientId?: string | null; title: string; description: string; action?: ReactNode }) {
  return <div className="page marketing-page"><MarketingNav clientId={clientId} /><header className="page-head"><div><span className="eyebrow">MARKETING</span><h1>{title}</h1><p>{description}</p></div>{action}</header>{children}</div>;
}

export function ClientPicker({ clients, value, onChange }: { clients: Client[]; value: string; onChange: (value: string) => void }) {
  if (clients.length < 2) return null;
  return <label className="marketing-client-picker">Empresa<select value={value} onChange={(event) => onChange(event.target.value)}>{clients.map((client) => <option key={client.id} value={client.id}>{client.name}</option>)}</select></label>;
}

export const statusLabels: Record<string, string> = { draft: "Borrador", pending_approval: "Esperando aprobación", approved: "Aprobada", scheduled: "Programada", published: "Publicada", failed: "Error" };
export const interventionLabels: Record<string, string> = { original: "Mantener producto original", improved: "Mejorar fotografía", ai_creative: "Creativo con IA" };

function priceLabel(value: number | string | null | undefined) {
  return value === null || value === undefined || value === "" ? "" : `S/ ${Number(value).toFixed(2)}`;
}

function hashtag(value: string) {
  return value.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-zA-Z0-9 ]/g, "").split(/\s+/).filter(Boolean).map((word) => word[0].toUpperCase() + word.slice(1)).join("");
}

export function buildMarketingProposal(clientName: string, promotion: MarketingPromotion | null, product: MarketingProduct | null, kit: MarketingBrandKit | null) {
  const title = promotion?.title?.trim() || product?.name?.trim() || "";
  const parts: string[] = [];
  if (promotion?.description?.trim()) parts.push(promotion.description.trim());
  if (product?.name?.trim() && product.name.trim() !== title) parts.push(`Producto: ${product.name.trim()}`);
  if (promotion?.price_promotional !== null && promotion?.price_promotional !== undefined) parts.push(`Precio promocional: ${priceLabel(promotion.price_promotional)}`);
  else if (promotion?.price_normal !== null && promotion?.price_normal !== undefined) parts.push(`Precio: ${priceLabel(promotion.price_normal)}`);
  else if (product) parts.push(`Precio: ${priceLabel(product.price)}`);
  if (promotion?.terms?.trim()) parts.push(`Condiciones: ${promotion.terms.trim()}`);
  const values = [clientName, promotion?.title || "", product?.name || ""].map(hashtag).filter(Boolean);
  const hashtags = [...new Set(values)].slice(0, 5).map((value) => `#${value}`).join(" ");
  const cta = promotion?.cta?.trim() || kit?.default_cta?.trim() || (kit?.whatsapp?.trim() ? "Escríbenos por WhatsApp" : "");
  return { internal_title: title, copy: parts.join("\n"), cta, hashtags };
}
