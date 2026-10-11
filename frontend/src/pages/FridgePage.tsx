/**
 * One sharing spot (a fridge, pantry or free table). Public: a QR sign on the
 * fridge opens this page with no account. Signed in, people add what they
 * brought and mark things taken; keepers get their tools on the same page.
 *
 * Taking something never records who took it.
 */
import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { AlertTriangle, Clock, MapPin, PauseCircle, Thermometer } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { useAddItems, useFridge, useIsKeeper, useMarkGone } from '@/hooks/useFridges';
import { SpotShell } from '@/components/fridge/SpotShell';
import { DropOffSheet } from '@/components/fridge/DropOffSheet';
import { CheckAndClear, KeeperTools } from '@/components/fridge/KeeperTools';
import type { FridgeDetail, FridgeItem, NewFridgeItem } from '@/types/fridge';
import {
  CATEGORIES,
  clockTime,
  dayAndTime,
  goodUntilWords,
  kindWord,
  tagLabel,
  whenWords,
} from '@/utils/fridge';

const UNDO_MS = 5000;

function Banner({ tone, icon: Icon, children }: { tone: 'amber' | 'red' | 'gray'; icon: typeof Clock; children: React.ReactNode }) {
  const tones = {
    amber: 'bg-amber-50 border-amber-400 text-amber-900',
    red: 'bg-red-50 border-red-400 text-red-900',
    gray: 'bg-gray-100 border-gray-400 text-gray-800',
  };
  return (
    <div role="status" className={`flex gap-2 items-start border-l-4 rounded p-3 text-sm ${tones[tone]}`}>
      <Icon className="w-4 h-4 mt-0.5 flex-shrink-0" aria-hidden="true" />
      <p>{children}</p>
    </div>
  );
}

function careStrip(f: FridgeDetail): string {
  const parts: string[] = [];
  if (f.care.last_clean) parts.push(`Cleaned ${whenWords(f.care.last_clean)}`);
  if (f.kind === 'fridge' && f.care.last_temp) {
    parts.push(`${f.care.last_temp.value}°C ${whenWords(f.care.last_temp.at)}`);
  }
  if (f.care.last_cleared_old) parts.push(`Old food cleared ${whenWords(f.care.last_cleared_old)}`);
  return parts.join(' · ');
}

function popupWords(f: FridgeDetail): string | null {
  if (!f.starts_at && !f.ends_at) return null;
  if (f.status === 'ended') return `Ended ${dayAndTime(f.ends_at!)}`;
  if (f.starts_at && f.ends_at) return `${dayAndTime(f.starts_at)} to ${dayAndTime(f.ends_at)}`;
  if (f.ends_at) return `Until ${dayAndTime(f.ends_at)}`;
  return `From ${dayAndTime(f.starts_at!)}`;
}

function ItemRow({ item, onTaken }: { item: FridgeItem; onTaken?: () => void }) {
  return (
    <li className="flex items-center justify-between gap-3 py-3">
      <div className="min-w-0">
        <p className="font-medium text-gray-900">
          <span>{item.what}</span>
          {item.amount && <span className="text-gray-500 font-normal"> · {item.amount}</span>}
        </p>
        <p className="text-sm text-gray-600">
          {item.good_until && <span>good until {goodUntilWords(item.good_until)}</span>}
          {item.tags.map((t) => (
            <span key={t} className="ml-2 inline-block px-2 py-0.5 rounded-full bg-solarpunk-50 text-solarpunk-800 text-xs">
              {tagLabel(t)}
            </span>
          ))}
        </p>
      </div>
      {onTaken && (
        <button
          type="button"
          onClick={onTaken}
          aria-label={`Taken: ${item.what}`}
          className="flex-shrink-0 px-4 py-2 rounded-lg border border-gray-300 text-sm font-medium text-gray-800 hover:bg-gray-50"
        >
          Taken
        </button>
      )}
    </li>
  );
}

