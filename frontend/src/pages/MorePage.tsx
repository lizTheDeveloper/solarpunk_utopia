import { Link } from 'react-router-dom';
import {
  Bot,
  BookOpen,
  Radio,
  Scale,
  Siren,
  Users,
  ArrowLeftRight,
  Search,
  HeartHandshake,
  ChevronRight,
} from 'lucide-react';
import { CommunitySelector } from '../components/CommunitySelector';

const moreLinks = [
  {
    path: '/agents',
    label: 'AI Helpers',
    icon: Bot,
    description: 'Helpers that match offers with needs',
  },
  {
    path: '/knowledge',
    label: 'Knowledge',
    icon: BookOpen,
    description: 'Learn and share with neighbors',
  },
  {
    path: '/network',
    label: 'Network',
    icon: Radio,
    description: 'How your mesh is doing',
  },
  {
    path: '/power-dynamics',
    label: 'Power dynamics',
    icon: Scale,
    description: 'Keeping power shared in the community',
  },
  {
    path: '/cells',
    label: 'Groups',
    icon: Users,
    description: 'Connect with your local group',
  },
  {
    path: '/exchanges',
    label: 'Exchanges',
    icon: ArrowLeftRight,
    description: 'Your active exchanges',
  },
  {
    path: '/discovery',
    label: 'Search',
    icon: Search,
    description: 'Find offers and needs',
  },
  {
    path: '/communities',
    label: 'Communities',
    icon: HeartHandshake,
    description: 'See and manage communities',
  },
];

export function MorePage() {
  return (
    <div className="max-w-2xl mx-auto space-y-6">
      <h1 className="text-2xl sm:text-3xl font-bold text-gray-900">More</h1>

      {/* Emergency - always one tap away */}
      <Link
        to="/rapid-response"
        className="block bg-red-600 hover:bg-red-700 text-white rounded-xl p-4 transition-colors"
      >
        <div className="flex items-center gap-3">
          <Siren className="w-6 h-6 flex-shrink-0" aria-hidden="true" />
          <div className="min-w-0">
            <p className="font-semibold">Need help right now?</p>
            <p className="text-sm text-red-100">Reach the rapid response team</p>
          </div>
        </div>
      </Link>

      {/* Your community */}
      <div className="bg-white border border-gray-200 rounded-lg p-4">
        <h2 className="text-sm font-medium text-gray-700 mb-2">Your community</h2>
        <CommunitySelector />
      </div>

      <div className="bg-white border border-gray-200 rounded-lg divide-y divide-gray-100">
        {moreLinks.map((link) => (
          <Link
            key={link.path}
            to={link.path}
            className="flex items-center gap-3 p-4 hover:bg-gray-50 transition-colors"
          >
            <link.icon className="w-5 h-5 text-gray-500 flex-shrink-0" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="font-medium text-gray-900">{link.label}</p>
              <p className="text-sm text-gray-500 truncate">{link.description}</p>
            </div>
            <ChevronRight className="w-4 h-4 text-gray-400 flex-shrink-0" aria-hidden="true" />
          </Link>
        ))}
      </div>
    </div>
  );
}
