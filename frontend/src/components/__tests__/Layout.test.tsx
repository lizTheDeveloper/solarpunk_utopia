/**
 * Footer acceptance: no dead "#" links; real links point at real routes.
 */

import { render, screen, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/hooks/useAgents', () => ({
  usePendingCount: () => ({ data: 0 }),
  useProposals: () => ({ data: [] }),
  useProposal: () => ({ data: null }),
  useReviewProposal: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));

vi.mock('@/hooks/useNotifications', () => ({
  useNotifications: () => ({
    proposals: [],
    pendingCount: 0,
    isLoading: false,
    isOpen: false,
    selectedProposalId: null,
    toggle: () => {},
    open: () => {},
    close: () => {},
    selectProposal: () => {},
    clearSelection: () => {},
  }),
}));

vi.mock('axios', () => ({
  default: { get: vi.fn(async () => ({ status: 200, data: [] })), post: vi.fn() },
}));

import { Layout } from '../Layout';

describe('app footer', () => {
  afterEach(() => cleanup());

  it('has no dead "#" links and points Community at the real page', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <Layout>
          <div>content</div>
        </Layout>
      </MemoryRouter>
    );

    const deadLinks = screen
      .getAllByRole('link')
      .filter((link) => link.getAttribute('href') === '#');
    expect(deadLinks).toHaveLength(0);

    const community = screen.getByRole('link', { name: 'Community' });
    expect(community).toHaveAttribute('href', '/communities');
  });
});
