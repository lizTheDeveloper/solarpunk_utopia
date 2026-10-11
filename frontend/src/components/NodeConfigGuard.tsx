/**
 * NodeConfigGuard - Ensures the node is configured before showing the app
 *
 * - The node reports configured:false  -> redirect to /node-config
 * - Anything else (network blip, backend down) -> show the app with an
 *   offline banner instead of dumping the person on a config screen.
 */

import { useEffect, useState } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import axios from 'axios';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';

type GuardState = 'checking' | 'ok' | 'needs-config' | 'offline';

interface NodeConfigGuardProps {
  children: React.ReactNode;
}

function OfflineBanner() {
  return (
    <div
      role="status"
      className="w-full bg-amber-50 border-b border-amber-200 text-amber-900 text-center px-4 py-2 text-sm"
    >
      Can't reach your circle right now
    </div>
  );
}

export default function NodeConfigGuard({ children }: NodeConfigGuardProps) {
  const [state, setState] = useState<GuardState>('checking');
  const navigate = useNavigate();
  const location = useLocation();

  useEffect(() => {
    // The config page itself must always be reachable
    if (location.pathname === '/node-config') {
      setState('ok');
      return;
    }

    let cancelled = false;

    const checkNodeConfig = async () => {
      try {
        const response = await axios.get(`${API_URL}/node/config/status`);

        if (cancelled) return;

        if (response.data?.configured === false) {
          // The node really is unconfigured - send them to setup
          setState('needs-config');
          navigate('/node-config', { replace: true });
        } else {
          setState('ok');
        }
      } catch (error) {
        if (cancelled) return;
        console.warn('Could not check node configuration, continuing offline:', error);
        // Network error or backend down: keep the app usable and say so
        setState('offline');
      }
    };

    checkNodeConfig();

    return () => {
      cancelled = true;
    };
  }, [location.pathname, navigate]);

  if (state === 'checking') {
    return (
      <div
        style={{
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          height: '100vh',
          fontSize: '1.2rem',
        }}
      >
        Connecting…
      </div>
    );
  }

  if (state === 'needs-config') {
    return (
      <div
        style={{
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          height: '100vh',
          fontSize: '1.2rem',
        }}
      >
        Setting up this device…
      </div>
    );
  }

  return (
    <>
      {state === 'offline' && <OfflineBanner />}
      {children}
    </>
  );
}
