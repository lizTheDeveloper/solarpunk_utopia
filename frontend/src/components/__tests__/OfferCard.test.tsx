/**
 * OfferCard must show what the listings API actually returns:
 * the listing's title and the poster's display name — never
 * "Unknown Resource — Offered by Unknown", never a raw agent id.
 */
import { render, screen } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { OfferCard } from '../OfferCard';
import type { Intent } from '@/types/valueflows';

const baseOffer: Intent = {
  id: 'listing:1',
  listing_type: 'offer',
  agent_id: 'agent:ann',
  resource_spec_id: 'resource_spec:tomatoes',
  quantity: 5,
  unit: 'lbs',
  status: 'active',
  created_at: '2026-10-01T10:00:00',
};

describe('OfferCard', () => {
  it('shows the listing title and the poster display name', () => {
    const offer: Intent = {
      ...baseOffer,
      title: 'Garden tomatoes',
      agent_name: 'Ann',
      description: 'From the community garden',
    };

    render(<OfferCard offer={offer} />);

    expect(screen.getByRole('heading', { name: 'Garden tomatoes' })).toBeInTheDocument();
    expect(screen.getByText('Offered by Ann')).toBeInTheDocument();
    expect(screen.getByText('From the community garden')).toBeInTheDocument();
    // No leftover placeholder text, no raw id shown
    expect(screen.queryByText(/Unknown Resource/i)).not.toBeInTheDocument();
    expect(screen.queryByText('Offered by Unknown')).not.toBeInTheDocument();
    expect(screen.queryByText('agent:ann')).not.toBeInTheDocument();
  });

  it('never reveals the poster of an anonymous gift', () => {
    const offer: Intent = {
      ...baseOffer,
      id: 'listing:2',
      title: 'Fresh sourdough',
      agent_id: null as unknown as string,
      anonymous: true,
      agent_name: null,
    };

    render(<OfferCard offer={offer} />);

    expect(screen.getByText('Offered by Anonymous')).toBeInTheDocument();
    expect(screen.queryByText(/Unknown/i)).not.toBeInTheDocument();
  });

  it('falls back to "A neighbor" when no display name can be resolved', () => {
    const offer: Intent = {
      ...baseOffer,
      id: 'listing:3',
      title: 'Spare blankets',
      agent_name: null,
    };

    render(<OfferCard offer={offer} />);

    expect(screen.getByText('Offered by A neighbor')).toBeInTheDocument();
  });

  it('shows edit and delete only for the owner', () => {
    const offer: Intent = { ...baseOffer, title: 'Bicycle repair', agent_name: 'Ann' };

    const onEdit = vi.fn();
    const onDelete = vi.fn();

    const { rerender } = render(
      <OfferCard offer={offer} onEdit={onEdit} onDelete={onDelete} isOwner={false} />
    );
    expect(screen.queryByRole('button', { name: 'Edit offer: Bicycle repair' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Delete offer: Bicycle repair' })).not.toBeInTheDocument();

    rerender(<OfferCard offer={offer} onEdit={onEdit} onDelete={onDelete} isOwner={true} />);
    expect(screen.getByRole('button', { name: 'Edit offer: Bicycle repair' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Delete offer: Bicycle repair' })).toBeInTheDocument();
  });
});
