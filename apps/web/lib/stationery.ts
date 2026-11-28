import { api } from "@/lib/api";
import type { StationeryAssignedClient } from "@/types";

export function assignedStationeryClients(): Promise<StationeryAssignedClient[]> {
  return api<StationeryAssignedClient[]>("/stationery/clients");
}
