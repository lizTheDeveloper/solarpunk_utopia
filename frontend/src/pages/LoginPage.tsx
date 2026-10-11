/**
 * Login Page - sign in with your name and password, or create an account.
 */

import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';

type Mode = 'signin' | 'create';

export default function LoginPage() {
  const [mode, setMode] = useState<Mode>('signin');
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const { login, register } = useAuth();
  const navigate = useNavigate();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');

    if (!name.trim() || !password) {
      setError('Please enter your name and password');
      return;
    }
    if (mode === 'create' && password !== confirm) {
      setError('Passwords do not match');
      return;
    }

    setLoading(true);
    try {
      if (mode === 'create') {
        await register(name.trim(), password);
      } else {
        await login(name.trim(), password);
      }
      navigate('/');
    } catch (err: any) {
      const status = err.response?.status;
      if (mode === 'signin' && status === 401) {
        setError(
          'Name or password is not right. After several tries, sign-in pauses for a few minutes. ' +
          'If your account is from before passwords, sign in on a device where you are still signed in and set one under Profile.'
        );
      } else if (mode === 'create' && status === 409) {
        setError('That name is already taken. Choose another, or sign in.');
      } else {
        setError(err.response?.data?.detail || 'Something went wrong. Please try again.');
      }
    } finally {
      setLoading(false);
    }
  };

  const inputClass =
    'w-full px-4 py-3 border border-gray-300 rounded-lg focus:ring-2 focus:ring-green-500 focus:border-transparent';

  return (
    <div className="min-h-screen bg-gradient-to-br from-green-50 to-blue-50 flex items-center justify-center p-4">
      <div className="max-w-md w-full bg-white rounded-2xl shadow-xl p-6 sm:p-8">
        <div className="text-center mb-6 sm:mb-8">
          <h1 className="text-2xl sm:text-3xl font-bold text-gray-900 mb-2">Solarpunk Commune</h1>
          <p className="text-sm sm:text-base text-gray-600">
            {mode === 'signin' ? 'Welcome back' : 'Join the community'}
          </p>
        </div>

        <div className="flex mb-6 rounded-lg bg-gray-100 p-1" role="tablist">
          {(['signin', 'create'] as Mode[]).map((m) => (
            <button
              key={m}
              type="button"
              role="tab"
              aria-selected={mode === m}
              onClick={() => { setMode(m); setError(''); }}
              className={`flex-1 rounded-md py-2 text-sm font-medium ${mode === m ? 'bg-white shadow text-gray-900' : 'text-gray-600'}`}
            >
              {m === 'signin' ? 'Sign in' : 'Create account'}
            </button>
          ))}
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="name" className="block text-sm font-medium text-gray-700 mb-2">Your name</label>
            <input id="name" type="text" autoComplete="username" value={name}
              onChange={(e) => setName(e.target.value)} className={inputClass} disabled={loading} autoFocus />
          </div>
          <div>
            <label htmlFor="password" className="block text-sm font-medium text-gray-700 mb-2">Password</label>
            <input id="password" type="password"
              autoComplete={mode === 'create' ? 'new-password' : 'current-password'}
              value={password} onChange={(e) => setPassword(e.target.value)} className={inputClass} disabled={loading} />
            {mode === 'create' && (
              <p className="mt-1 text-sm text-gray-500">At least 10 characters. A few words together works well.</p>
            )}
          </div>
          {mode === 'create' && (
            <div>
              <label htmlFor="confirm" className="block text-sm font-medium text-gray-700 mb-2">Confirm password</label>
              <input id="confirm" type="password" autoComplete="new-password" value={confirm}
                onChange={(e) => setConfirm(e.target.value)} className={inputClass} disabled={loading} />
            </div>
          )}

          {error && (
            <div role="alert" className="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg">{error}</div>
          )}

          <button type="submit" disabled={loading || !name.trim() || !password}
            className="w-full bg-green-600 hover:bg-green-700 disabled:bg-gray-300 disabled:cursor-not-allowed text-white font-semibold py-3 px-4 rounded-lg transition-colors">
            {loading ? 'One moment…' : mode === 'signin' ? 'Sign in' : 'Create account'}
          </button>
        </form>
      </div>
    </div>
  );
}
