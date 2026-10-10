/**
 * SecurityLock - renders the full-screen lock screen whenever
 * SecurityManager reports the app as locked (GAP-108).
 *
 * Mounted once near the app root; when the app auto-locks after inactivity
 * the opaque LockScreen overlay covers and blocks all routes.
 */

import { useEffect, useState } from 'react';
import { securityManager } from '../services/securityManager';
import LockScreen from './LockScreen';

export default function SecurityLock() {
  const [locked, setLocked] = useState(securityManager.isLocked());

  useEffect(() => {
    const unsubscribe = securityManager.onLockStateChange(() => {
      setLocked(securityManager.isLocked());
    });
    return unsubscribe;
  }, []);

  if (!locked) return null;
  return <LockScreen />;
}
