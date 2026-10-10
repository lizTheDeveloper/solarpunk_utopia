/**
 * LockScreen - full-screen overlay shown when the app auto-locks (GAP-108).
 *
 * Covers every route with an opaque, fixed-position layer so no app content
 * is visible or interactable while locked. Unlocking requires the user's PIN,
 * verified server-side by SecurityManager.unlock().
 */

import { FormEvent, useState } from 'react';
import { Lock } from 'lucide-react';
import { securityManager } from '../services/securityManager';
import { useAuth } from '../contexts/AuthContext';

export default function LockScreen() {
  const { user } = useAuth();
  const [pin, setPin] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || !pin) return;
    setBusy(true);
    setError(null);
    const unlocked = await securityManager.unlock(pin);
    if (!unlocked) {
      setError('Wrong PIN. Try again.');
      setPin('');
      setBusy(false);
    }
    // On success the lock state flips and this component unmounts.
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="App locked"
      data-testid="lock-screen"
      style={{
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        zIndex: 10000,
        overflow: 'auto',
      }}
      className="flex items-center justify-center bg-gray-900"
    >
      <div className="w-full max-w-xs mx-4 rounded-xl bg-white p-6 shadow-2xl">
        <div className="flex flex-col items-center gap-3">
          <Lock className="h-10 w-10 text-gray-700" aria-hidden="true" />
          <h1 className="text-xl font-semibold text-gray-900">
            {user ? `${user.name}, your app is locked` : 'App locked'}
          </h1>
          <p className="text-sm text-gray-600">
            Enter your PIN to continue
          </p>
        </div>

        <form onSubmit={handleSubmit} className="mt-6 space-y-4">
          <input
            type="password"
            inputMode="numeric"
            autoComplete="off"
            pattern="[0-9]*"
            maxLength={8}
            value={pin}
            onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))}
            placeholder="••••"
            aria-label="PIN"
            data-testid="lock-screen-pin-input"
            autoFocus
            className="w-full rounded-lg border border-gray-300 px-4 py-3 text-center text-2xl tracking-[0.5em] focus:border-green-600 focus:outline-none"
          />
          {error && (
            <p role="alert" className="text-sm text-red-600">
              {error}
            </p>
          )}
          <button
            type="submit"
            disabled={busy || pin.length < 4}
            className="w-full rounded-lg bg-green-700 px-4 py-3 font-medium text-white hover:bg-green-800 disabled:opacity-50"
          >
            {busy ? 'Verifying…' : 'Unlock'}
          </button>
        </form>
      </div>
    </div>
  );
}
