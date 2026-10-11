/**
 * Keeper tools, shown only to a spot's keepers: house rules and hours, pause,
 * wants, the "check and clear" list, and logging care.
 */
import { useState } from 'react';
import { clsx } from 'clsx';
import { toast } from 'sonner';
import type { CheckKind, FridgeDetail } from '@/types/fridge';
import {
  useAddWant,
  useClearItem,
  useClearing,
  useFinishWant,
  useFridgeChecks,
  useLogCheck,
  useUpdateFridge,
} from '@/hooks/useFridges';
import { CHECK_KINDS, categoryLabel, goodUntilWords, whenWords } from '@/utils/fridge';

const box = 'bg-white rounded-lg border border-gray-200 p-4 space-y-3';
const input =
  'w-full rounded-lg border border-gray-300 px-3 py-2 text-base focus:border-solarpunk-500 focus:ring-solarpunk-500';
const smallBtn =
  'px-3 py-1.5 rounded-lg text-sm font-medium bg-solarpunk-600 text-white hover:bg-solarpunk-700 disabled:opacity-50';
const lines = (s: string) => s.split('\n').map((x) => x.trim()).filter(Boolean);

function RulesEditor({ fridge }: { fridge: FridgeDetail }) {
  const update = useUpdateFridge(fridge.id);
  const [hours, setHours] = useState(fridge.hours ?? '');
  const [accepts, setAccepts] = useState(fridge.rules.accepts.join('\n'));
  const [refuses, setRefuses] = useState(fridge.rules.refuses.join('\n'));
  const paused = fridge.status === 'paused';

  const save = async () => {
    try {
      await update.mutateAsync({ hours: hours.trim() || null, accepts: lines(accepts), refuses: lines(refuses) });
      toast.success('Saved');
    } catch {
      toast.error("Couldn't save that. Try again?");
    }
  };

  const togglePause = async () => {
    try {
      await update.mutateAsync({ status: paused ? 'open' : 'paused' });
    } catch {
      toast.error("Couldn't change that. Try again?");
    }
  };

  return (
    <section className={box} aria-labelledby="keeper-rules">
      <div className="flex items-center justify-between">
        <h3 id="keeper-rules" className="font-semibold text-gray-900">Rules and hours</h3>
        {fridge.status !== 'ended' && fridge.status !== 'closed' && (
          <button type="button" onClick={togglePause} className="text-sm font-medium text-solarpunk-700">
            {paused ? 'Open it again' : 'Pause'}
          </button>
        )}
      </div>
      <label className="block text-sm text-gray-700">
        Hours
        <input className={input} value={hours} maxLength={120} onChange={(e) => setHours(e.target.value)} />
      </label>
      <label className="block text-sm text-gray-700">
        Takes (one per line)
        <textarea className={input} rows={3} value={accepts} onChange={(e) => setAccepts(e.target.value)} />
      </label>
      <label className="block text-sm text-gray-700">
        Please don't leave (one per line)
        <textarea className={input} rows={3} value={refuses} onChange={(e) => setRefuses(e.target.value)} />
      </label>
      <button type="button" className={smallBtn} onClick={save} disabled={update.isPending}>
        Save
      </button>
    </section>
  );
}

function WantsEditor({ fridge }: { fridge: FridgeDetail }) {
  const add = useAddWant(fridge.id);
  const finish = useFinishWant(fridge.id);
  const [what, setWhat] = useState('');

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!what.trim()) return;
    try {
      await add.mutateAsync(what.trim());
      setWhat('');
    } catch {
      toast.error("Couldn't add that. Try again?");
    }
  };

  return (
    <section className={box} aria-labelledby="keeper-wants">
      <h3 id="keeper-wants" className="font-semibold text-gray-900">Wanted</h3>
      {fridge.wants.length === 0 && <p className="text-sm text-gray-500">Nothing on the list.</p>}
      <ul className="space-y-2">
        {fridge.wants.map((w) => (
          <li key={w.id} className="flex items-center justify-between text-sm">
            <span>{w.what}</span>
            <button type="button" onClick={() => finish.mutate(w.id)} className="text-solarpunk-700 font-medium">
              Got it
            </button>
          </li>
        ))}
      </ul>
      <form onSubmit={submit} className="flex gap-2">
        <input
          className={input}
          value={what}
          maxLength={80}
          onChange={(e) => setWhat(e.target.value)}
          placeholder="What are you short on?"
          aria-label="Add something wanted"
        />
        <button type="submit" className={smallBtn} disabled={add.isPending}>Add</button>
      </form>
    </section>
  );
}

