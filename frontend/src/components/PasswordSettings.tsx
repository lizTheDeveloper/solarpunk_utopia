/**
 * PasswordSettings - set or change your password.
 *
 * Accounts created before passwords existed have none; they set one here
 * from the session they already hold. Changing a password signs out your
 * other devices.
 */

import { FormEvent, useEffect, useState } from 'react';
import axios from 'axios';
import { Lock } from 'lucide-react';

export const PasswordSettings: React.FC = () => {
  const [passwordSet, setPasswordSet] = useState<boolean | null>(null);
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [message, setMessage] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    axios.get('/auth/password-status')
      .then((r) => setPasswordSet(Boolean(r.data.password_set)))
      .catch(() => setPasswordSet(null));
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setMessage(null);
    if (next !== confirm) {
      setMessage({ kind: 'error', text: 'New passwords do not match' });
      return;
    }
    setSaving(true);
    try {
      await axios.post('/auth/set-password',
        passwordSet ? { new_password: next, current_password: current } : { new_password: next });
      setPasswordSet(true);
      setCurrent(''); setNext(''); setConfirm('');
      setMessage({ kind: 'ok', text: passwordSet ? 'Password changed. Your other devices were signed out.' : 'Password set.' });
    } catch (err) {
      const status = axios.isAxiosError(err) ? err.response?.status : undefined;
      const detail = axios.isAxiosError(err) ? err.response?.data?.detail : undefined;
      setMessage({ kind: 'error', text: status === 401 ? 'Current password is not right.' : detail || 'Could not save. Try again.' });
    } finally {
      setSaving(false);
    }
  };

  const input = 'w-full rounded-lg border border-gray-300 px-3 py-2';
  return (
    <div className="bg-white border border-gray-200 rounded-lg p-6 mb-6">
      <h2 className="text-xl font-semibold text-gray-900 mb-2 flex items-center gap-2">
        <Lock className="h-5 w-5 text-gray-500" aria-hidden="true" />
        Password
      </h2>
      {passwordSet === false && (
        <p className="mb-4 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
          Your account has no password yet. Set one now: without it you cannot sign in on another device.
        </p>
      )}
      <form onSubmit={submit} className="space-y-3 max-w-sm">
        {passwordSet && (
          <input type="password" autoComplete="current-password" aria-label="Current password"
            placeholder="Current password" value={current} onChange={(e) => setCurrent(e.target.value)} className={input} />
        )}
        <input type="password" autoComplete="new-password" aria-label="New password"
          placeholder="New password (10+ characters)" value={next} onChange={(e) => setNext(e.target.value)} className={input} />
        <input type="password" autoComplete="new-password" aria-label="Confirm new password"
          placeholder="Confirm new password" value={confirm} onChange={(e) => setConfirm(e.target.value)} className={input} />
        <button type="submit" disabled={saving || !next}
          className="rounded-lg bg-green-700 px-4 py-2 font-medium text-white hover:bg-green-800 disabled:opacity-50">
          {saving ? 'Saving…' : passwordSet ? 'Change password' : 'Set password'}
        </button>
        {message && (
          <p role={message.kind === 'error' ? 'alert' : 'status'}
            className={`text-sm ${message.kind === 'error' ? 'text-red-600' : 'text-green-700'}`}>{message.text}</p>
        )}
      </form>
    </div>
  );
};
