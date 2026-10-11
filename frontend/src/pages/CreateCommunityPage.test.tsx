/**
 * CreateCommunityPage: the "Create a community" links all pointed at
 * /communities/create, which was not a route (blank page). The new
 * page must show a working form and create the community on submit.
 */
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { CreateCommunityPage } from './CreateCommunityPage';
import { useCommunity } from '@/contexts/CommunityContext';

vi.mock('@/contexts/CommunityContext', () => ({
  useCommunity: vi.fn(),
}));

function renderAt(path = '/communities/create') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/communities/create" element={<CreateCommunityPage />} />
          <Route path="/communities" element={<div>Communities list</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('CreateCommunityPage', () => {
  let createCommunity: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    createCommunity = vi.fn(async () => ({
      id: 'community:new',
      name: 'Oak Street Collective',
      description: null,
      created_at: '2026-10-01T00:00:00Z',
      settings: {},
      is_public: true,
    }));
    vi.mocked(useCommunity).mockReturnValue({
      currentCommunity: null,
      communities: [],
      loading: false,
      selectCommunity: vi.fn(),
      refreshCommunities: vi.fn(),
      createCommunity,
    });
  });

  it('is reachable at /communities/create and shows the form', () => {
    renderAt('/communities/create');
    expect(screen.getByRole('heading', { name: 'Create a Community' })).toBeInTheDocument();
    expect(screen.getByLabelText('Community Name *')).toBeInTheDocument();
  });

  it('creates the community and lands back on the communities list', async () => {
    renderAt();

    fireEvent.change(screen.getByLabelText('Community Name *'), {
      target: { value: 'Oak Street Collective' },
    });
    fireEvent.change(screen.getByLabelText('Description'), {
      target: { value: 'Neighbors sharing' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create Community' }));

    await waitFor(() =>
      expect(createCommunity).toHaveBeenCalledWith('Oak Street Collective', 'Neighbors sharing')
    );
    await screen.findByText('Communities list');
  });

  it('shows the API error instead of pretending success', async () => {
    createCommunity.mockRejectedValueOnce(new Error('Name already taken'));
    renderAt();

    fireEvent.change(screen.getByLabelText('Community Name *'), {
      target: { value: 'Taken' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create Community' }));

    await screen.findByText('Name already taken');
    expect(screen.queryByText('Communities list')).not.toBeInTheDocument();
  });
});
