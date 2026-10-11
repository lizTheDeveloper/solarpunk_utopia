import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fridgesApi } from '@/api/fridges';
import type { FridgeChanges, NewCheck, NewFridgeItem } from '@/types/fridge';

const keys = {
  all: ['fridges'] as const,
  one: (id: string) => ['fridges', id] as const,
  keeper: (id: string) => ['fridges', id, 'keeper'] as const,
  clearing: (id: string) => ['fridges', id, 'clearing'] as const,
  checks: (id: string) => ['fridges', id, 'checks'] as const,
};

export function useFridges(includeEnded = false) {
  return useQuery({
    queryKey: [...keys.all, 'list', includeEnded],
    queryFn: () => fridgesApi.list(includeEnded),
    staleTime: 30_000,
  });
}

export function useFridge(id: string) {
  return useQuery({
    queryKey: keys.one(id),
    queryFn: () => fridgesApi.get(id),
    enabled: !!id,
    staleTime: 30_000,
  });
}

export function useIsKeeper(id: string, signedIn: boolean) {
  return useQuery({
    queryKey: keys.keeper(id),
    queryFn: () => fridgesApi.amKeeper(id),
    enabled: !!id && signedIn,
  });
}

export function useClearing(id: string, enabled: boolean) {
  return useQuery({
    queryKey: keys.clearing(id),
    queryFn: () => fridgesApi.clearing(id),
    enabled: !!id && enabled,
  });
}

export function useFridgeChecks(id: string, enabled: boolean) {
  return useQuery({
    queryKey: keys.checks(id),
    queryFn: () => fridgesApi.checks(id),
    enabled: !!id && enabled,
  });
}

// Every change invalidates all fridge queries (lists, the spot, keeper lists).
function useFridgeMutation<T>(_id: string, fn: (arg: T) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.all });
    },
  });
}

export function useCreateFridge() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fridgesApi.create,
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.all }),
  });
}

export const useAddItems = (id: string) =>
  useFridgeMutation(id, (items: NewFridgeItem[]) => fridgesApi.addItems(id, items));
export const useMarkGone = (id: string) =>
  useFridgeMutation(id, (itemId: string) => fridgesApi.markGone(id, itemId));
export const useClearItem = (id: string) =>
  useFridgeMutation(id, (itemId: string) => fridgesApi.clearItem(id, itemId));
export const useLogCheck = (id: string) =>
  useFridgeMutation(id, (check: NewCheck) => fridgesApi.logCheck(id, check));
export const useUpdateFridge = (id: string) =>
  useFridgeMutation(id, (changes: FridgeChanges) => fridgesApi.update(id, changes));
export const useAddWant = (id: string) =>
  useFridgeMutation(id, (what: string) => fridgesApi.addWant(id, what));
export const useFinishWant = (id: string) =>
  useFridgeMutation(id, (wantId: string) => fridgesApi.finishWant(id, wantId));
