/**
 * Phase 1 gate: a person who is in NO community yet must still see
 * offers and needs (network-wide), not a blank or blocked screen.
 *
 * The real useOffers/useNeeds hooks run against a mocked API layer;
 * CommunityContext and AuthContext are mocked so we control whether
 * the person belongs to a community.
 */
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { OffersPage } from './OffersPage';
import { NeedsPage } from './NeedsPage';
import { useCommunity } from '@/contexts/CommunityContext';
import { useAuth } from '@/contexts/AuthContext';
import { valueflowsApi } from '@/api/valueflows';

vi.mock('@/contexts/CommunityContext', () => ({
  useCommunity: vi.fn(),
}));

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: vi.fn(),
}));

vi.mock('@/api/valueflows', () => ({
  valueflowsApi: {
    getOffers: vi.fn(),
    getNeeds: vi.fn(),
    deleteIntent: vi.fn(),
  },
}));

const USER = {
  id: 'user-ann',
  name: 'Ann',
  created_at: '2026-01-01T00:00:00Z',
  settings: {},
};

const OFFER = {
  id: 'listing:1',
  listing_type: 'offer',
  agent_id: 'user-ann',
  agent_name: 'Ann',
  resource_spec_id: 'Garden tomatoes',
  title: 'Garden tomatoes',
  description: 'From the community garden',
  quantity: 5,
  unit: 'lbs',
  status: 'active',
  created_at: '2026-10-01T10:00:00',
};

const NEED = {
  id: 'listing:10',
  listing_type: 'need',
  agent_id: 'user-maria',
  agent_name: 'Maria',
  resource_spec_id: 'Help moving a sofa',
  title: 'Help moving a sofa',
  description: 'Second floor',
  quantity: 2,
  unit: 'hours',
  status: 'active',
  created_at: '2026-10-01T11:00:00',
};

function renderWithProviders(ui: React.ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>
    </MemoryRouter>
  );
}

describe('listing pages with no community selected', () => {
  beforeEach(() => {
    vi.mocked(useAuth).mockReturnValue({
      user: USER,
      token: 'test-token',
      loading: false,
      isAuthenticated: true,
      login: vi.fn(),
      register: vi.fn(),
      logout: vi.fn(),
    });
    vi.mocked(valueflowsApi.getOffers).mockReset();
    vi.mocked(valueflowsApi.getNeeds).mockReset();
  });

  it('shows offers to a person in no community (network-wide browse)', async () => {
    vi.mocked(useCommunity).mockReturnValue({
      currentCommunity: null,
      communities: [],
      loading: false,
      selectCommunity: vi.fn(),
      refreshCommunities: vi.fn(),
      createCommunity: vi.fn(),
    });
    vi.mocked(valueflowsApi.getOffers).mockResolvedValue([OFFER] as never);

    renderWithProviders(<OffersPage />);

    // The hook fired without a community id, and the listing rendered
    await screen.findByRole('heading', { name: 'Garden tomatoes' });
    expect(vi.mocked(valueflowsApi.getOffers)).toHaveBeenCalledWith(undefined);
    expect(screen.getByText('Offered by Ann')).toBeInTheDocument();
    // Honest notice that this is network-wide, with one-tap next steps
    expect(screen.getByText('Browsing Network-Wide Offers')).toBeInTheDocument();
    // No blank-page placeholder
    expect(screen.queryByText('No active offers yet.')).not.toBeInTheDocument();
  });

  it('shows needs to a person in no community instead of a blocked screen', async () => {
    vi.mocked(useCommunity).mockReturnValue({
      currentCommunity: null,
      communities: [],
      loading: false,
      selectCommunity: vi.fn(),
      refreshCommunities: vi.fn(),
      createCommunity: vi.fn(),
    });
    vi.mocked(valueflowsApi.getNeeds).mockResolvedValue([NEED] as never);

    renderWithProviders(<NeedsPage />);

    await screen.findByRole('heading', { name: 'Help moving a sofa' });
    expect(vi.mocked(valueflowsApi.getNeeds)).toHaveBeenCalledWith(undefined);
    expect(screen.getByText('Needed by Maria')).toBeInTheDocument();
    expect(screen.queryByText('No Community Selected')).not.toBeInTheDocument();
    expect(screen.queryByText('No active needs yet.')).not.toBeInTheDocument();
  });

  it('passes the community id when one is selected', async () => {
    vi.mocked(useCommunity).mockReturnValue({
      currentCommunity: {
        id: 'community:1',
        name: 'Oak Street Collective',
        description: null,
        created_at: '2026-01-01T00:00:00Z',
        settings: {},
        is_public: true,
      },
      communities: [],
      loading: false,
      selectCommunity: vi.fn(),
      refreshCommunities: vi.fn(),
      createCommunity: vi.fn(),
    });
    vi.mocked(valueflowsApi.getOffers).mockResolvedValue([OFFER] as never);

    renderWithProviders(<OffersPage />);

    await screen.findByRole('heading', { name: 'Garden tomatoes' });
    expect(vi.mocked(valueflowsApi.getOffers)).toHaveBeenCalledWith('community:1');
    expect(screen.getByText('Offered by Ann')).toBeInTheDocument();
  });
});
