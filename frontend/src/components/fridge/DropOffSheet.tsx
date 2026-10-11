/**
 * "I dropped off food": a few taps per thing. Good-until is filled in from the
 * category and can be changed, but never past the category's maximum.
 * Things (goods) have no good-until.
 * Nothing here records who dropped the food off.
 */
import { useId, useState } from 'react';
import { clsx } from 'clsx';
import { Plus, X } from 'lucide-react';
import type { FridgeCategory, FridgeKind, FridgeTag, NewFridgeItem } from '@/types/fridge';
import {
  CATEGORIES,
  TAGS,
  clampGoodUntil,
  defaultGoodUntil,
  isFood,
  maxGoodUntil,
  todayUtc,
} from '@/utils/fridge';

interface Row {
  key: number;
  what: string;
  amount: string;
  category: FridgeCategory;
  tags: FridgeTag[];
  goodUntil: string; // '' for goods
}

interface DropOffSheetProps {
  rules: { accepts: string[]; refuses: string[] };
  onSubmit: (items: NewFridgeItem[]) => void | Promise<void>;
  onClose: () => void;
  submitting?: boolean;
  today?: string;
  kind?: FridgeKind;
}

const chip = (on: boolean) =>
  clsx(
    'px-3 py-1.5 rounded-full text-sm border transition-colors focus:outline-none focus:ring-2 focus:ring-solarpunk-500',
    on
      ? 'bg-solarpunk-600 text-white border-solarpunk-600'
      : 'bg-white text-gray-700 border-gray-300 hover:bg-gray-50'
  );

function RowEditor({
  row,
  today,
  kind,
  onChange,
  onRemove,
}: {
  row: Row;
  today: string;
  kind: FridgeKind;
  onChange: (r: Row) => void;
  onRemove?: () => void;
}) {
  const id = useId();
  const set = (patch: Partial<Row>) => onChange({ ...row, ...patch });

  return (
    <fieldset className="border border-gray-200 rounded-lg p-3 space-y-3">
      <div className="flex gap-2">
        <div className="flex-1">
          <label htmlFor={`${id}-what`} className="block text-sm font-medium text-gray-700">
            What is it?
          </label>
          <input
            id={`${id}-what`}
            value={row.what}
            maxLength={80}
            onChange={(e) => set({ what: e.target.value })}
            placeholder="apples, soup, rice..."
            className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-base focus:border-solarpunk-500 focus:ring-solarpunk-500"
          />
        </div>
        <div className="w-28">
          <label htmlFor={`${id}-amount`} className="block text-sm font-medium text-gray-700">
            How much
          </label>
          <input
            id={`${id}-amount`}
            value={row.amount}
            maxLength={40}
            onChange={(e) => set({ amount: e.target.value })}
            placeholder="6, a bag"
            className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-base focus:border-solarpunk-500 focus:ring-solarpunk-500"
          />
        </div>
        {onRemove && (
          <button
            type="button"
            onClick={onRemove}
            aria-label="Remove this one"
            className="self-start p-2 text-gray-400 hover:text-gray-700"
          >
            <X className="w-4 h-4" aria-hidden="true" />
          </button>
        )}
      </div>

      <div role="group" aria-label="Kind of food" className="flex flex-wrap gap-2">
        {/* A fridge is for food: no "Things" there (the server refuses them too). */}
        {CATEGORIES.filter((c) => kind !== 'fridge' || isFood(c.value)).map((c) => (
          <button
            key={c.value}
            type="button"
            aria-pressed={row.category === c.value}
            onClick={() =>
              set({ category: c.value, goodUntil: isFood(c.value) ? defaultGoodUntil(c.value, today) : '' })
            }
            className={chip(row.category === c.value)}
          >
            {c.label}
          </button>
        ))}
      </div>

      {isFood(row.category) && (
      <div>
        <label htmlFor={`${id}-until`} className="block text-sm font-medium text-gray-700">
          Good until
        </label>
        <input
          id={`${id}-until`}
          type="date"
          value={row.goodUntil}
          min={today}
          max={isFood(row.category) ? maxGoodUntil(row.category, today) : undefined}
          onChange={(e) =>
            isFood(row.category) && set({ goodUntil: clampGoodUntil(row.category, e.target.value, today) })
          }
          className="mt-1 rounded-lg border border-gray-300 px-3 py-2 text-base focus:border-solarpunk-500 focus:ring-solarpunk-500"
        />
      </div>
      )}

      <div role="group" aria-label="Good to know" className="flex flex-wrap gap-2">
        {TAGS.map((t) => {
          const on = row.tags.includes(t.value);
          return (
            <button
              key={t.value}
              type="button"
              aria-pressed={on}
              onClick={() =>
                set({ tags: on ? row.tags.filter((x) => x !== t.value) : [...row.tags, t.value] })
              }
              className={clsx(chip(on), 'text-xs')}
            >
              {t.label}
            </button>
          );
        })}
      </div>
    </fieldset>
  );
}

