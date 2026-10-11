/**
 * Sharing spot pages are public: a QR sign on the fridge opens them with no
 * account. Signed in, they sit in the normal app layout; signed out, they get
 * a light header with a way to sign in (the full nav would call APIs that
 * need a session).
 */
import { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Gift } from 'lucide-react';
import { Layout } from '@/components/Layout';
import { useAuth } from '@/contexts/AuthContext';
import { PRODUCT_NAME } from '@/utils/branding';

export function SpotShell({ children }: { children: ReactNode }) {
  const { isAuthenticated } = useAuth();
  if (isAuthenticated) return <Layout>{children}</Layout>;
  return (
    <div className="min-h-screen bg-gray-50">
      <header className="bg-white border-b border-gray-200">
        <div className="max-w-3xl mx-auto px-4 h-14 flex items-center justify-between">
          <Link to="/fridges" className="flex items-center gap-2 font-bold text-gray-900">
            <span className="w-8 h-8 bg-gradient-to-br from-solarpunk-400 to-solarpunk-600 rounded-lg flex items-center justify-center" aria-hidden="true">
              <Gift className="w-5 h-5 text-white" />
            </span>
            {PRODUCT_NAME}
          </Link>
          <Link to="/login" className="text-sm font-medium text-solarpunk-700 hover:text-solarpunk-800">
            Sign in
          </Link>
        </div>
      </header>
      <main id="main-content" className="max-w-3xl mx-auto px-4 py-6">
        {children}
      </main>
    </div>
  );
}
