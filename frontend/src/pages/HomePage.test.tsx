/**
 * Home acceptance: Rapid Response (emergency) is reachable in one tap
 * from the home screen.
 */

import { render, screen, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/hooks/useOffers', () => ({ useOffers: () => ({ data: [], isLoading: false }) }));
vi.mock('@/hooks/useNeeds', () => ({ useNeeds: () => ({ data: [], isLoading: false }) }));
vi.mock('@/hooks/useExchanges', () => ({ useExchanges: () => ({ data: [], isLoading: false }) }));
vi.mock('@/hooks/useBridge', () => ({ useNetworkStatus: () => ({ data: undefined }) }));
vi.mock('@/hooks/useBundles', () => ({ useBundleStats: () => ({ data: undefined }) }));
vi.mock('@/hooks/useAgents', () => ({ useProposals: () => ({ data: [] }) }));
vi.mock('axios', () => ({ default: { get: vi.fn(async () => ({ status: 200, data: [] })), post: vi.fn() } }));

import { HomePage } from './HomePage';

describe('HomePage emergency access', () => {
  beforeEach(() => {
    localStorage.setItem('onboarding_completed', 'true');
  });

  afterEach(() => {
    cleanup();
    localStorage.clear();
  });

  it('reaches rapid response in one tap', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <HomePage />
      </MemoryRouter>
    );

    const rapid = screen.getByRole('link', { name: /need help right now/i });
    expect(rapid).toHaveAttribute('href', '/rapid-response');
  });
});
