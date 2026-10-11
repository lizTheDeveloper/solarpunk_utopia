/**
 * Community fridge helpers: freshness rules (mirroring the backend) and
 * plain-language time words.
 */
import type { CheckKind, FoodCategory, FridgeCategory, FridgeKind, FridgeTag } from '@/types/fridge';

/** Default and maximum good-until, in days from today, by food category. Goods have none. */
export const FRESHNESS: Record<FoodCategory, { defaultDays: number; maxDays: number }> = {
  produce: { defaultDays: 4, maxDays: 14 },
  bread: { defaultDays: 3, maxDays: 7 },
  dairy: { defaultDays: 3, maxDays: 21 },
  prepared: { defaultDays: 2, maxDays: 3 },
  packaged: { defaultDays: 14, maxDays: 365 },
  other: { defaultDays: 2, maxDays: 14 },
};

export const CATEGORIES: { value: FridgeCategory; label: string }[] = [
  { value: 'produce', label: 'Fruit & veg' },
  { value: 'bread', label: 'Bread' },
  { value: 'dairy', label: 'Dairy & eggs' },
  { value: 'prepared', label: 'Cooked meals' },
  { value: 'packaged', label: 'Packaged' },
  { value: 'other', label: 'Other food' },
  { value: 'goods', label: 'Things' },
];

export const isFood = (c: FridgeCategory): c is FoodCategory => c !== 'goods';

export const KINDS: { value: FridgeKind; label: string; hint: string }[] = [
  { value: 'fridge', label: 'Fridge', hint: 'Cold food' },
  { value: 'pantry', label: 'Pantry', hint: 'A shelf or box, no cold' },
  { value: 'table', label: 'Free table', hint: 'Pop-up table, swap or potluck' },
];

export const kindWord = (k: FridgeKind) => KINDS.find((x) => x.value === k)?.label ?? 'Fridge';

export const categoryLabel = (c: FridgeCategory) =>
  CATEGORIES.find((x) => x.value === c)?.label ?? c;

export const TAGS: { value: FridgeTag; label: string }[] = [
  { value: 'vegetarian', label: 'Vegetarian' },
  { value: 'vegan', label: 'Vegan' },
  { value: 'halal', label: 'Halal' },
  { value: 'kosher', label: 'Kosher' },
  { value: 'gluten_free', label: 'Gluten free' },
  { value: 'contains_nuts', label: 'Has nuts' },
  { value: 'contains_dairy', label: 'Has dairy' },
];

export const tagLabel = (t: FridgeTag) => TAGS.find((x) => x.value === t)?.label ?? t;

export const CHECK_KINDS: { value: CheckKind; label: string }[] = [
  { value: 'clean', label: 'Cleaned' },
  { value: 'temp', label: 'Temperature' },
  { value: 'cleared_old', label: 'Cleared old food' },
  { value: 'problem', label: 'Problem' },
];

/** Today's date (UTC, YYYY-MM-DD) - the backend counts days in UTC. */
export function todayUtc(now: Date = new Date()): string {
  return now.toISOString().slice(0, 10);
}

export function addDays(day: string, days: number): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

export function defaultGoodUntil(category: FoodCategory, today: string): string {
  return addDays(today, FRESHNESS[category].defaultDays);
}

export function maxGoodUntil(category: FoodCategory, today: string): string {
  return addDays(today, FRESHNESS[category].maxDays);
}

/** Keep a chosen date between today and the category maximum. */
export function clampGoodUntil(category: FoodCategory, day: string, today: string): string {
  if (!day) return defaultGoodUntil(category, today);
  const max = maxGoodUntil(category, today);
  if (day > max) return max;
  if (day < today) return today;
  return day;
}

/** "today", "tomorrow", "Thu", or "Oct 24" for a YYYY-MM-DD date. */
export function goodUntilWords(day: string, today: string = todayUtc()): string {
  if (day === today) return 'today';
  if (day === addDays(today, 1)) return 'tomorrow';
  const d = new Date(`${day}T00:00:00Z`);
  if (day > today && day <= addDays(today, 6)) {
    return d.toLocaleDateString('en-US', { weekday: 'short', timeZone: 'UTC' });
  }
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
}

export function clockTime(iso: string): string {
  return new Date(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
}

function sameLocalDay(a: Date, b: Date) {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

/** "just now", "20 min ago", "this morning", "yesterday", "3 days ago". */
export function whenWords(iso: string, now: Date = new Date()): string {
  const then = new Date(iso);
  const mins = Math.round((now.getTime() - then.getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  if (sameLocalDay(then, now)) {
    const h = then.getHours();
    return h < 12 ? 'this morning' : h < 17 ? 'this afternoon' : 'this evening';
  }
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (sameLocalDay(then, yesterday)) return 'yesterday';
  const days = Math.max(2, Math.round(mins / (60 * 24)));
  return `${days} days ago`;
}

/** "Thu 9:10 AM" for the stale banner. */
export function dayAndTime(iso: string): string {
  const d = new Date(iso);
  return `${d.toLocaleDateString('en-US', { weekday: 'short' })} ${clockTime(iso)}`;
}