export function FridgePage() {
  const { id = '' } = useParams();
  const { isAuthenticated } = useAuth();
  const { data: fridge, isLoading, isError } = useFridge(id);
  const { data: isKeeper } = useIsKeeper(id, isAuthenticated);
  const addItems = useAddItems(id);
  const markGone = useMarkGone(id);
  const [sheetOpen, setSheetOpen] = useState(false);

  // "Taken" waits a few seconds before telling the server, so Undo needs no
  // record at all. Pending ones are hidden right away and sent on leaving.
  const [pending, setPending] = useState<Set<string>>(new Set());
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const send = useRef(markGone.mutate);
  send.current = markGone.mutate;
  useEffect(() => {
    const map = timers.current;
    return () => {
      map.forEach((t, itemId) => {
        clearTimeout(t);
        send.current(itemId);
      });
      map.clear();
    };
  }, []);

  const taken = (item: FridgeItem) => {
    setPending((p) => new Set(p).add(item.id));
    const timer = setTimeout(() => {
      timers.current.delete(item.id);
      send.current(item.id, {
        onError: () => {
          toast.error("Couldn't mark that as taken.");
          setPending((p) => {
            const next = new Set(p);
            next.delete(item.id);
            return next;
          });
        },
      });
    }, UNDO_MS);
    timers.current.set(item.id, timer);
    toast(`Marked ${item.what} as taken`, {
      duration: UNDO_MS,
      action: {
        label: 'Undo',
        onClick: () => {
          clearTimeout(timers.current.get(item.id));
          timers.current.delete(item.id);
          setPending((p) => {
            const next = new Set(p);
            next.delete(item.id);
            return next;
          });
        },
      },
    });
  };

  const submitDropOff = async (items: NewFridgeItem[]) => {
    try {
      await addItems.mutateAsync(items);
      setSheetOpen(false);
      toast.success('Added. Thank you!');
    } catch (e) {
      const status = (e as { response?: { status?: number } })?.response?.status;
      toast.error(
        status === 429
          ? "That's a lot in one hour. Try again a little later."
          : status === 409
            ? "This spot isn't taking anything right now."
            : "Couldn't add that. Check the dates and try again."
      );
    }
  };

  if (isLoading) {
    return (
      <SpotShell>
        <p className="text-gray-600">Loading...</p>
      </SpotShell>
    );
  }
  if (isError || !fridge) {
    return (
      <SpotShell>
        <p className="text-gray-700">We couldn't find this sharing spot.</p>
        <Link to="/fridges" className="text-solarpunk-700 font-medium">See all sharing spots</Link>
      </SpotShell>
    );
  }

  const word = kindWord(fridge.kind);
  const isFridge = fridge.kind === 'fridge';
  const taking = fridge.status === 'open';
  const visible = fridge.items.filter((i) => !pending.has(i.id));
  const groups = CATEGORIES.map((c) => ({ ...c, items: visible.filter((i) => i.category === c.value) })).filter(
    (g) => g.items.length > 0
  );
  const care = careStrip(fridge);
  const popup = popupWords(fridge);
  const addLabel = isFridge ? 'I dropped off food' : 'I brought something';

  return (
    <SpotShell>
      <div className="max-w-2xl mx-auto space-y-5 pb-24">
        <header className="space-y-1">
          <span data-kind className="text-xs font-semibold uppercase tracking-wide text-solarpunk-700">
            {word}
          </span>
          <h1 className="text-2xl font-bold text-gray-900">{fridge.name}</h1>
          <p className="flex items-center gap-1 text-gray-700">
            <MapPin className="w-4 h-4" aria-hidden="true" /> {fridge.place}
          </p>
          {fridge.hours && (
            <p className="flex items-center gap-1 text-gray-600 text-sm">
              <Clock className="w-4 h-4" aria-hidden="true" /> {fridge.hours}
            </p>
          )}
          {popup && <p className="text-sm text-gray-600">{popup}</p>}
          {care && <p className="text-sm text-solarpunk-800">{care}</p>}
        </header>

        <div className="space-y-2">
          {fridge.status === 'ended' && (
            <Banner tone="gray" icon={Clock}>This has ended. Thanks to everyone who came.</Banner>
          )}
          {fridge.status === 'paused' && (
            <Banner tone="gray" icon={PauseCircle}>Paused for now. Please don't leave anything here.</Banner>
          )}
          {fridge.status === 'closed' && (
            <Banner tone="gray" icon={PauseCircle}>Closed. Please don't leave anything here.</Banner>
          )}
          {fridge.stale && fridge.status !== 'ended' && (
            <Banner tone="amber" icon={Clock}>
              Nobody has updated this {word.toLowerCase()} since {dayAndTime(fridge.last_update)}. What you see may be out of date.
            </Banner>
          )}
          {isFridge && fridge.temp_warning && fridge.care.last_temp && (
            <Banner tone="red" icon={Thermometer}>
              Temperature was {fridge.care.last_temp.value}°C at {clockTime(fridge.care.last_temp.at)}. Check before taking prepared food.
            </Banner>
          )}
          {isAuthenticated && fridge.needs_clearing_count > 0 && (
            <Banner tone="amber" icon={AlertTriangle}>
              {fridge.needs_clearing_count} {fridge.needs_clearing_count === 1 ? 'thing is' : 'things are'} past {fridge.needs_clearing_count === 1 ? 'its' : 'their'} date. Check and clear.
            </Banner>
          )}
        </div>

        {fridge.wants.length > 0 && (
          <section aria-labelledby="wanted">
            <h2 id="wanted" className="text-sm font-semibold text-gray-700 mb-2">Wanted</h2>
            <div className="flex flex-wrap gap-2">
              {fridge.wants.map((w) => (
                <span key={w.id} data-want className="px-3 py-1 rounded-full bg-amber-100 text-amber-900 text-sm">
                  {w.what}
                </span>
              ))}
            </div>
          </section>
        )}

        <section aria-labelledby="in-now" className="space-y-3">
          <h2 id="in-now" className="text-lg font-semibold text-gray-900">What's here now</h2>
          {groups.length === 0 && <p className="text-gray-600">Nothing listed right now.</p>}
          {groups.map((g) => (
            <section key={g.value} aria-label={g.label} className="bg-white rounded-lg border border-gray-200 px-4">
              <h3 className="pt-3 text-sm font-semibold text-gray-700">{g.label}</h3>
              <ul className="divide-y divide-gray-100">
                {g.items.map((item) => (
                  <ItemRow key={item.id} item={item} onTaken={isAuthenticated ? () => taken(item) : undefined} />
                ))}
              </ul>
            </section>
          ))}
        </section>

        {isAuthenticated && isKeeper && <KeeperTools fridge={fridge} />}
        {isAuthenticated && isKeeper === false && fridge.needs_clearing_count > 0 && (
          <CheckAndClear fridgeId={fridge.id} />
        )}

        {taking && (
          <div className="fixed bottom-0 inset-x-0 bg-white/95 border-t border-gray-200 p-3 z-40">
            <div className="max-w-2xl mx-auto">
              {isAuthenticated ? (
                <button
                  type="button"
                  onClick={() => setSheetOpen(true)}
                  className="w-full bg-solarpunk-600 text-white rounded-lg py-3 text-base font-medium hover:bg-solarpunk-700"
                >
                  {addLabel}
                </button>
              ) : (
                <Link
                  to="/login"
                  className="block text-center w-full bg-solarpunk-600 text-white rounded-lg py-3 text-base font-medium hover:bg-solarpunk-700"
                >
                  {isFridge ? 'Sign in to add food' : 'Sign in to add something'}
                </Link>
              )}
            </div>
          </div>
        )}

        {sheetOpen && (
          <DropOffSheet
            rules={fridge.rules}
            kind={fridge.kind}
            submitting={addItems.isPending}
            onSubmit={submitDropOff}
            onClose={() => setSheetOpen(false)}
          />
        )}
      </div>
    </SpotShell>
  );
}

export default FridgePage;
