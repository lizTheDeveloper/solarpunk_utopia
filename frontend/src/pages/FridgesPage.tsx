/**
 * Sharing spots: community fridges, pantries and pop-up free tables.
 * Public; starting a spot needs an account and takes one short screen.
 */
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { clsx } from 'clsx';
import { toast } from 'sonner';
import { MapPin, Plus } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { useCreateFridge, useFridges } from '@/hooks/useFridges';
import { SpotShell } from '@/components/fridge/SpotShell';
import type { FridgeKind, FridgeSummary } from '@/types/fridge';
import { KINDS, kindWord, whenWords } from '@/utils/fridge';

const input =
  'mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-base focus:border-solarpunk-500 focus:ring-solarpunk-500';

function Chip({ children, tone }: { children: React.ReactNode; tone: 'amber' | 'red' | 'gray' }) {
  const tones = {
    amber: 'bg-amber-100 text-amber-900',
    red: 'bg-red-100 text-red-900',
    gray: 'bg-gray-200 text-gray-800',
  };
  return <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${tones[tone]}`}>{children}</span>;
}

function SpotCard({ spot }: { spot: FridgeSummary }) {
  return (
    <Link
      to={`/fridges/${spot.id}`}
      className="block bg-white rounded-lg border border-gray-200 p-4 hover:shadow-md transition-shadow"
    >
      <p className="text-xs font-semibold uppercase tracking-wide text-solarpunk-700">{kindWord(spot.kind)}</p>
      <h2 className="text-lg font-semibold text-gray-900">{spot.name}</h2>
      <p className="flex items-center gap-1 text-sm text-gray-600">
        <MapPin className="w-4 h-4" aria-hidden="true" /> {spot.place}
      </p>
      <p className="text-sm text-gray-700 mt-1">
        {spot.in_count} {spot.in_count === 1 ? 'thing' : 'things'} in · updated {whenWords(spot.last_update)}
      </p>
      <div className="flex flex-wrap gap-1 mt-2">
        {spot.status === 'ended' && <Chip tone="gray">Ended</Chip>}
        {spot.status === 'paused' && <Chip tone="gray">Paused</Chip>}
        {spot.status === 'closed' && <Chip tone="gray">Closed</Chip>}
        {spot.stale && spot.status !== 'ended' && <Chip tone="amber">Stale</Chip>}
        {spot.temp_warning && <Chip tone="red">Check temp</Chip>}
      </div>
    </Link>
  );
}

function StartSpotForm({ onDone }: { onDone: () => void }) {
  const create = useCreateFridge();
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [kind, setKind] = useState<FridgeKind>('fridge');
  const [place, setPlace] = useState('');
  const [hours, setHours] = useState('');
  const [ends, setEnds] = useState('');

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !place.trim()) return;
    try {
      const spot = await create.mutateAsync({
        name: name.trim(),
        kind,
        place: place.trim(),
        ...(hours.trim() ? { hours: hours.trim() } : {}),
        ...(ends ? { ends_at: new Date(ends).toISOString() } : {}),
      });
      onDone();
      navigate(`/fridges/${spot.id}`);
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      toast.error(status === 422 ? 'Check the end time: it has to be in the future.' : "Couldn't start that. Try again?");
    }
  };

  return (
    <form onSubmit={submit} className="bg-white rounded-lg border border-gray-200 p-4 space-y-3" aria-label="Start a sharing spot">
      <div className="flex flex-wrap gap-2" role="group" aria-label="Kind">
        {KINDS.map((k) => (
          <button
            key={k.value}
            type="button"
            aria-pressed={kind === k.value}
            onClick={() => setKind(k.value)}
            className={clsx(
              'px-3 py-2 rounded-lg border text-left',
              kind === k.value ? 'bg-solarpunk-600 text-white border-solarpunk-600' : 'bg-white text-gray-800 border-gray-300'
            )}
          >
            <span className="block text-sm font-medium">{k.label}</span>
            <span className={clsx('block text-xs', kind === k.value ? 'text-solarpunk-50' : 'text-gray-500')}>{k.hint}</span>
          </button>
        ))}
      </div>
      <label className="block text-sm font-medium text-gray-700">
        Name
        <input className={input} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} placeholder="Library free table" required />
      </label>
      <label className="block text-sm font-medium text-gray-700">
        Where is it?
        <input className={input} value={place} maxLength={200} onChange={(e) => setPlace(e.target.value)} placeholder="outside the library, by the bikes" required />
      </label>
      <label className="block text-sm font-medium text-gray-700">
        Hours <span className="font-normal text-gray-500">(optional)</span>
        <input className={input} value={hours} maxLength={120} onChange={(e) => setHours(e.target.value)} placeholder="weekdays 9 to 5" />
      </label>
      {kind === 'table' && (
        <label className="block text-sm font-medium text-gray-700">
          Ends <span className="font-normal text-gray-500">(optional)</span>
          <input className={input} type="datetime-local" value={ends} onChange={(e) => setEnds(e.target.value)} />
        </label>
      )}
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={create.isPending || !name.trim() || !place.trim()}
          className="flex-1 bg-solarpunk-600 text-white rounded-lg py-2.5 font-medium hover:bg-solarpunk-700 disabled:opacity-50"
        >
          Start it
        </button>
        <button type="button" onClick={onDone} className="px-4 py-2.5 rounded-lg text-gray-700 hover:bg-gray-100">
          Cancel
        </button>
      </div>
    </form>
  );
}

export function FridgesPage() {
  const { isAuthenticated } = useAuth();
  const [showEnded, setShowEnded] = useState(false);
  const { data: spots = [], isLoading, isError } = useFridges(showEnded);
  const [starting, setStarting] = useState(false);

  return (
    <SpotShell>
      <div className="max-w-2xl mx-auto space-y-4">
        <div className="flex items-center justify-between gap-2">
          <h1 className="text-2xl font-bold text-gray-900">Sharing spots</h1>
          {!starting &&
            (isAuthenticated ? (
              <button
                type="button"
                onClick={() => setStarting(true)}
                className="flex items-center gap-1 bg-solarpunk-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-solarpunk-700"
              >
                <Plus className="w-4 h-4" aria-hidden="true" /> Start a sharing spot
              </button>
            ) : (
              <Link to="/login" className="text-sm font-medium text-solarpunk-700">Sign in to start one</Link>
            ))}
        </div>
        <p className="text-gray-600 text-sm">
          Fridges, pantries and free tables. Take what you need, leave what you can. Nobody keeps track of who.
        </p>

        {starting && <StartSpotForm onDone={() => setStarting(false)} />}

        {isLoading && <p className="text-gray-600">Loading...</p>}
        {isError && <p className="text-gray-700">Couldn't load sharing spots. Try again in a moment.</p>}
        {!isLoading && !isError && spots.length === 0 && (
          <p className="text-gray-600">No sharing spots yet.</p>
        )}
        <div className="grid gap-3 sm:grid-cols-2">
          {spots.map((s) => (
            <SpotCard key={s.id} spot={s} />
          ))}
        </div>

        <label className="flex items-center gap-2 text-sm text-gray-600">
          <input type="checkbox" checked={showEnded} onChange={(e) => setShowEnded(e.target.checked)} />
          Show pop-ups that have ended
        </label>
      </div>
    </SpotShell>
  );
}

export default FridgesPage;
