/**
 * CreateCommunityPage - Create a new community
 *
 * Standalone route so "Create a community" links land directly on the form.
 */

import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useCommunity } from '@/contexts/CommunityContext';
import { Card } from '@/components/Card';
import { Button } from '@/components/Button';
import { Plus, ArrowLeft } from 'lucide-react';

export function CreateCommunityPage() {
  const navigate = useNavigate();
  const { createCommunity } = useCommunity();

  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setCreating(true);

    try {
      await createCommunity(name, description || undefined);
      navigate('/communities');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create community');
      setCreating(false);
    }
  };

  return (
    <div className="max-w-xl mx-auto space-y-6">
      <div>
        <button
          onClick={() => navigate(-1)}
          className="flex items-center gap-2 text-gray-600 hover:text-gray-900 mb-4"
        >
          <ArrowLeft className="w-4 h-4" />
          Back
        </button>
        <h1 className="text-3xl font-bold text-gray-900">Create a Community</h1>
        <p className="text-gray-600 mt-1">
          A community is a circle of neighbors who share with each other.
        </p>
      </div>

      <Card>
        <form onSubmit={handleSubmit} className="space-y-4">
          {error && (
            <div className="p-3 bg-red-50 border border-red-200 rounded-lg text-red-700 text-sm">
              {error}
            </div>
          )}

          <div>
            <label htmlFor="community-name" className="block text-sm font-medium text-gray-700 mb-1">
              Community Name *
            </label>
            <input
              type="text"
              id="community-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
              placeholder="e.g., Oak Street Collective"
              className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-green-500 focus:border-green-500"
            />
          </div>

          <div>
            <label htmlFor="community-description" className="block text-sm font-medium text-gray-700 mb-1">
              Description
            </label>
            <textarea
              id="community-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={3}
              placeholder="What is this community about?"
              className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-green-500 focus:border-green-500"
            />
          </div>

          <div className="flex gap-3">
            <Button
              type="button"
              variant="secondary"
              onClick={() => navigate('/communities')}
              className="flex-1"
            >
              Cancel
            </Button>
            <Button type="submit" disabled={creating || !name.trim()} className="flex-1">
              <Plus className="w-4 h-4 mr-2" />
              {creating ? 'Creating...' : 'Create Community'}
            </Button>
          </div>
        </form>
      </Card>
    </div>
  );
}