/**
 * Items past their date. Keepers see it among their tools; signed-in
 * neighbours see it too, since anyone may clear old food. The server only
 * returns expired items here, and refuses non-keepers clearing anything else.
 */
export function CheckAndClear({ fridgeId }: { fridgeId: string }) {
  const { data: items = [] } = useClearing(fridgeId, true);
  const clear = useClearItem(fridgeId);
  return (
    <section className={box} aria-labelledby="keeper-clear">
      <h3 id="keeper-clear" className="font-semibold text-gray-900">Check and clear</h3>
      {items.length === 0 ? (
        <p className="text-sm text-gray-500">Nothing past its date.</p>
      ) : (
        <ul className="divide-y divide-gray-100">
          {items.map((item) => (
            <li key={item.id} className="flex items-center justify-between py-2 text-sm">
              <span>
                {item.what}
                <span className="text-gray-500">
                  {' '}· {categoryLabel(item.category)}
                  {item.good_until && <> · was good until {goodUntilWords(item.good_until)}</>}
                </span>
              </span>
              <button type="button" onClick={() => clear.mutate(item.id)} className={smallBtn}>
                Clear
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function LogCheck({ fridge }: { fridge: FridgeDetail }) {
  const log = useLogCheck(fridge.id);
  const { data: recent = [] } = useFridgeChecks(fridge.id, true);
  const kinds = CHECK_KINDS.filter((k) => k.value !== 'temp' || fridge.kind === 'fridge');
  const [kind, setKind] = useState<CheckKind>('clean');
  const [temp, setTemp] = useState('');
  const [note, setNote] = useState('');
  const [anonymous, setAnonymous] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const temp_c = kind === 'temp' ? Number(temp.replace(',', '.')) : undefined;
    if (kind === 'temp' && (temp.trim() === '' || Number.isNaN(temp_c))) {
      toast.error('Add the temperature');
      return;
    }
    try {
      await log.mutateAsync({ kind, temp_c, note: note.trim() || undefined, anonymous });
      setTemp('');
      setNote('');
      toast.success('Thanks for looking after it');
    } catch {
      toast.error("Couldn't log that. Try again?");
    }
  };

  return (
    <section className={box} aria-labelledby="keeper-log">
      <h3 id="keeper-log" className="font-semibold text-gray-900">Log a check</h3>
      <form onSubmit={submit} className="space-y-3">
        <div className="flex flex-wrap gap-2" role="group" aria-label="What did you do?">
          {kinds.map((k) => (
            <button
              key={k.value}
              type="button"
              aria-pressed={kind === k.value}
              onClick={() => setKind(k.value)}
              className={clsx(
                'px-3 py-1.5 rounded-full text-sm border',
                kind === k.value
                  ? 'bg-solarpunk-600 text-white border-solarpunk-600'
                  : 'bg-white text-gray-700 border-gray-300'
              )}
            >
              {k.label}
            </button>
          ))}
        </div>
        {kind === 'temp' && (
          <label className="block text-sm text-gray-700">
            Temperature (°C)
            <input
              className={input}
              inputMode="decimal"
              value={temp}
              onChange={(e) => setTemp(e.target.value)}
              placeholder="3"
            />
          </label>
        )}
        <label className="block text-sm text-gray-700">
          Note (optional)
          <input className={input} value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} />
        </label>
        <label className="flex items-center gap-2 text-sm text-gray-700">
          <input type="checkbox" checked={anonymous} onChange={(e) => setAnonymous(e.target.checked)} />
          Don't show my name
        </label>
        <button type="submit" className={smallBtn} disabled={log.isPending}>Log it</button>
      </form>
      {recent.length > 0 && (
        <ul className="text-sm text-gray-600 space-y-1 pt-2 border-t border-gray-100">
          {recent.slice(0, 5).map((c) => (
            <li key={c.id}>
              {CHECK_KINDS.find((k) => k.value === c.kind)?.label}
              {c.temp_c !== null && ` ${c.temp_c}°C`} · {c.by} · {whenWords(c.at)}
              {c.note && ` · ${c.note}`}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function KeeperTools({ fridge }: { fridge: FridgeDetail }) {
  return (
    <div className="space-y-4">
      <h2 className="text-lg font-semibold text-gray-900">Keeper tools</h2>
      <CheckAndClear fridgeId={fridge.id} />
      <LogCheck fridge={fridge} />
      <WantsEditor fridge={fridge} />
      <RulesEditor fridge={fridge} />
    </div>
  );
}
