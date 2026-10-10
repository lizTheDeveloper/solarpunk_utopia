/**
 * Security Manager - Auto-lock and PIN re-authentication (GAP-108, SAFETY-05)
 *
 * - Auto-locks the app after 120 seconds of inactivity (FRAUD_ABUSE_SAFETY.md)
 * - Unlocking requires the user's PIN, verified server-side (POST /auth/verify-pin)
 * - Sensitive actions are blocked while the app is locked
 *
 * The manager only auto-locks once the user has a PIN on file: locking a
 * device whose user has no PIN would lock the user out with no way to get
 * back in, which is worse than staying unlocked.
 */

import axios from 'axios';

const INACTIVITY_TIMEOUT_MS = 120_000; // 2 minutes (FRAUD_ABUSE_SAFETY.md)
const ACTIVITY_CHECK_INTERVAL_MS = 5_000; // Check every 5 seconds

// Actions that require PIN re-authentication while the app is locked
export const SENSITIVE_ACTIONS = [
  'send_message',
  'create_offer',
  'create_need',
  'view_sanctuary',
  'vouch_for',
  'create_sanctuary',
  'broadcast_message',
  'revoke_vouch',
];

export type LockStateListener = () => void;

export class SecurityManager {
  private lastActivity: number;
  private locked: boolean;
  private running: boolean;
  private pinConfigured: boolean;
  private lockTimeout: ReturnType<typeof setInterval> | null;
  private lockStateListeners: LockStateListener[];
  private activityHandler: () => void;
  private activityEvents: string[];

  constructor() {
    this.lastActivity = Date.now();
    this.locked = false;
    this.running = false;
    this.pinConfigured = false;
    this.lockTimeout = null;
    this.lockStateListeners = [];
    this.activityEvents = ['click', 'keypress', 'scroll', 'touchstart', 'mousemove'];
    this.activityHandler = () => this.recordActivity();
  }

  /** Begin inactivity tracking. Called when the user logs in. */
  start() {
    if (this.running) return;
    this.running = true;
    this.lastActivity = Date.now();
    this.startInactivityTimer();
    this.activityEvents.forEach((event) => {
      document.addEventListener(event, this.activityHandler, { passive: true });
    });
  }

  /** Stop tracking (logout). Also clears any current lock. */
  stop() {
    this.running = false;
    if (this.lockTimeout) {
      clearInterval(this.lockTimeout);
      this.lockTimeout = null;
    }
    this.activityEvents.forEach((event) => {
      document.removeEventListener(event, this.activityHandler);
    });
    if (this.locked) {
      this.locked = false;
      this.notifyListeners();
    }
  }

  /** Whether the user has a PIN on file (enables auto-lock). */
  setPinConfigured(configured: boolean) {
    this.pinConfigured = configured;
  }

  /** Fetch from the backend whether the user has a PIN on file. */
  async fetchPinStatus(): Promise<boolean> {
    const response = await axios.get('/auth/pin-status');
    return response.data.pin_set === true;
  }

  isPinConfigured(): boolean {
    return this.pinConfigured;
  }

  /** Whether inactivity tracking is active. */
  isStarted(): boolean {
    return this.running;
  }

  private startInactivityTimer() {
    this.lockTimeout = setInterval(() => {
      const inactiveDuration = Date.now() - this.lastActivity;
      if (this.pinConfigured && !this.locked && inactiveDuration >= INACTIVITY_TIMEOUT_MS) {
        void this.lock();
      }
    }, ACTIVITY_CHECK_INTERVAL_MS);
  }

  /**
   * Record user activity to reset the inactivity countdown.
   */
  recordActivity() {
    if (this.running) {
      this.lastActivity = Date.now();
    }
  }

  /**
   * Lock the app. The full-screen lock screen (rendered by the app) blocks
   * all routes until unlock() succeeds with the user's PIN.
   */
  async lock() {
    if (this.locked) return;
    this.locked = true;
    this.notifyListeners();
    window.dispatchEvent(new CustomEvent('app-locked'));
  }

  /**
   * Unlock the app. The PIN is verified server-side against the user's
   * stored PIN; the app stays locked on failure.
   */
  async unlock(pin: string): Promise<boolean> {
    if (!this.locked) return true;
    try {
      const response = await axios.post('/auth/verify-pin', { pin });
      if (response.status === 200) {
        this.locked = false;
        this.recordActivity();
        this.notifyListeners();
        window.dispatchEvent(new CustomEvent('app-unlocked'));
        return true;
      }
      return false;
    } catch {
      // 401 = wrong PIN, 400 = no PIN set, network error: stay locked
      return false;
    }
  }

  /**
   * Gate for sensitive actions. Returns true only if the action may
   * proceed now. While locked, sensitive actions are blocked until the
   * user unlocks with their PIN.
   */
  async checkSensitiveAction(action: string): Promise<boolean> {
    if (!SENSITIVE_ACTIONS.includes(action)) {
      return true;
    }
    return !this.locked;
  }

  /**
   * Check if app is currently locked
   */
  isLocked(): boolean {
    return this.locked;
  }

  /**
   * Get time until auto-lock (in milliseconds)
   */
  getTimeUntilLock(): number {
    const inactiveDuration = Date.now() - this.lastActivity;
    const remaining = INACTIVITY_TIMEOUT_MS - inactiveDuration;
    return Math.max(0, remaining);
  }

  /**
   * Subscribe to lock state changes; returns an unsubscribe function.
   */
  onLockStateChange(callback: LockStateListener): () => void {
    this.lockStateListeners.push(callback);
    return () => {
      this.lockStateListeners = this.lockStateListeners.filter((l) => l !== callback);
    };
  }

  private notifyListeners() {
    this.lockStateListeners.forEach((listener) => listener());
  }

  /**
   * Clean up resources
   */
  destroy() {
    this.stop();
    this.lockStateListeners = [];
  }
}

// Export singleton instance
export const securityManager = new SecurityManager();
