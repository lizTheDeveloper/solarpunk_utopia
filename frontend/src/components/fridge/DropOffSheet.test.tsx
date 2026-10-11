/**
 * Drop-off sheet: good-until is pre-filled from the category and can't go
 * past the category maximum. Picking "prepared" (Cooked meals) sets +2 days
 * and won't allow beyond +3.
 */
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DropOffSheet } from './DropOffSheet';

const RULES = { accepts: ['bread and baked goods'], refuses: ['alcohol'] };

function setup() {
  const onSubmit = vi.fn();
  render(<DropOffSheet rules={RULES} today="2026-10-10" onSubmit={onSubmit} onClose={() => {}} />);
  return { onSubmit };
}

describe('DropOffSheet', () => {
  afterEach(() => cleanup());

  it('pre-fills good-until from the category and clamps to the maximum', () => {
    const { onSubmit } = setup();
    fireEvent.change(screen.getByLabelText(/what is it/i), { target: { value: 'lentil soup' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cooked meals' }));

    const goodUntil = screen.getByLabelText(/good until/i) as HTMLInputElement;
    expect(goodUntil.value).toBe('2026-10-12');
    expect(goodUntil.max).toBe('2026-10-13');
    expect(goodUntil.min).toBe('2026-10-10');

    fireEvent.change(goodUntil, { target: { value: '2026-10-20' } });
    expect(goodUntil.value).toBe('2026-10-13');

    fireEvent.click(screen.getByRole('button', { name: /add to the fridge/i }));
    expect(onSubmit).toHaveBeenCalledWith([
      { what: 'lentil soup', category: 'prepared', tags: [], good_until: '2026-10-13' },
    ]);
  });

  it('shows the house rules and thanks above the submit button, and adds rows', () => {
    setup();
    expect(screen.getByText('bread and baked goods')).toBeInTheDocument();
    expect(screen.getByText('alcohol')).toBeInTheDocument();
    expect(screen.getByText(/Thanks, this goes a long way/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /add another/i }));
    expect(screen.getAllByLabelText(/what is it/i)).toHaveLength(2);
  });

  it('toggles tags', () => {
    const { onSubmit } = setup();
    fireEvent.change(screen.getByLabelText(/what is it/i), { target: { value: 'bread' } });
    fireEvent.click(screen.getByRole('button', { name: 'Bread' }));
    const vegan = screen.getByRole('button', { name: 'Vegan' });
    fireEvent.click(vegan);
    expect(vegan).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: /add to the fridge/i }));
    expect(onSubmit.mock.calls[0][0][0]).toMatchObject({ category: 'bread', tags: ['vegan'], good_until: '2026-10-13' });
  });

  it('things (goods) have no good-until, and a free table starts on things', () => {
    const onSubmit = vi.fn();
    render(<DropOffSheet rules={RULES} today="2026-10-10" kind="table" onSubmit={onSubmit} onClose={() => {}} />);
    expect(screen.getByRole('button', { name: 'Things' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByLabelText(/good until/i)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/what is it/i), { target: { value: 'winter coat' } });
    fireEvent.click(screen.getByRole('button', { name: /add to the table/i }));
    expect(onSubmit).toHaveBeenCalledWith([{ what: 'winter coat', category: 'goods', tags: [] }]);
  });

  it('offers no "Things" on a fridge, but does on a pantry', () => {
    render(<DropOffSheet rules={RULES} today="2026-10-10" kind="fridge" onSubmit={vi.fn()} onClose={() => {}} />);
    expect(screen.queryByRole('button', { name: 'Things' })).not.toBeInTheDocument();
    cleanup();
    render(<DropOffSheet rules={RULES} today="2026-10-10" kind="pantry" onSubmit={vi.fn()} onClose={() => {}} />);
    expect(screen.getByRole('button', { name: 'Things' })).toBeInTheDocument();
  });
});
