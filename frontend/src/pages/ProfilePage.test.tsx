/**
 * Logout acceptance: the profile page has a working sign-out that clears
 * the session and takes the person to the login screen.
 */

import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const logout = vi.fn();
vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({
    user: {
      id: 'user:ada',
      name: 'ada',
      email: null,
      created_at: new Date().toISOString(),
      last_login: null,
      settings: {},
    },
    token: 'test-token',
    loading: false,
    isAuthenticated: true,
    login: vi.fn(),
    register: vi.fn(),
    logout,
  }),
}));

vi.mock('../api/interceptors', () => ({
  authFetch: vi.fn(async () => ({ json: async () => ({ status: 'active', status_note: '' }) })),
}));

vi.mock('axios', () => ({
  default: {
    get: vi.fn(async () => ({ status: 200, data: { pin_set: false, password_set: false } })),
    post: vi.fn(async () => ({ status: 200, data: {} })),
  },
}));

import { ProfilePage } from './ProfilePage';

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}</div>;
}

describe('ProfilePage sign out', () => {
  beforeEach(() => {
    logout.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('signs out and goes to the login screen', async () => {
    render(
      <MemoryRouter initialEntries={['/profile']}>
        <ProfilePage />
        <LocationProbe />
      </MemoryRouter>
    );

    const signOut = await screen.findByRole('button', { name: /sign out/i });
    fireEvent.click(signOut);

    expect(logout).toHaveBeenCalledTimes(1);
    await waitFor(() => {
      expect(screen.getByTestId('location').textContent).toBe('/login');
    });
  });
});
