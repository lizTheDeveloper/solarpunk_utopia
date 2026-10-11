/**
 * NodeConfigGuard acceptance:
 * - node reports configured:false  -> redirected to /node-config
 * - node reports configured:true   -> app renders, no redirect
 * - status request fails (network blip or backend down) -> app still renders,
 *   with an honest offline banner, and NO redirect to the config screen
 */

import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import NodeConfigGuard from '../NodeConfigGuard';

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}));

import axios from 'axios';

const mockedGet = axios.get as unknown as ReturnType<typeof vi.fn>;

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}</div>;
}

function mockStatus(status: number, data: unknown) {
  mockedGet.mockResolvedValueOnce({ status, data });
}

function mockStatusFailure(error: Error) {
  mockedGet.mockRejectedValueOnce(error);
}

function renderGuard() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <NodeConfigGuard>
        <div data-testid="app-content">App content</div>
      </NodeConfigGuard>
      <LocationProbe />
    </MemoryRouter>
  );
}

describe('NodeConfigGuard', () => {
  beforeEach(() => {
    mockedGet.mockReset();
  });

  it('redirects to /node-config when the node reports configured:false', async () => {
    mockStatus(200, { configured: false });
    renderGuard();

    await waitFor(() => {
      expect(screen.getByTestId('location').textContent).toBe('/node-config');
    });
  });

  it('shows the app without redirect when the node reports configured:true', async () => {
    mockStatus(200, { configured: true });
    renderGuard();

    expect(await screen.findByTestId('app-content')).toBeInTheDocument();
    expect(screen.getByTestId('location').textContent).toBe('/');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('keeps the app visible with an offline banner on a network error', async () => {
    mockStatusFailure(new Error('Network Error'));
    renderGuard();

    expect(await screen.findByTestId('app-content')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent("Can't reach your circle right now");
    expect(screen.getByTestId('location').textContent).toBe('/');
  });

  it('keeps the app visible with an offline banner when the backend is down (500)', async () => {
    const serverError = new Error('Request failed with status code 500');
    (serverError as any).response = { status: 500 };
    mockStatusFailure(serverError);
    renderGuard();

    expect(await screen.findByTestId('app-content')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent("Can't reach your circle right now");
    expect(screen.getByTestId('location').textContent).toBe('/');
  });
});
