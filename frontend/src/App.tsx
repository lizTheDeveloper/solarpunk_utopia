import { Routes, Route } from 'react-router-dom'
import { useEffect, useState } from 'react'
import { Toaster } from 'sonner'
import { AuthProvider } from './contexts/AuthContext'
import { CommunityProvider } from './contexts/CommunityContext'
import { Layout } from './components/Layout'
import SecurityLock from './components/SecurityLock'
import ProtectedRoute from './components/ProtectedRoute'
import NodeConfigGuard from './components/NodeConfigGuard'
import LoginPage from './pages/LoginPage'
import NodeConfigPage from './pages/NodeConfigPage'
import { HomePage } from './pages/HomePage'
import { OffersPage } from './pages/OffersPage'
import { NeedsPage } from './pages/NeedsPage'
import { CreateOfferPage } from './pages/CreateOfferPage'
import { CreateNeedPage } from './pages/CreateNeedPage'
import { EditOfferPage } from './pages/EditOfferPage'
import { EditNeedPage } from './pages/EditNeedPage'
import { ExchangesPage } from './pages/ExchangesPage'
import { DiscoveryPage } from './pages/DiscoveryPage'
import { NetworkResourcesPage } from './pages/NetworkResourcesPage'
import { KnowledgePage } from './pages/KnowledgePage'
import { NetworkPage } from './pages/NetworkPage'
import { AgentsPage} from './pages/AgentsPage'
import { EventCreatePage } from './pages/EventCreatePage'
import { EventJoinPage } from './pages/EventJoinPage'
import { CellsPage } from './pages/CellsPage'
import { CellDetailPage } from './pages/CellDetailPage'
import { CreateCellPage } from './pages/CreateCellPage'
import { MessagesPage } from './pages/MessagesPage'
import { MessageThreadPage } from './pages/MessageThreadPage'
import { NewMessagePage } from './pages/NewMessagePage'
import { StewardDashboardPage } from './pages/StewardDashboardPage'
import RapidResponsePage from './pages/RapidResponsePage'
import { CommunitiesPage } from './pages/CommunitiesPage'
import { CreateCommunityPage } from './pages/CreateCommunityPage'
import { OnboardingPage } from './pages/OnboardingPage'
import { CommunityShelfPage } from './pages/CommunityShelfPage'
import { MorePage } from './pages/MorePage'
import { ProfilePage } from './pages/ProfilePage'
import { PowerDynamicsPage } from './pages/PowerDynamicsPage'
import { FridgesPage } from './pages/FridgesPage'
import { FridgePage } from './pages/FridgePage'
import './App.css'

// Import API interceptors to add auth token to requests
import './api/interceptors'

// Import local storage initialization
import { initializeStorage } from './api/adaptive-valueflows'

function App() {
  const [storageReady, setStorageReady] = useState(false);

  useEffect(() => {
    // Initialize local SQLite database for offline-first operation
    initializeStorage()
      .then(() => {
        setStorageReady(true);
        console.log('App storage initialized');
      })
      .catch(error => {
        console.error('Failed to initialize storage:', error);
        // Continue anyway - app can still work with remote API
        setStorageReady(true);
      });
  }, []);

  if (!storageReady) {
    return (
      <div style={{
        display: 'flex',
        justifyContent: 'center',
        alignItems: 'center',
        height: '100vh',
        fontSize: '1.2rem'
      }}>
        Initializing local storage...
      </div>
    );
  }

  return (
    <>
      <Toaster position="top-right" richColors />
      <NodeConfigGuard>
        <AuthProvider>
          <CommunityProvider>
            <Routes>
          {/* Node configuration - must be accessible before anything else */}
          <Route path="/node-config" element={<NodeConfigPage />} />

          {/* Public route - no auth needed */}
          <Route path="/login" element={<LoginPage />} />

          {/* Sharing spots (community fridges, pantries, free tables) are public:
              a QR sign on the fridge opens them without an account. */}
          <Route path="/fridges" element={<FridgesPage />} />
          <Route path="/fridges/:id" element={<FridgePage />} />

          {/* Onboarding route - shown after first login */}
          <Route path="/onboarding" element={<OnboardingPage />} />

          {/* Protected routes - require auth */}
          <Route
            path="/*"
            element={
              <ProtectedRoute>
                <Layout>
                  <Routes>
                    <Route path="/" element={<HomePage />} />
                    <Route path="/offers" element={<OffersPage />} />
                    <Route path="/offers/create" element={<CreateOfferPage />} />
                    <Route path="/offers/:id/edit" element={<EditOfferPage />} />
                    <Route path="/listings/create/offer" element={<CreateOfferPage />} />
                    <Route path="/needs" element={<NeedsPage />} />
                    <Route path="/needs/create" element={<CreateNeedPage />} />
                    <Route path="/needs/:id/edit" element={<EditNeedPage />} />
                    <Route path="/listings/create/need" element={<CreateNeedPage />} />
                    <Route path="/exchanges" element={<ExchangesPage />} />
                    <Route path="/discovery" element={<DiscoveryPage />} />
                    <Route path="/network-resources" element={<NetworkResourcesPage />} />
                    <Route path="/knowledge" element={<KnowledgePage />} />
                    <Route path="/network" element={<NetworkPage />} />
                    <Route path="/agents" element={<AgentsPage />} />
                    <Route path="/events/create" element={<EventCreatePage />} />
                    <Route path="/join/event/:inviteCode" element={<EventJoinPage />} />
                    <Route path="/join/event" element={<EventJoinPage />} />
                    <Route path="/cells" element={<CellsPage />} />
                    <Route path="/cells/create" element={<CreateCellPage />} />
                    <Route path="/cells/:cellId" element={<CellDetailPage />} />
                    <Route path="/messages" element={<MessagesPage />} />
                    <Route path="/messages/new" element={<NewMessagePage />} />
                    <Route path="/messages/:threadId" element={<MessageThreadPage />} />
                    <Route path="/steward" element={<StewardDashboardPage />} />
                    <Route path="/steward/:cellId" element={<StewardDashboardPage />} />
                    <Route path="/rapid-response" element={<RapidResponsePage />} />
                    <Route path="/communities" element={<CommunitiesPage />} />
                    <Route path="/communities/create" element={<CreateCommunityPage />} />
                    <Route path="/community-shelf" element={<CommunityShelfPage />} />
                    <Route path="/more" element={<MorePage />} />
                    <Route path="/profile" element={<ProfilePage />} />
                    <Route path="/power-dynamics" element={<PowerDynamicsPage />} />
                  </Routes>
                </Layout>
              </ProtectedRoute>
            }
          />
            </Routes>
            {/* GAP-108: full-screen lock overlay when the app auto-locks */}
            <SecurityLock />
          </CommunityProvider>
        </AuthProvider>
      </NodeConfigGuard>
    </>
  )
}

export default App
