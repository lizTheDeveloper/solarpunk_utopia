/**
 * NeedCard must show what the listings API actually returns:
 * the listing's title and the poster's display name — never
 * "Unknown Resource — Needed by Unknown", never a raw agent id.
 */
import { render, screen } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { NeedCard } from '../NeedCard';
import type { Intent } from '@/types/valueflows';

const baseNeed: Intent = {
  id: 'listing:10',
  listing_type: 'need',
  agent_id: 'agent:maria',
  resource_spec_id: 'resource_spec:help',
  quantity: 2,
  unit: 'hours',
  status: 'active',
  created_at: '2026-10-01T10:00:00',
};

describe('NeedCard', () => {
  it('shows the need title and the poster display name', () => {
    const need: Intent = {
      ...baseNeed,
      title: 'Help moving a sofa',
      agent_name: 'Maria',
      description: 'Second floor, no elevator',
    };

    render(<NeedCard need={need} />);

    expect(screen.getByRole('heading', { name: 'Help moving a sofa' })).toBeInTheDocument();
    expect(screen.getByText('Needed by Maria')).toBeInTheDocument();
    expect(screen.getByText('Second floor, no elevator')).toBeInTheDocument();
    expect(screen.queryByText(/Unknown Resource/i)).not.toBeInTheDocument();
    expect(screen.queryByText('Needed by Unknown')).not.toBeInTheDocument();
    expect(screen.queryByText('agent:maria')).not.toBeInTheDocument();
  });

  it('never reveals the poster of an anonymous need', () => {
    const need: Intent = {
      ...baseNeed,
      id: 'listing:11',
      title: 'Winter coat',
      agent_id: null as unknown as string,
      anonymous: true,
      agent_name: null,
    };

    render(<NeedCard need={need} />);

    expect(screen.getByText('Needed by Anonymous')).toBeInTheDocument();
    expect(screen.queryByText(/Unknown/i)).not.toBeInTheDocument();
  });

  it('falls back to "A neighbor" when no display name can be resolved', () => {
    const need: Intent = {
      ...baseNeed,
      id: 'listing:12',
      title: 'Ride to the clinic',
      agent_name: null,
    };

    render(<NeedCard need={need} />);

    expect(screen.getByText('Needed by A neighbor')).toBeInTheDocument();
  });

  it('shows edit and delete only for the owner', () => {
    const need: Intent = { ...baseNeed, title: 'Gardening tools', agent_name: 'Maria' };

    const onEdit = vi.fn();
    const onDelete = vi.fn();

    const { rerender } = render(
      <NeedCard need={need} onEdit={onEdit} onDelete={onDelete} isOwner={false} />
    );
    expect(screen.queryByRole('button', { name: 'Edit need: Gardening tools' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Delete need: Gardening tools' })).not.toBeInTheDocument();

    rerender(<NeedCard need={need} onEdit={onEdit} onDelete={onDelete} isOwner={true} />);
    expect(screen.getByRole('button', { name: 'Edit need: Gardening tools' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Delete need: Gardening tools' })).toBeInTheDocument();
  });
});
