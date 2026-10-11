/**
 * Community fridge API (main app, /api/fridges).
 * The interceptors attach the session token and CSRF header.
 */
import { apiClient } from './client';
import type {
  FridgeChanges,
  FridgeCheck,
  FridgeDetail,
  FridgeItem,
  FridgeSummary,
  NewCheck,
  NewSpot,
  NewFridgeItem,
} from '@/types/fridge';

// Ids come from the URL bar. Only plain id characters may reach a request
// path, so a crafted link can't steer a signed-in request elsewhere ("..", "/", "?").
export const seg = (s: string): string => {
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(s)) throw new Error('Not a valid id')
  return s
}

const base = '/api/fridges';

export const fridgesApi = {
  list: async (includeEnded = false) =>
    (await apiClient.get<FridgeSummary[]>(base, { params: includeEnded ? { include_ended: 1 } : {} })).data,
  get: async (id: string) => (await apiClient.get<FridgeDetail>(`${base}/${seg(id)}`)).data,
  create: async (body: NewSpot) =>
    (await apiClient.post<FridgeDetail>(base, body)).data,
  update: async (id: string, changes: FridgeChanges) =>
    (await apiClient.patch<FridgeDetail>(`${base}/${seg(id)}`, changes)).data,
  amKeeper: async (id: string) =>
    (await apiClient.get<{ is_keeper: boolean }>(`${base}/${seg(id)}/keeper`)).data.is_keeper,
  addItems: async (id: string, items: NewFridgeItem[]) =>
    (await apiClient.post<{ items: FridgeItem[] }>(`${base}/${seg(id)}/items`, { items })).data.items,
  markGone: async (id: string, itemId: string) =>
    (await apiClient.post(`${base}/${seg(id)}/items/${seg(itemId)}/gone`)).data,
  clearItem: async (id: string, itemId: string) =>
    (await apiClient.post(`${base}/${seg(id)}/items/${seg(itemId)}/clear`)).data,
  clearing: async (id: string) => (await apiClient.get<FridgeItem[]>(`${base}/${seg(id)}/clearing`)).data,
  logCheck: async (id: string, check: NewCheck) =>
    (await apiClient.post(`${base}/${seg(id)}/checks`, check)).data,
  checks: async (id: string) => (await apiClient.get<FridgeCheck[]>(`${base}/${seg(id)}/checks`)).data,
  addWant: async (id: string, what: string) =>
    (await apiClient.post(`${base}/${seg(id)}/wants`, { what })).data,
  finishWant: async (id: string, wantId: string) =>
    (await apiClient.post(`${base}/${seg(id)}/wants/${seg(wantId)}/done`)).data,
};
