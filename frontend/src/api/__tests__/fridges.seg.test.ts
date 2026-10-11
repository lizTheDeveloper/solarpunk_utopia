import { describe, it, expect } from 'vitest'
import { seg } from '../fridges'

describe('fridge id path segments', () => {
  it('accepts plain ids', () => {
    expect(seg('3f2b9c1e-aa00-4b1e-9c2d-0123456789ab')).toBe('3f2b9c1e-aa00-4b1e-9c2d-0123456789ab')
  })
  it.each(['..', '../auth/set-password', 'a/b', 'a?x=1', 'a#b', '%2e%2e', ''])('refuses %s', (bad) => {
    expect(() => seg(bad)).toThrow()
  })
})
