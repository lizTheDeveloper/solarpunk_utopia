/**
 * Community fridge / sharing spot types.
 * A spot has a kind: fridge, pantry (no cold) or table (pop-up free table). The public views carry no user ids or names.
 */

export type FoodCategory = 'produce' | 'bread' | 'dairy' | 'prepared' | 'packaged' | 'other';
/** goods = things, clothes, books, tools: no good-until, never expire */
export type FridgeCategory = FoodCategory | 'goods';
export type FridgeKind = 'fridge' | 'pantry' | 'table';
export type FridgeTag =
  | 'vegetarian'
  | 'vegan'
  | 'halal'
  | 'kosher'
  | 'gluten_free'
  | 'contains_nuts'
  | 'contains_dairy';
export type FridgeStatus = 'open' | 'paused' | 'closed';
/** What the server reports: 'ended' is derived from ends_at. */
export type FridgeShownStatus = FridgeStatus | 'ended';
export type CheckKind = 'clean' | 'temp' | 'cleared_old' | 'problem';

export interface FridgeSummary {
  id: string;
  name: string;
  kind: FridgeKind;
  place: string;
  hours: string | null;
  starts_at: string | null;
  ends_at: string | null;
  status: FridgeShownStatus;
  in_count: number;
  last_update: string;
  stale: boolean;
  temp_warning: boolean;
}

export interface FridgeItem {
  id: string;
  what: string;
  amount: string | null;
  category: FridgeCategory;
  tags: FridgeTag[];
  good_until: string | null; // YYYY-MM-DD; null for goods
  added_at: string;
}

export interface FridgeWant {
  id: string;
  what: string;
  added_at: string;
}

export interface FridgeDetail extends FridgeSummary {
  created_at: string;
  rules: { accepts: string[]; refuses: string[] };
  items: FridgeItem[];
  wants: FridgeWant[];
  care: {
    last_clean: string | null;
    last_temp: { value: number; at: string } | null;
    last_cleared_old: string | null;
  };
  needs_clearing_count: number;
}

export interface NewFridgeItem {
  what: string;
  amount?: string;
  category: FridgeCategory;
  tags: FridgeTag[];
  good_until?: string;
}

export interface NewSpot {
  name: string;
  kind: FridgeKind;
  place: string;
  hours?: string;
  starts_at?: string;
  ends_at?: string;
}

export interface NewCheck {
  kind: CheckKind;
  temp_c?: number;
  note?: string;
  anonymous?: boolean;
}

export interface FridgeCheck {
  id: string;
  kind: CheckKind;
  temp_c: number | null;
  note: string | null;
  at: string;
  by: string;
}

export interface FridgeChanges {
  name?: string;
  place?: string;
  hours?: string | null;
  starts_at?: string | null;
  ends_at?: string | null;
  accepts?: string[];
  refuses?: string[];
  status?: FridgeStatus;
}