export function DropOffSheet({
  rules,
  onSubmit,
  onClose,
  submitting,
  today = todayUtc(),
  kind = 'fridge',
}: DropOffSheetProps) {
  const [nextKey, setNextKey] = useState(1);
  // Free tables are mostly swaps; fridges and pantries mostly food.
  const firstCategory: FridgeCategory = kind === 'table' ? 'goods' : 'produce';
  const newRow = (key: number): Row => ({
    key,
    what: '',
    amount: '',
    category: firstCategory,
    tags: [],
    goodUntil: isFood(firstCategory) ? defaultGoodUntil(firstCategory, today) : '',
  });
  const [rows, setRows] = useState<Row[]>([newRow(0)]);

  const filled = rows.filter((r) => r.what.trim());

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!filled.length) return;
    onSubmit(
      filled.map((r) => {
        const item: NewFridgeItem = { what: r.what.trim(), category: r.category, tags: r.tags };
        if (isFood(r.category)) item.good_until = clampGoodUntil(r.category, r.goodUntil, today);
        if (r.amount.trim()) item.amount = r.amount.trim();
        return item;
      })
    );
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="dropoff-title"
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/40"
    >
      <form
        onSubmit={submit}
        className="bg-white w-full sm:max-w-lg max-h-[92vh] overflow-y-auto rounded-t-2xl sm:rounded-2xl p-4 space-y-4"
      >
        <div className="flex items-center justify-between">
          <h2 id="dropoff-title" className="text-lg font-semibold text-gray-900">
            What did you bring?
          </h2>
          <button type="button" onClick={onClose} aria-label="Close" className="p-2 text-gray-500 hover:text-gray-800">
            <X className="w-5 h-5" aria-hidden="true" />
          </button>
        </div>

        {rows.map((row) => (
          <RowEditor
            key={row.key}
            row={row}
            today={today}
            kind={kind}
            onChange={(r) => setRows(rows.map((x) => (x.key === r.key ? r : x)))}
            onRemove={rows.length > 1 ? () => setRows(rows.filter((x) => x.key !== row.key)) : undefined}
          />
        ))}

        {rows.length < 20 && (
          <button
            type="button"
            onClick={() => {
              setRows([...rows, newRow(nextKey)]);
              setNextKey(nextKey + 1);
            }}
            className="flex items-center gap-1 text-solarpunk-700 font-medium text-sm"
          >
            <Plus className="w-4 h-4" aria-hidden="true" /> Add another
          </button>
        )}

        <div className="bg-gray-50 rounded-lg p-3 text-sm text-gray-700 space-y-2">
          {rules.accepts.length > 0 && (
            <div>
              <p className="font-medium text-gray-900">This fridge takes</p>
              <ul className="list-disc pl-5">
                {rules.accepts.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </div>
          )}
          {rules.refuses.length > 0 && (
            <div>
              <p className="font-medium text-gray-900">Please don't leave</p>
              <ul className="list-disc pl-5">
                {rules.refuses.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </div>
          )}
          <p className="text-solarpunk-800 font-medium">Thanks, this goes a long way.</p>
        </div>

        <button
          type="submit"
          disabled={!filled.length || submitting}
          className="w-full bg-solarpunk-600 text-white rounded-lg py-3 text-base font-medium hover:bg-solarpunk-700 disabled:opacity-50"
        >
          {submitting ? 'Adding...' : `Add to the ${kind}`}
        </button>
      </form>
    </div>
  );
}
