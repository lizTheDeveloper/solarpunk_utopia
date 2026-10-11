/**
 * AuthContext acceptance: a failed /auth/me must not log the person out
 * unless the failure is a real 401.
 *
 * - /auth/me -> 401            : session expired, storage cleared
 * - /auth/me -> network error  : session kept, storage untouched
 */

import { render, screen, waitFor, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('axios', () => ({
  default: { get: vi.fn(), post: vi.fn() },
}));

import axios from 'axios';
import { AuthProvider, useAuth } from '../AuthContext';

const mockedGet = axios.get as unknown as ReturnType<typeof vi.fn>;

const USER = {
  id: 'user:ada',
  name: 'ada',
  email: null,
  created_at: new Date().toISOString(),
  last_login: null,
  settings: {},
};

function AuthProbe() {
  const { user, token, isAuthenticated, loading } = useAuth();
  return (
    <div>
      <span data-testid="loading">{String(loading)}</span>
      <span data-testid="user-name">{user?.name ?? 'none'}</span>
      <span data-testid="is-authed">{String(isAuthenticated)}</span>
      <span data-testid="token">{token ?? 'none'}</span>
    </div>
  );
}

function seedStoredSession() {
  localStorage.setItem('solarpunk_auth_token', 'stored-token');
  localStorage.setItem('solarpunk_auth_user', JSON.stringify(USER));
}

async function renderProvider() {
  const view = render(
    <MemoryRouter>
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    </MemoryRouter>
  );
  await waitFor(() => {
    expect(screen.getByTestId('loading')).toHaveTextContent('false');
  });
  return view;
}

describe('AuthContext session verification', () => {
  beforeEach(() => {
    localStorage.clear();
    mockedGet.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('clears the session when /auth/me answers 401', async () => {
    mockedGet.mockImplementation(async (url: string) => {
      if (url === '/auth/me') {
        throw Object.assign(new Error('Request failed with status code 401'), {
          response: { status: 401 },
        });
      }
      if (url === '/auth/pin-status') return { status: 200, data: { pin_set: false } };
      throw new Error(`unexpected GET ${url}`);
    });
    seedStoredSession();

    await renderProvider();

    await waitFor(() => {
      expect(screen.getByTestId('is-authed')).toHaveTextContent('false');
    });
    expect(screen.getByTestId('user-name')).toHaveTextContent('none');
    expect(localStorage.getItem('solarpunk_auth_token')).toBeNull();
    expect(localStorage.getItem('solarpunk_auth_user')).toBeNull();
  });

  it('keeps the session when /auth/me fails with a network error', async () => {
    mockedGet.mockImplementation(async (url: string) => {
      // Both calls fail like a flaky network would
      throw new Error('Network Error');
    });
    seedStoredSession();

    await renderProvider();

    await waitFor(() => {
      expect(screen.getByTestId('is-authed')).toHaveTextContent('true');
    });
    expect(screen.getByTestId('user-name')).toHaveTextContent('ada');
    expect(screen.getByTestId('token')).toHaveTextContent('stored-token');
    expect(localStorage.getItem('solarpunk_auth_token')).toBe('stored-token');
    expect(localStorage.getItem('solarpunk_auth_user')).toBe(JSON.stringify(USER));
  });
});
