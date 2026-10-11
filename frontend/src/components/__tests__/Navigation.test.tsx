/**
 * Navigation acceptance (360px-first shell):
 * - everyday nav is exactly Home, Offers, Needs, Shelf, Sharing (spots), Messages, Profile
 * - AI Helpers, Knowledge, Network, Power dynamics are NOT in the everyday
 *   nav; they live on the More page
 * - one clear "New" action that offers "Share something" / "Ask for something"
 * - Rapid Response is one tap from Home and one tap from the menu (More)
 */

import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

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

import { Navigation, everydayNavItems } from '../Navigation';
import { MorePage } from '../../pages/MorePage';
import { CommunityProvider } from '../../contexts/CommunityContext';

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}</div>;
}

describe('everyday navigation', () => {
  afterEach(() => cleanup());

  it('is exactly Home, Offers, Needs, Shelf, Sharing, Messages, Profile', () => {
    expect(everydayNavItems.map((item) => item.label)).toEqual([
      'Home',
      'Offers',
      'Needs',
      'Shelf',
      'Sharing',
      'Messages',
      'Profile',
    ]);
    expect(everydayNavItems.map((item) => item.path)).toEqual([
      '/',
      '/offers',
      '/needs',
      '/community-shelf',
      '/fridges',
      '/messages',
      '/profile',
    ]);
  });

  it('shows the seven everyday items, a New action and More - not the secondary pages', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <Navigation />
        <LocationProbe />
      </MemoryRouter>
    );

    for (const label of ['Home', 'Offers', 'Needs', 'Shelf', 'Sharing', 'Messages', 'Profile']) {
      expect(screen.getAllByText(label).length).toBeGreaterThanOrEqual(1);
    }
    expect(screen.getByRole('button', { name: /new/i })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /more/i })).toHaveAttribute('href', '/more');

    // Secondary pages are not part of the everyday nav
    for (const label of ['AI Helpers', 'Knowledge', 'Power dynamics']) {
      expect(screen.queryByText(label)).not.toBeInTheDocument();
    }
    // "Network" as a nav label (the mesh status page) is not in the everyday nav
    expect(screen.queryByRole('link', { name: /^Network$/i })).not.toBeInTheDocument();
  });

  it('New opens a menu with plain-language choices and navigates', async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <Navigation />
        <LocationProbe />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole('button', { name: /new/i }));
    expect(await screen.findByRole('menuitem', { name: /share something/i })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /ask for something/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('menuitem', { name: /share something/i }));
    await waitFor(() => {
      expect(screen.getByTestId('location').textContent).toBe('/offers/create');
    });
  });
});

describe('More page (secondary destinations)', () => {
  afterEach(() => cleanup());

  it('hosts AI Helpers, Knowledge, Network, Power dynamics - and Rapid Response is one tap', async () => {
    render(
      <MemoryRouter initialEntries={['/more']}>
        <CommunityProvider>
          <MorePage />
        </CommunityProvider>
      </MemoryRouter>
    );

    // Let the community list finish loading (empty in the mock)
    await screen.findByRole('link', { name: /create community/i });

    expect(screen.getByRole('link', { name: /AI Helpers/i })).toHaveAttribute('href', '/agents');
    expect(screen.getByRole('link', { name: /Knowledge/i })).toHaveAttribute('href', '/knowledge');
    expect(screen.getByRole('link', { name: /Network/i })).toHaveAttribute('href', '/network');
    expect(screen.getByRole('link', { name: /Power dynamics/i })).toHaveAttribute('href', '/power-dynamics');

    const rapid = screen.getByRole('link', { name: /need help right now/i });
    expect(rapid).toHaveAttribute('href', '/rapid-response');
  });
});
