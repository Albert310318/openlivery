import { subscriptions } from "./dicts/subscriptions";
import { reports } from "./dicts/reports";
import { social } from "./dicts/social";
// English dictionary (source of truth), composed from per-area modules under
// ./dicts. `es.ts` mirrors this exact shape. Access with dotted paths, e.g.
// t("nav.clients"), t("clients.list.title").
import { core } from "./dicts/core";
import { home } from "./dicts/home";
import { clients } from "./dicts/clients";
import { agents } from "./dicts/agents";
import { channels } from "./dicts/channels";
import { settings } from "./dicts/settings";
import { playground } from "./dicts/playground";
import { portal } from "./dicts/portal";
import { inbox } from "./dicts/inbox";
import { tools } from "./dicts/tools";
import { leads } from "./dicts/leads";
import { orders } from "./dicts/orders";

export const en = {
  ...core.en,
  home: home.en,
  clients: clients.en,
  agents: agents.en,
  channels: channels.en,
  settings: settings.en,
  playground: playground.en,
  portal: portal.en,
  inbox: inbox.en,
  tools: tools.en,
  leads: leads.en,
  orders: orders.en,
  subscriptions: subscriptions.en,
  reports: reports.en,
  social: social.en,
};

export type Dictionary = typeof en;
