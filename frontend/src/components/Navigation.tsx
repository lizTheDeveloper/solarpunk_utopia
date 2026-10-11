import { useEffect, useRef, useState } from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import {
  Home,
  Gift,
  Heart,
  Package,
  MessageCircle,
  User,
  Plus,
  MoreHorizontal,
  Refrigerator,
} from 'lucide-react';
import { clsx } from 'clsx';
import { PRODUCT_NAME } from '@/utils/branding';
import { NotificationBadge } from './NotificationBadge';
import { NotificationDropdown } from './NotificationDropdown';
import { ProposalApprovalModal } from './ProposalApprovalModal';
import { useProposal, useReviewProposal } from '@/hooks/useAgents';
import { useNotifications } from '@/hooks/useNotifications';
import { toast } from 'sonner';

// The everyday navigation - the only items a neighbor needs day to day.
// Everything else lives on the More page.
export const everydayNavItems = [
  { path: '/', label: 'Home', icon: Home },
  { path: '/offers', label: 'Offers', icon: Gift },
  { path: '/needs', label: 'Needs', icon: Heart },
  { path: '/community-shelf', label: 'Shelf', icon: Package },
  { path: '/fridges', label: 'Sharing', icon: Refrigerator },
  { path: '/messages', label: 'Messages', icon: MessageCircle },
  { path: '/profile', label: 'Profile', icon: User },
];

function NewMenu() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();

  useEffect(() => {
    if (!open) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [open]);

  const go = (to: string) => {
    setOpen(false);
    navigate(to);
  };

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-haspopup="menu"
        aria-expanded={open}
        className="flex items-center justify-center gap-1 sm:gap-2 bg-solarpunk-600 text-white px-3 sm:px-4 py-2 rounded-lg hover:bg-solarpunk-700 transition-colors text-sm font-medium h-10 focus:outline-none focus:ring-2 focus:ring-solarpunk-500 focus:ring-offset-2"
      >
        <Plus className="w-4 h-4" aria-hidden="true" />
        <span>New</span>
      </button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 top-full mt-1 w-52 bg-white border border-gray-200 rounded-lg shadow-lg z-50 py-1"
        >
          <button
            type="button"
            role="menuitem"
            onClick={() => go('/offers/create')}
            className="w-full text-left px-4 py-2.5 text-sm text-gray-800 hover:bg-gray-50"
          >
            Share something
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => go('/needs/create')}
            className="w-full text-left px-4 py-2.5 text-sm text-gray-800 hover:bg-gray-50"
          >
            Ask for something
          </button>
        </div>
      )}
    </div>
  );
}

export function Navigation() {
  // Notification system
  const notifications = useNotifications();
  const { data: selectedProposal } = useProposal(notifications.selectedProposalId || '');
  const reviewProposal = useReviewProposal();

  const handleApprove = async (proposalId: string) => {
    try {
      await reviewProposal.mutateAsync({ id: proposalId, action: 'approve' });
      toast.success('Proposal approved successfully');
      notifications.clearSelection();
    } catch (error) {
      console.error('Failed to approve proposal:', error);
      toast.error('Failed to approve proposal');
    }
  };

  const handleReject = async (proposalId: string, reason: string) => {
    try {
      await reviewProposal.mutateAsync({ id: proposalId, action: 'reject', note: reason });
      toast.success('Proposal rejected');
      notifications.clearSelection();
    } catch (error) {
      console.error('Failed to reject proposal:', error);
      toast.error('Failed to reject proposal');
    }
  };

  return (
    <nav className="bg-white border-b border-gray-200 sticky top-0 z-50 shadow-sm" role="navigation" aria-label="Main navigation">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between h-16 gap-2">
          <Link to="/" className="flex items-center gap-2 min-w-0 flex-shrink-0">
            <div className="w-8 h-8 sm:w-10 sm:h-10 bg-gradient-to-br from-solarpunk-400 to-solarpunk-600 rounded-lg flex items-center justify-center flex-shrink-0" aria-hidden="true">
              <Gift className="w-5 h-5 sm:w-6 sm:h-6 text-white" />
            </div>
            <span className="text-base sm:text-xl font-bold text-gray-900 truncate">{PRODUCT_NAME}</span>
          </Link>

          {/* Everyday items - inline on larger screens */}
          <div className="hidden md:flex items-center gap-1" role="navigation" aria-label="Everyday pages">
            {everydayNavItems.map((item) => (
              <NavLink
                key={item.path}
                to={item.path}
                end={item.path === '/'}
                aria-label={`Navigate to ${item.label}`}
                className={({ isActive }) =>
                  clsx(
                    'flex items-center gap-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors focus:outline-none focus:ring-2 focus:ring-solarpunk-500 focus:ring-offset-2',
                    isActive
                      ? 'bg-solarpunk-100 text-solarpunk-800'
                      : 'text-gray-700 hover:bg-gray-100'
                  )
                }
              >
                <item.icon className="w-4 h-4" aria-hidden="true" />
                <span>{item.label}</span>
              </NavLink>
            ))}
          </div>

          <div className="flex items-center gap-1 sm:gap-2 flex-shrink-0">
            {/* Notifications (pending AI suggestions) */}
            <div className="relative flex items-center">
              <NotificationBadge
                count={notifications.pendingCount}
                onClick={notifications.toggle}
                isOpen={notifications.isOpen}
              />
              <NotificationDropdown
                proposals={notifications.proposals}
                isOpen={notifications.isOpen}
                onClose={notifications.close}
                onProposalClick={notifications.selectProposal}
              />
            </div>

            <NewMenu />

            <Link
              to="/more"
              className="flex items-center justify-center gap-1 sm:gap-2 px-3 sm:px-4 py-2 rounded-lg hover:bg-gray-100 transition-colors text-sm font-medium text-gray-700 h-10 focus:outline-none focus:ring-2 focus:ring-solarpunk-500 focus:ring-offset-2"
            >
              <MoreHorizontal className="w-4 h-4" aria-hidden="true" />
              <span>More</span>
            </Link>
          </div>
        </div>

        {/* Everyday items - tab bar on phones, always visible, always one tap */}
        <div className="md:hidden grid grid-cols-7 border-t border-gray-100" role="navigation" aria-label="Everyday pages">
          {everydayNavItems.map((item) => (
            <NavLink
              key={item.path}
              to={item.path}
              end={item.path === '/'}
              className={({ isActive }) =>
                clsx(
                  'flex flex-col items-center justify-center gap-1 py-2 text-[11px] font-medium transition-colors',
                  isActive ? 'text-solarpunk-700' : 'text-gray-500 hover:text-gray-700'
                )
              }
            >
              <item.icon className="w-5 h-5" aria-hidden="true" />
              <span>{item.label}</span>
            </NavLink>
          ))}
        </div>
      </div>

      {/* Proposal Approval Modal */}
      <ProposalApprovalModal
        proposal={selectedProposal || null}
        isOpen={!!notifications.selectedProposalId && !!selectedProposal}
        onClose={notifications.clearSelection}
        onApprove={handleApprove}
        onReject={handleReject}
        isLoading={reviewProposal.isPending}
      />
    </nav>
  );
}
