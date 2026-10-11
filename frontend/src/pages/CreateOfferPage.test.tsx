/**
 * CreateOfferPage regression tests:
 * 1. The page used to call useState AFTER early returns, so the hook
 *    count changed between the "Loading..." render and the form render —
 *    a guaranteed React crash. Re-rendering through that transition
 *    must work.
 * 2. The photo control used to pretend to attach a photo by pasting a
 *    truncated data: URL into the description. The submitted payload
 *    must contain only what the person actually typed.
 */
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { CreateOfferPage } from './CreateOfferPage';
import { useAuth } from '@/contexts/AuthContext';
import { useCommunity } from '@/contexts/CommunityContext';
import { useCreateOffer } from '@/hooks/useOffers';

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: vi.fn(),
}));

vi.mock('@/contexts/CommunityContext', () => ({
  useCommunity: vi.fn(),
}));

vi.mock('@/hooks/useOffers', () => ({
  useCreateOffer: vi.fn(),
}));

const USER = {
  id: 'user-ann',
  name: 'Ann',
  created_at: '2026-01-01T00:00:00Z',
  settings: {},
};

function authState(overrides: Partial<ReturnType<typeof useAuth>>) {
  return {
    user: null,
    token: null,
    loading: false,
    isAuthenticated: false,
    login: vi.fn(),
    register: vi.fn(),
    logout: vi.fn(),
    ...overrides,
  };
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={queryClient}>
        <CreateOfferPage />
      </QueryClientProvider>
    </MemoryRouter>
  );
}

describe('CreateOfferPage', () => {
  let mutateAsync: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mutateAsync = vi.fn(async () => ({}));
    vi.mocked(useCreateOffer).mockReturnValue({
      mutateAsync,
      isPending: false,
    } as never);
    vi.mocked(useCommunity).mockReturnValue({
      currentCommunity: null,
      communities: [],
      loading: false,
      selectCommunity: vi.fn(),
      refreshCommunities: vi.fn(),
      createCommunity: vi.fn(),
    });
  });

  it('survives the loading -> authenticated transition (no hooks-order crash)', () => {
    // First render: auth still loading (early return, fewer hooks)
    vi.mocked(useAuth).mockReturnValue(authState({ loading: true }));
    const { rerender } = renderPage();
    expect(screen.getByText('Loading...')).toBeInTheDocument();

    // Second render: auth resolved (full hook set). Crashed before the fix.
    vi.mocked(useAuth).mockReturnValue(
      authState({ loading: false, isAuthenticated: true, user: USER, token: 't' })
    );
    rerender(
      <MemoryRouter>
        <QueryClientProvider
          client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
        >
          <CreateOfferPage />
        </QueryClientProvider>
      </MemoryRouter>
    );

    expect(screen.getByRole('heading', { name: 'Create an Offer' })).toBeInTheDocument();
    expect(screen.getByPlaceholderText('e.g., Fresh Tomatoes, Bicycle Repair Skills, Spare Couch')).toBeInTheDocument();
  });

  it('submits only real input — no fake photo data in the description', async () => {
    vi.mocked(useAuth).mockReturnValue(
      authState({ loading: false, isAuthenticated: true, user: USER, token: 't' })
    );

    renderPage();

    fireEvent.change(
      screen.getByPlaceholderText('e.g., Fresh Tomatoes, Bicycle Repair Skills, Spare Couch'),
      { target: { value: 'Garden tomatoes' } }
    );
    fireEvent.change(document.querySelector<HTMLInputElement>('input[name="quantity"]')!, {
      target: { value: '3' },
    });
    fireEvent.change(screen.getByPlaceholderText(/Tell us more about what you're offering/), {
      target: { value: 'From the community garden' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create Offer' }));

    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(1));

    const payload = vi.mocked(mutateAsync).mock.calls[0][0];
    expect(payload.title).toBe('Garden tomatoes');
    expect(payload.description).toBe('From the community garden');
    expect(payload.description).not.toContain('data:');
    expect(payload.description).not.toContain('[Photo');
    expect(payload.listing_type).toBe('offer');
    expect(payload.agent_id).toBe('user-ann');
  });

  it('submits anonymous gifts with no agent id', async () => {
    vi.mocked(useAuth).mockReturnValue(
      authState({ loading: false, isAuthenticated: true, user: USER, token: 't' })
    );

    renderPage();

    fireEvent.change(
      screen.getByPlaceholderText('e.g., Fresh Tomatoes, Bicycle Repair Skills, Spare Couch'),
      { target: { value: 'Fresh bread' } }
    );
    fireEvent.change(document.querySelector<HTMLInputElement>('input[name="quantity"]')!, {
      target: { value: '2' },
    });
    fireEvent.click(document.querySelector<HTMLInputElement>('input[name="anonymous"]')!);
    fireEvent.click(screen.getByRole('button', { name: 'Create Offer' }));

    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(1));

    const payload = vi.mocked(mutateAsync).mock.calls[0][0];
    expect(payload.anonymous).toBe(true);
    expect(payload.agent_id).toBeUndefined();
  });
});
