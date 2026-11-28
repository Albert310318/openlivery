"use client";

import { useCallback, useEffect, useState } from "react";
import { Ellipsis, Facebook, Instagram, Link2, RefreshCw, ShieldCheck, Unplug } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { MarketingFrame, useMarketingClient } from "@/components/marketing-context";
import type { MarketingConnection, MarketingSocialDestination } from "@/types";

const labels: Record<string, string> = { facebook: "Facebook Pages", instagram: "Instagram", tiktok: "TikTok" };
const statusLabels: Record<string, string> = { not_configured: "Requiere configuración", not_connected: "Desconectada", connecting: "Conectando", connected: "Conectada", insufficient_permissions: "Error", incompatible_account: "Error", token_expired: "Error", review_required: "Requiere configuración", disconnected: "Desconectada", error: "Error" };

function NetworkIcon({ network }: { network: string }) {
  return <span className={`network-icon ${network}`}>{network === "facebook" ? <Facebook size={20} /> : network === "instagram" ? <Instagram size={20} /> : <Link2 size={20} />}</span>;
}

function AccountAvatar({ account, network }: { account: MarketingSocialDestination; network: string }) {
  const [failed, setFailed] = useState(false);
  const initials = account.display_name.trim().split(/\s+/).slice(0, 2).map((word) => word[0]).join("").toUpperCase() || labels[network][0];
  return <span className="social-account-avatar">{account.avatar_url && !failed ? <img src={account.avatar_url} alt="" referrerPolicy="no-referrer" onError={() => setFailed(true)} /> : <span aria-hidden="true">{initials}</span>}</span>;
}

export default function MarketingNetworksPage() {
  const { client, loading, error } = useMarketingClient();
  const [networks, setNetworks] = useState<MarketingConnection[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");
  const load = useCallback(() => {
    if (!client) return Promise.resolve();
    return api<MarketingConnection[]>(`/marketing/networks?client_id=${client.id}`).then((loaded) => {
      setNetworks(loaded);
      const instagram = loaded.find((item) => item.network === "instagram");
      if (instagram?.status === "connecting" && !new URLSearchParams(window.location.search).has("oauth")) setMessage("Instagram no devolvió todavía la autorización. Puedes reanudarla sin crear una conexión duplicada.");
    }).catch((reason) => setMessage(messageFrom(reason)));
  }, [client]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const outcome = new URLSearchParams(window.location.search).get("oauth");
    if (outcome === "connected") setMessage("La cuenta fue autorizada y verificada correctamente.");
    if (outcome === "cancelled") setMessage("La autorización fue cancelada; no se guardó ninguna conexión.");
    if (outcome === "no_accounts") setMessage("No se encontró una cuenta profesional compatible con permiso para publicar.");
    if (outcome === "error") setMessage("El proveedor no pudo completar la conexión. Revisa la configuración o inténtalo otra vez.");
  }, []);

  async function connect(network: MarketingConnection) {
    if (!client || !network.configured) return;
    setBusy(network.network); setMessage("");
    try { const result = await api<{ authorization_url: string }>(`/marketing/networks/${network.network}/connect?client_id=${client.id}`, { method: "POST" }); window.location.assign(result.authorization_url); }
    catch (reason) { setMessage(messageFrom(reason)); setBusy(""); await load(); }
  }
  async function disconnect(network: MarketingConnection) {
    if (!client || !window.confirm(`¿Desconectar ${labels[network.network]}? Se cancelarán sus envíos futuros pendientes.`)) return;
    setBusy(network.network);
    try { await api(`/marketing/networks/${network.network}/disconnect?client_id=${client.id}`, { method: "POST" }); setMessage("Cuenta desconectada y envíos futuros cancelados."); await load(); }
    catch (reason) { setMessage(messageFrom(reason)); } finally { setBusy(""); }
  }
  async function verify(network: MarketingConnection) {
    if (!client) return;
    setBusy(network.network); setMessage("");
    try { await api(`/marketing/networks/${network.network}/verify?client_id=${client.id}`, { method: "POST" }); setMessage("La cuenta se verificó nuevamente con el proveedor."); await load(); }
    catch (reason) { setMessage(messageFrom(reason)); } finally { setBusy(""); }
  }
  async function selectDestination(destinationId: string, isSelected: boolean) {
    if (!client) return;
    try { await api(`/marketing/destinations/${destinationId}/selection?client_id=${client.id}`, { method: "PATCH", body: JSON.stringify({ is_selected: isSelected }) }); await load(); }
    catch (reason) { setMessage(messageFrom(reason)); }
  }

  if (loading) return <div className="page"><p>Cargando…</p></div>;
  if (error || !client) return <div className="page"><div className="alert">{error || "Empresa no disponible."}</div></div>;
  return <MarketingFrame clientId={client.id} title="Redes conectadas" description="Administra las cuentas autorizadas para esta empresa.">
    {message && <div className="alert alert-info">{message}</div>}
    <div className="social-network-grid">{networks.map((network) => {
      const connected = network.status === "connected";
      return <article className="social-network-card" key={network.network}>
        <header className="social-network-header"><NetworkIcon network={network.network} /><div><h3>{labels[network.network]}</h3><span className={`network-status status-${network.status}`}>{statusLabels[network.status] || "Error"}</span></div>
          {connected && <details className="network-action-menu"><summary aria-label={`Acciones de ${labels[network.network]}`}><Ellipsis size={18} /></summary><div><button disabled={busy === network.network} onClick={() => verify(network)}><ShieldCheck size={14} /> Verificar</button><button disabled={busy === network.network} onClick={() => connect(network)}><RefreshCw size={14} /> Reconectar</button><button className="danger-text" disabled={busy === network.network} onClick={() => disconnect(network)}><Unplug size={14} /> Desconectar</button></div></details>}
        </header>
        <div className="social-network-body">
          {!network.configured && <p className="network-help">La integración debe configurarse en el servidor antes de conectarla.</p>}
          {network.last_error && <p className="network-error">{network.last_error}</p>}
          {connected && network.destinations.map((account) => <label className="social-account" key={account.id}><input type="checkbox" checked={account.is_selected} disabled={account.status !== "connected" || !Object.values(account.capabilities).some(Boolean)} onChange={(event) => void selectDestination(account.id, event.target.checked)} /><AccountAvatar account={account} network={network.network} /><span className="social-account-copy"><strong title={account.display_name}>{account.display_name}</strong><small title={account.username || ""}>{account.username ? `@${account.username}` : "Sin usuario público"}</small></span><em>{account.account_type || "Cuenta profesional"}</em></label>)}
          {connected && !network.destinations.length && <p className="network-help">La autorización está activa, pero no devolvió cuentas publicables.</p>}
        </div>
        {!connected && <footer><button className="button secondary" disabled={!network.configured || busy === network.network} onClick={() => connect(network)}>{busy === network.network ? "Abriendo…" : network.status === "connecting" ? "Reanudar conexión" : "Conectar"}</button></footer>}
      </article>;
    })}</div>
    <div className="security-note"><ShieldCheck size={17} /> Una cuenta solo figura como conectada después de completar OAuth y validarse con su proveedor.</div>
  </MarketingFrame>;
}
