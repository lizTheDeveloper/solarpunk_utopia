/**
 * GAP-154: RapidResponsePage must use the user's actual cell, not 'cell-001'.
 *
 * The page derives its cell from the user's cell membership (GET
 * /cells/my/cells via the useMyCells hook) and must:
 *   1. fetch active alerts for the user's real cell id
 *   2. POST triggered alerts with the user's real cell_id
 *   3. show an honest no-cell state (no cell-scoped requests, trigger
 *      disabled) when the user belongs to no cell
 *
 * AuthContext is mocked with an authenticated user; /cells/my/cells is
 * mocked at the apiClient level (what useMyCells calls); the rapid
 * response calls (global fetch) are mocked so we can observe the exact
 * URLs and bodies the page sends.
 */
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import RapidResponsePage from './RapidResponsePage';
import { useAuth } from '../contexts/AuthContext';
import { apiClient } from '@/api/client';

vi.mock('../contexts/AuthContext', () => ({
  useAuth: vi.fn(),
}));

vi.mock('@/api/client', () => ({
  apiClient: {
    get: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
}));

const FAKE_USER = {
  id: 'user-1',
  name: 'Test Member',
  created_at: '2026-01-01T00:00:00Z',
  settings: {},
};

const mockGet = apiClient.get as unknown as ReturnType<typeof vi.fn>;

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  };
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <RapidResponsePage />
    </QueryClientProvider>
  );
}

describe('GAP-154 RapidResponsePage cell derivation', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.mocked(useAuth).mockReturnValue({
      user: FAKE_USER,
      token: 'test-token',
      loading: false,
      isAuthenticated: true,
      login: vi.fn(),
      register: vi.fn(),
      logout: vi.fn(),
    });

    fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith('/api/rapid-response/alerts/active/')) {
        return jsonResponse({ alerts: [] });
      }
      if (url === '/api/rapid-response/alerts/trigger') {
        return jsonResponse({ id: 'alert-1', status: 'active' }, 201);
      }
      return jsonResponse({});
    });
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('fetches active alerts for the user real cell, not cell-001', async () => {
    mockGet.mockResolvedValue({
      data: [{ id: 'cell-abc-123', name: 'Test Cell' }],
    });

    renderPage();

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        (c) => String(c[0]) === '/api/rapid-response/alerts/active/cell-abc-123'
      );
      expect(call).toBeDefined();
      expect(new Headers((call![1] as RequestInit).headers).get('Authorization')).toBe('Bearer test-token');
    });

    const fetchedUrls = fetchMock.mock.calls.map((c) => String(c[0]));
    expect(fetchedUrls).not.toContain('/api/rapid-response/alerts/active/cell-001');
  });

  it('triggers alerts with the user real cell_id', async () => {
    mockGet.mockResolvedValue({
      data: [{ id: 'cell-abc-123', name: 'Test Cell' }],
    });

    renderPage();

    await screen.findByText('No active alerts. Stay vigilant.');

    fireEvent.click(screen.getByRole('button', { name: /EMERGENCY ALERT/ }));

    fireEvent.change(screen.getByPlaceholderText(/7th & Main/), {
      target: { value: '7th & Main, downtown' },
    });
    fireEvent.change(screen.getByPlaceholderText(/Brief description/), {
      target: { value: 'ICE raid in progress' },
    });
    fireEvent.click(
      screen.getByRole('checkbox', { name: /I confirm this is a real emergency/ })
    );

    fireEvent.click(screen.getByRole('button', { name: /TRIGGER ALERT/ }));

    await waitFor(() => {
      const triggerCall = fetchMock.mock.calls.find(
        ([url]) => String(url) === '/api/rapid-response/alerts/trigger'
      );
      expect(triggerCall).toBeDefined();
      const init = triggerCall![1] as RequestInit;
      const body = JSON.parse(String(init.body));
      expect(body.cell_id).toBe('cell-abc-123');
      expect(body.cell_id).not.toBe('cell-001');
    });
  });

  it('shows an honest no-cell state and makes no cell-scoped requests', async () => {
    mockGet.mockResolvedValue({ data: [] });

    renderPage();

    await screen.findByText(/not a member of a cell/i);

    const fetchedUrls = fetchMock.mock.calls.map((c) => String(c[0]));
    expect(
      fetchedUrls.filter((u) => u.includes('/api/rapid-response/alerts/active/'))
    ).toHaveLength(0);

    expect(
      screen.getByRole('button', { name: /EMERGENCY ALERT/ })
    ).toBeDisabled();
  });
});
