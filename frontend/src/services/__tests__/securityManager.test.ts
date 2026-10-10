/**
 * GAP-108 acceptance: auto-lock on inactivity (SAFETY-05).
 *
 * Service-level tests of the real SecurityManager with fake timers:
 * - locks after 120s of inactivity (FRAUD_ABUSE_SAFETY.md INACTIVITY_TIMEOUT)
 * - user activity resets the countdown
 * - no auto-lock without a PIN on file (would lock the user out)
 * - unlock verified server-side: correct PIN unlocks, wrong PIN does not
 * - sensitive actions blocked while locked, allowed after unlock
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import axios from 'axios'
import type { SecurityManager } from '../securityManager'

let manager: SecurityManager

beforeEach(async () => {
  vi.resetModules()
  vi.useFakeTimers()
  const mod = await import('../securityManager')
  manager = mod.securityManager
})

afterEach(() => {
  manager.destroy()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('SecurityManager auto-lock (GAP-108)', () => {
  it('locks after 120 seconds of inactivity', () => {
    manager.setPinConfigured(true)
    manager.start()

    expect(manager.isLocked()).toBe(false)
    vi.advanceTimersByTime(119_000)
    expect(manager.isLocked()).toBe(false)

    vi.advanceTimersByTime(1_000) // crosses the 120s boundary
    expect(manager.isLocked()).toBe(true)
  })

  it('user activity resets the inactivity countdown', () => {
    manager.setPinConfigured(true)
    manager.start()

    vi.advanceTimersByTime(100_000)
    // Real activity event through the real document listener
    document.dispatchEvent(new Event('click'))
    vi.advanceTimersByTime(119_000)
    expect(manager.isLocked()).toBe(false)
  })

  it('does not auto-lock when the user has no PIN on file', () => {
    manager.setPinConfigured(false)
    manager.start()

    vi.advanceTimersByTime(180_000)
    expect(manager.isLocked()).toBe(false)
  })

  it('unlocks with the correct PIN (verified server-side)', async () => {
    const post = vi.spyOn(axios, 'post').mockResolvedValue({ status: 200 } as any)
    manager.setPinConfigured(true)
    manager.start()
    vi.advanceTimersByTime(120_000)
    expect(manager.isLocked()).toBe(true)

    const unlocked = await manager.unlock('1234')

    expect(unlocked).toBe(true)
    expect(manager.isLocked()).toBe(false)
    expect(post).toHaveBeenCalledWith('/auth/verify-pin', { pin: '1234' })
  })

  it('stays locked when the PIN is wrong (server returns 401)', async () => {
    vi.spyOn(axios, 'post').mockRejectedValue(
      Object.assign(new Error('Request failed with status code 401'), {
        response: { status: 401 },
      })
    )
    manager.setPinConfigured(true)
    manager.start()
    vi.advanceTimersByTime(120_000)

    const unlocked = await manager.unlock('9999')

    expect(unlocked).toBe(false)
    expect(manager.isLocked()).toBe(true)
  })

  it('blocks sensitive actions while locked, allows them after unlock', async () => {
    const post = vi
      .spyOn(axios, 'post')
      .mockRejectedValueOnce(new Error('401'))
      .mockResolvedValueOnce({ status: 200 } as any)
    manager.setPinConfigured(true)
    manager.start()

    // Unlocked: sensitive action proceeds
    await expect(manager.checkSensitiveAction('send_message')).resolves.toBe(true)

    vi.advanceTimersByTime(120_000)
    expect(manager.isLocked()).toBe(true)

    // Locked: sensitive action is blocked; non-sensitive actions are not
    await expect(manager.checkSensitiveAction('send_message')).resolves.toBe(false)
    await expect(manager.checkSensitiveAction('view_profile')).resolves.toBe(true)

    // Wrong PIN: still blocked
    await manager.unlock('0000')
    await expect(manager.checkSensitiveAction('send_message')).resolves.toBe(false)

    // Correct PIN: action may proceed again
    await manager.unlock('1234')
    await expect(manager.checkSensitiveAction('send_message')).resolves.toBe(true)
  })
})
