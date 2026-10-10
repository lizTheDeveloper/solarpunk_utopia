/**
 * PinSettings - set or change the device PIN (GAP-108).
 *
 * The PIN is what unlocks the app after the 120s inactivity auto-lock, so
 * it is verified and stored server-side (salted hash, never plaintext).
 * Until a PIN is set, the app does not auto-lock (locking a user with no
 * PIN would lock them out with no recovery path).
 */

import { FormEvent, useEffect, useState } from 'react';
import axios from 'axios';
import { KeyRound } from 'lucide-react';
import { securityManager } from '../services/securityManager';

export const PinSettings: React.FC = () => {
  const [pinSet, setPinSet] = useState<boolean | null>(null);
  const [currentPin, setCurrentPin] = useState('');
  const [pin, setPin] = useState('');
  const [confirmPin, setConfirmPin] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    securityManager
      .fetchPinStatus()
      .then((configured) => {
        if (!cancelled) setPinSet(configured);
      })
      .catch(() => {
        if (!cancelled) setPinSet(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!/^\d{4,8}$/.test(pin)) {
      setError('PIN must be 4 to 8 digits');
      return;
    }
    if (pin !== confirmPin) {
      setError('PINs do not match');
      return;
    }

    if (pinSet && !currentPin) {
      setError('Enter your current PIN to change it');
      return;
    }

    setSaving(true);
    try {
      const response = await axios.post(
        '/auth/set-pin',
        pinSet ? { pin, current_pin: currentPin } : { pin }
      );
      if (response.status === 200) {
        setPinSet(true);
        securityManager.setPinConfigured(true);
        setCurrentPin('');
        setPin('');
        setConfirmPin('');
      } else {
        setError('Could not save your PIN. Try again.');
      }
    } catch (err) {
      const status = axios.isAxiosError(err) ? err.response?.status : undefined;
      if (status === 401) {
        setError('Current PIN is incorrect. Too many wrong PINs will sign you out.');
      } else if (status === 422) {
        setError('PIN must be 4 to 8 digits');
      } else {
        setError('Could not save your PIN. Try again.');
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="bg-white border border-gray-200 rounded-lg p-6 mb-6">
      <h2 className="text-xl font-semibold text-gray-900 mb-2 flex items-center gap-2">
        <KeyRound className="h-5 w-5 text-gray-500" aria-hidden="true" />
        Device PIN
      </h2>
      <p className="text-sm text-gray-600 mb-4">
        The app locks itself after 2 minutes of inactivity. Your PIN is what
        unlocks it and is required for sensitive actions like sending messages.
      </p>

      {pinSet === true && (
        <p className="mb-4 rounded-md bg-green-50 px-3 py-2 text-sm text-green-800">
          A PIN is set. Auto-lock is enabled.
        </p>
      )}
      {pinSet === false && (
        <p className="mb-4 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
          No PIN set — the app will not auto-lock until you choose one.
        </p>
      )}

      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="flex flex-col gap-3 sm:flex-row">
          {pinSet && (
            <input
              type="password"
              inputMode="numeric"
              autoComplete="off"
              maxLength={8}
              value={currentPin}
              onChange={(e) => setCurrentPin(e.target.value.replace(/\D/g, ''))}
              placeholder="Current PIN"
              aria-label="Current PIN"
              className="w-full rounded-lg border border-gray-300 px-3 py-2 sm:w-32"
            />
          )}
          <input
            type="password"
            inputMode="numeric"
            autoComplete="off"
            maxLength={8}
            value={pin}
            onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))}
            placeholder={pinSet ? 'New PIN' : 'Choose a PIN'}
            aria-label="New PIN"
            className="w-full rounded-lg border border-gray-300 px-3 py-2 sm:w-32"
          />
          <input
            type="password"
            inputMode="numeric"
            autoComplete="off"
            maxLength={8}
            value={confirmPin}
            onChange={(e) => setConfirmPin(e.target.value.replace(/\D/g, ''))}
            placeholder="Confirm PIN"
            aria-label="Confirm PIN"
            className="w-full rounded-lg border border-gray-300 px-3 py-2 sm:w-32"
          />
          <button
            type="submit"
            disabled={saving || pin.length === 0}
            className="rounded-lg bg-green-700 px-4 py-2 font-medium text-white hover:bg-green-800 disabled:opacity-50"
          >
            {saving ? 'Saving…' : pinSet ? 'Change PIN' : 'Set PIN'}
          </button>
        </div>
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
      </form>
    </div>
  );
};
