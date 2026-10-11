/**
 * Community fridge page acceptance (openspec/changes/feature-community-fridge):
 * - items grouped by category, each with its good-until day
 * - stale and temperature banners
 * - the Taken button is hidden when signed out, shown when signed in
 * - the public page works without an account (no keeper call when signed out)
 */
import { render, screen, within, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FridgeDetail } from '@/types/fridge';

vi.mock('../contexts/AuthContext', () => ({ useAuth: vi.fn() }));
vi.mock('@/api/fridges', () => ({
  fridgesApi: {
    get: vi.fn(),
    amKeeper: vi.fn(async () => false),
    clearing: vi.fn(async () => []),
    checks: vi.fn(async () => []),
  },
}));
vi.mock('@/components/Layout', () => ({
  Layout: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));

import { useAuth } from '../contexts/AuthContext';
import { fridgesApi } from '@/api/fridges';
import { FridgePage } from './FridgePage';

const mockAuth = useAuth as unknown as ReturnType<typeof vi.fn>;
const mockGet = fridgesApi.get as unknown as ReturnType<typeof vi.fn>;
const mockKeeper = fridgesApi.amKeeper as unknown as ReturnType<typeof vi.fn>;

const FRIDGE: FridgeDetail = {
  id: 'f1',
  name: 'Laundromat fridge',
  kind: 'fridge',
  starts_at: null,
  ends_at: null,
  place: 'outside the laundromat on 4th',
  hours: 'always open',
  status: 'open',
  in_count: 3,
  last_update: '2026-10-08T09:10:00Z',
  stale: true,
  temp_warning: true,
  created_at: '2026-10-01T09:00:00Z',
  rules: { accepts: ['bread and baked goods'], refuses: ['alcohol'] },
  items: [
    { id: 'i1', what: 'apples', amount: '6', category: 'produce', tags: ['vegan'], good_until: '2026-10-15', added_at: '2026-10-08T09:00:00Z' },
    { id: 'i2', what: 'lentil soup', amount: null, category: 'prepared', tags: [], good_until: '2026-10-11', added_at: '2026-10-08T09:00:00Z' },
    { id: 'i3', what: 'pears', amount: 'a bag', category: 'produce', tags: [], good_until: '2026-10-12', added_at: '2026-10-08T09:00:00Z' },
  ],
  wants: [{ id: 'w1', what: 'bread', added_at: '2026-10-08T09:00:00Z' }],
  care: { last_clean: '2026-10-08T08:00:00Z', last_temp: { value: 8, at: '2026-10-08T09:10:00Z' }, last_cleared_old: null },
  needs_clearing_count: 0,
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/fridges/f1']}>
        <Routes>
          <Route path="/fridges/:id" element={<FridgePage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('FridgePage', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-10-10T12:00:00Z')); // a Saturday
    mockGet.mockResolvedValue(FRIDGE);
    mockKeeper.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('groups what is in now by category, with good-until days', async () => {
    mockAuth.mockReturnValue({ isAuthenticated: false, user: null, loading: false });
    renderPage();

    const produce = await screen.findByRole('region', { name: 'Fruit & veg' });
    expect(within(produce).getByText('apples')).toBeInTheDocument();
    expect(within(produce).getByText('pears')).toBeInTheDocument();
    expect(within(produce).getByText(/good until Thu/)).toBeInTheDocument();
    expect(within(produce).queryByText('lentil soup')).not.toBeInTheDocument();

    const meals = screen.getByRole('region', { name: 'Cooked meals' });
    expect(within(meals).getByText('lentil soup')).toBeInTheDocument();
    expect(within(meals).getByText(/good until tomorrow/)).toBeInTheDocument();

    expect(screen.getByText('bread', { selector: '[data-want]' })).toBeInTheDocument();
    expect(screen.getByText('Fridge', { selector: '[data-kind]' })).toBeInTheDocument();
  });

  it('shows the stale and temperature banners', async () => {
    mockAuth.mockReturnValue({ isAuthenticated: false, user: null, loading: false });
    renderPage();
    expect(await screen.findByText(/Nobody has updated this fridge since/)).toBeInTheDocument();
    expect(screen.getByText(/What you see may be out of date/)).toBeInTheDocument();
    expect(screen.getByText(/Temperature was 8°C at/)).toBeInTheDocument();
    expect(screen.getByText(/Check before taking prepared food/)).toBeInTheDocument();
  });

  it('hides Taken and keeper tools when signed out, and asks to sign in to add food', async () => {
    mockAuth.mockReturnValue({ isAuthenticated: false, user: null, loading: false });
    renderPage();
    await screen.findByText('apples');
    expect(screen.queryByRole('button', { name: /taken/i })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /sign in to add food/i })).toHaveAttribute('href', '/login');
    expect(mockKeeper).not.toHaveBeenCalled();
    expect(screen.queryByText(/keeper tools/i)).not.toBeInTheDocument();
  });

  it('uses the kind word for a pantry and has no temperature banner there', async () => {
    mockAuth.mockReturnValue({ isAuthenticated: false, user: null, loading: false });
    mockGet.mockResolvedValue({ ...FRIDGE, kind: 'pantry', temp_warning: false, care: { ...FRIDGE.care, last_temp: null } });
    renderPage();
    expect(await screen.findByText('Pantry', { selector: '[data-kind]' })).toBeInTheDocument();
    expect(screen.queryByText(/Temperature was/)).not.toBeInTheDocument();
  });

  it('shows a Taken button per item when signed in', async () => {
    mockAuth.mockReturnValue({ isAuthenticated: true, user: { id: 'u1', name: 'Sam' }, loading: false });
    renderPage();
    await screen.findByText('apples');
    expect(screen.getAllByRole('button', { name: /taken/i })).toHaveLength(3);
    expect(screen.getByRole('button', { name: /i dropped off food/i })).toBeInTheDocument();
  });

  it('shows a signed-in non-keeper Clear only for items past their date', async () => {
    mockAuth.mockReturnValue({ isAuthenticated: true, user: { id: 'u1', name: 'Sam' }, loading: false });
    mockKeeper.mockResolvedValue(false);
    const expired = { id: 'old', what: 'old milk', amount: null, category: 'dairy', tags: [], good_until: '2026-10-08', added_at: '2026-10-05T09:00:00Z' };
    (fridgesApi.clearing as unknown as ReturnType<typeof vi.fn>).mockResolvedValue([expired]);
    mockGet.mockResolvedValue({ ...FRIDGE, needs_clearing_count: 1 });
    renderPage();
    await screen.findByText('old milk');
    const clears = screen.getAllByRole('button', { name: /^clear$/i });
    expect(clears).toHaveLength(1);
    // fresh items get Taken, never Clear
    expect(screen.getAllByRole('button', { name: /taken/i })).toHaveLength(3);
    expect(screen.queryByText(/keeper tools/i)).not.toBeInTheDocument();
  });
});
