/**
 * GAP-140: Frontend view pages hardcode a 'demo-user' identity fallback.
 *
 * A logged-out visitor (useAuth -> {user: null}) must NOT be treated as the
 * identity 'demo-user': a fixture item owned by 'demo-user' must not appear
 * under the 'mine' filter, no confirm-as-provider/receiver button may render
 * on an exchange the logged-out visitor is not party to, and no message
 * bubble may be marked as the visitor's own.
 */
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { NeedsPage } from './NeedsPage';
import { OffersPage } from './OffersPage';
import { ExchangesPage } from './ExchangesPage';
import { MessageThreadPage } from './MessageThreadPage';

vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: null, isAuthenticated: false, loading: false }),
}));

vi.mock('../contexts/CommunityContext', () => ({
  useCommunity: () => ({
    currentCommunity: { id: 'community:1', name: 'Test Community' },
  }),
}));

const { DEMO_NEED, DEMO_OFFER, DEMO_EXCHANGE, DEMO_MESSAGE } = vi.hoisted(() => ({
  DEMO_NEED: {
    id: 'need-demo',
    listing_type: 'need',
    agent: { id: 'demo-user', name: 'Demo User' },
    resource_specification: { name: 'Demo Need', category: 'food' },
    status: 'active',
    quantity: 1,
    unit: 'items',
    created_at: new Date().toISOString(),
  },
  DEMO_OFFER: {
    id: 'offer-demo',
    listing_type: 'offer',
    agent: { id: 'demo-user', name: 'Demo User' },
    resource_specification: { name: 'Demo Offer', category: 'food' },
    status: 'active',
    quantity: 1,
    unit: 'items',
    created_at: new Date().toISOString(),
  },
  DEMO_EXCHANGE: {
    id: 'exchange-demo',
    name: 'Demo Exchange',
    provider_id: 'demo-user',
    provider: { id: 'demo-user', name: 'Demo User' },
    receiver_id: 'agent:other',
    receiver: { id: 'agent:other', name: 'Other Person' },
    resource_specification: { name: 'Tomatoes' },
    quantity: 2,
    unit: 'kg',
    status: 'in_progress',
    events: [],
    created_at: new Date().toISOString(),
  },
  DEMO_MESSAGE: {
    id: 'message-demo',
    sender_id: 'demo-user',
    recipient_id: 'agent:other',
    thread_id: 'thread-1',
    message_type: 'direct',
    encrypted_content: 'ciphertext',
    ephemeral_key: 'key',
    timestamp: new Date().toISOString(),
    delivery_status: 'delivered',
    decrypted_content: 'hello from the demo user',
  },
}));

vi.mock('../hooks/useNeeds', () => ({
  useNeeds: () => ({ data: [DEMO_NEED], isLoading: false, error: null }),
  useDeleteNeed: () => ({ mutateAsync: vi.fn() }),
}));

vi.mock('../hooks/useOffers', () => ({
  useOffers: () => ({ data: [DEMO_OFFER], isLoading: false, error: null }),
  useDeleteOffer: () => ({ mutateAsync: vi.fn() }),
}));

vi.mock('../hooks/useExchanges', () => ({
  useExchanges: () => ({ data: [DEMO_EXCHANGE], isLoading: false, error: null }),
  useMatches: () => ({ data: [], isLoading: false, error: null }),
  useCompleteExchange: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));

vi.mock('../hooks/useMessages', () => ({
  useThreadMessages: () => ({ data: [DEMO_MESSAGE], isLoading: false, error: null }),
  useSendMessage: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));

beforeEach(() => {
  // jsdom does not implement scrollIntoView
  window.HTMLElement.prototype.scrollIntoView = vi.fn();
});

describe('GAP-140: logged-out visitor is never treated as demo-user', () => {
  it('NeedsPage: a demo-user need is visible in "all" but not under "My Needs"', () => {
    render(<MemoryRouter><NeedsPage /></MemoryRouter>);

    // sanity: the fixture renders in the "all" view
    expect(screen.getByText('Demo Need')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'My Needs' }));
    expect(screen.queryByText('Demo Need')).not.toBeInTheDocument();
  });

  it('OffersPage: a demo-user offer is visible in "all" but not under "My Offers"', () => {
    render(<MemoryRouter><OffersPage /></MemoryRouter>);

    expect(screen.getByText('Demo Offer')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'My Offers' }));
    expect(screen.queryByText('Demo Offer')).not.toBeInTheDocument();
  });

  it('ExchangesPage: no confirm-as-provider/receiver button for a logged-out visitor', () => {
    render(<MemoryRouter><ExchangesPage /></MemoryRouter>);

    // sanity: the fixture exchange renders
    expect(screen.getByText('Demo Exchange')).toBeInTheDocument();

    expect(
      screen.queryByRole('button', { name: /Confirm as Provider/i })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Confirm as Receiver/i })
    ).not.toBeInTheDocument();
  });

  it('MessageThreadPage: a demo-user message is not marked as the visitor\'s own', () => {
    render(
      <MemoryRouter initialEntries={['/messages/thread-1']}>
        <Routes>
          <Route path="/messages/:threadId" element={<MessageThreadPage />} />
        </Routes>
      </MemoryRouter>
    );

    const bubble = screen.getByText('hello from the demo user');
    expect(bubble).toBeInTheDocument();

    const ownBubbles = Array.from(
      document.querySelectorAll('.justify-end')
    );
    const markedOwn = ownBubbles.some((el) => el.contains(bubble));
    expect(markedOwn).toBe(false);
  });
});
