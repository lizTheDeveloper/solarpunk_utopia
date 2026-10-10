/**
 * GAP-108 acceptance: lock screen covers the app after inactivity.
 *
 * Renders the logged-in app (AuthProvider with a stored session + the
 * SecurityLock overlay that App.tsx mounts over the routes) with fake
 * timers:
 *
 * - no user events, advance 120s -> lock screen shown, covering/blocking
 *   all app routes, securityManager.isLocked() === true
 * - correct PIN -> unlocks and returns to the app
 * - wrong PIN -> stays locked
 * - while locked, a sensitive action (send_message) is blocked and only
 *   proceeds after PIN verification
 */

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import axios from 'axios'
import type { SecurityManager } from '../../services/securityManager'

const USER = {
  id: 'user:ada',
  name: 'ada',
  email: null,
  created_at: new Date().toISOString(),
  last_login: null,
  settings: {},
}

async function renderLoggedInApp() {
  const { AuthProvider } = await import('../../contexts/AuthContext')
  const SecurityLock = (await import('../../components/SecurityLock')).default
  const { securityManager } = await import('../../services/securityManager')

  vi.spyOn(axios, 'get').mockImplementation(async (url: string) => {
    if (url === '/auth/me') return { status: 200, data: USER }
    if (url === '/auth/pin-status') return { status: 200, data: { pin_set: true } }
    throw new Error(`unexpected GET ${url}`)
  })

  localStorage.setItem('solarpunk_auth_token', 'test-token')
  localStorage.setItem('solarpunk_auth_user', JSON.stringify(USER))

  const view = render(
    <MemoryRouter>
      <AuthProvider>
        <div data-testid="app-content">
          <button type="button">In-app button</button>
        </div>
        <SecurityLock />
      </AuthProvider>
    </MemoryRouter>
  )

  // Flush the async auth-load + pin-status effects
  await act(async () => {
    vi.advanceTimersByTime(0)
  })
  await act(async () => {
    vi.advanceTimersByTime(0)
  })

  return { securityManager, ...view }
}

function mockPinVerification(correctPin: string) {
  return vi
    .spyOn(axios, 'post')
    .mockImplementation(async (url: string, body: any) => {
      expect(url).toBe('/auth/verify-pin')
      if (body?.pin === correctPin) {
        return { status: 200, data: { verified: true } }
      }
      throw Object.assign(new Error('Request failed with status code 401'), {
        response: { status: 401 },
      })
    })
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.resetModules()
  localStorage.clear()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('GAP-108 lock screen (frontend)', () => {
  it('locks after 120s of inactivity, covering the app; correct PIN unlocks, wrong PIN does not', async () => {
    const { securityManager } = await renderLoggedInApp()
    expect((securityManager as SecurityManager).isStarted()).toBe(true)
    expect(screen.queryByTestId('lock-screen')).not.toBeInTheDocument()
    expect(screen.getByTestId('app-content')).toBeVisible()

    // No user events: advance 120 seconds of inactivity
    await act(async () => {
      vi.advanceTimersByTime(120_000)
    })

    // Lock screen shown and blocking: full-viewport fixed overlay above all
    // app routes; app content is mounted underneath but no longer interactable
    const lockScreen = screen.getByTestId('lock-screen')
    expect((securityManager as SecurityManager).isLocked()).toBe(true)
    expect(lockScreen).toBeVisible()
    const styles = window.getComputedStyle(lockScreen)
    expect(styles.position).toBe('fixed')
    expect(styles.top).toBe('0px')
    expect(styles.left).toBe('0px')
    expect(styles.right).toBe('0px')
    expect(styles.bottom).toBe('0px')
    expect(Number(styles.zIndex)).toBeGreaterThanOrEqual(10000)
    // Interaction moved to the lock screen: its PIN input holds focus
    expect(screen.getByTestId('lock-screen-pin-input')).toHaveFocus()

    // Wrong PIN: stays locked
    mockPinVerification('1234')
    fireEvent.change(screen.getByTestId('lock-screen-pin-input'), {
      target: { value: '9999' },
    })
    await act(async () => {
      fireEvent.submit(screen.getByTestId('lock-screen-pin-input').closest('form')!)
    })
    expect((securityManager as SecurityManager).isLocked()).toBe(true)
    expect(screen.getByRole('alert')).toHaveTextContent(/wrong pin/i)

    // Correct PIN: unlocks and returns to the app
    fireEvent.change(screen.getByTestId('lock-screen-pin-input'), {
      target: { value: '1234' },
    })
    await act(async () => {
      fireEvent.submit(screen.getByTestId('lock-screen-pin-input').closest('form')!)
    })
    expect((securityManager as SecurityManager).isLocked()).toBe(false)
    expect(screen.queryByTestId('lock-screen')).not.toBeInTheDocument()
    expect(screen.getByTestId('app-content')).toBeVisible()
  })

  it('blocks a sensitive action while locked; it proceeds only after PIN verification', async () => {
    const { securityManager } = await renderLoggedInApp()
    const sm = securityManager as SecurityManager

    await expect(sm.checkSensitiveAction('send_message')).resolves.toBe(true)

    await act(async () => {
      vi.advanceTimersByTime(120_000)
    })
    expect(sm.isLocked()).toBe(true)

    // While locked the sensitive action is blocked
    mockPinVerification('1234')
    await expect(sm.checkSensitiveAction('send_message')).resolves.toBe(false)

    // Unlock with the PIN
    fireEvent.change(screen.getByTestId('lock-screen-pin-input'), {
      target: { value: '1234' },
    })
    await act(async () => {
      fireEvent.submit(screen.getByTestId('lock-screen-pin-input').closest('form')!)
    })
    expect(sm.isLocked()).toBe(false)

    // Now the sensitive action may proceed
    await expect(sm.checkSensitiveAction('send_message')).resolves.toBe(true)
  })
})
