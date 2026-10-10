import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useCreateNeed } from '@/hooks/useNeeds';
import { useCommunity } from '@/contexts/CommunityContext';
import { useAuth } from '@/contexts/AuthContext';
import { Card } from '@/components/Card';
import { Button } from '@/components/Button';
import { ErrorMessage } from '@/components/ErrorMessage';
import { VisibilitySelector } from '@/components/VisibilitySelector';
import { COMMON_UNITS, COMMON_LOCATIONS } from '@/utils/categories';
import { ArrowLeft, Heart } from 'lucide-react';

export function CreateNeedPage() {
  const navigate = useNavigate();
  const createNeed = useCreateNeed();
  const { currentCommunity } = useCommunity();
  const { user, isAuthenticated, loading } = useAuth();

  // Redirect to login if not authenticated
  useEffect(() => {
    if (!loading && !isAuthenticated) {
      navigate('/login?redirect=/create-need');
    }
  }, [loading, isAuthenticated, navigate]);

  // Don't render form if not authenticated
  if (loading) {
    return <div className="max-w-2xl mx-auto p-8 text-center">Loading...</div>;
  }

  if (!isAuthenticated || !user) {
    return null; // Redirect will handle this
  }

  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [photo, setPhoto] = useState<File | null>(null);
  const [photoPreview, setPhotoPreview] = useState<string>('');
  const [quantity, setQuantity] = useState('');
  const [unit, setUnit] = useState('kg');
  const [location, setLocation] = useState('');
  const [availableFrom, setAvailableFrom] = useState('');
  const [availableUntil, setAvailableUntil] = useState('');
  const [visibility, setVisibility] = useState<'my_cell' | 'my_community' | 'trusted_network' | 'anyone_local' | 'network_wide'>('trusted_network');
  const [errors, setErrors] = useState<string[]>([]);

  // Optional community notice (not blocking)
  const showCommunityNotice = !currentCommunity;

  const handlePhotoChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      setPhoto(file);
      const reader = new FileReader();
      reader.onloadend = () => {
        setPhotoPreview(reader.result as string);
      };
      reader.readAsDataURL(file);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrors([]);

    // Simple validation
    if (!title.trim()) {
      setErrors(['Please provide a title']);
      return;
    }

    if (!quantity || parseFloat(quantity) <= 0) {
      setErrors(['Please provide a valid quantity']);
      return;
    }

    // Validate date range
    if (availableFrom && availableUntil) {
      const fromDate = new Date(availableFrom);
      const untilDate = new Date(availableUntil);

      if (untilDate <= fromDate) {
        setErrors(['"Needed Until" must be after "Needed From"']);
        return;
      }
    }

    try {
      // TODO: Handle photo upload properly
      const photoData = photoPreview ? `\n\n[Photo: ${photoPreview.slice(0, 100)}...]` : '';

      await createNeed.mutateAsync({
        listing_type: 'need',
        agent_id: user.id, // user is guaranteed to exist due to auth check above
        title: title,
        resource_spec_id: title,
        quantity: parseFloat(quantity),
        unit,
        location_id: location || undefined,
        available_from: availableFrom || undefined,
        available_until: availableUntil || undefined,
        description: description + photoData,
        community_id: currentCommunity?.id,
        visibility,
      });

      navigate('/needs');
    } catch (error) {
      setErrors(['Failed to create need. Please try again.']);
    }
  };

  return (
    <div className="max-w-2xl mx-auto space-y-6">
      {/* Header */}
      <div>
        <button
          onClick={() => navigate(-1)}
          className="flex items-center gap-2 text-gray-600 hover:text-gray-900 mb-4"
        >
          <ArrowLeft className="w-4 h-4" />
          Back
        </button>
        <h1 className="text-3xl font-bold text-gray-900">Express a Need</h1>
        <p className="text-gray-600 mt-1">Let the community know what you need</p>
      </div>

      {/* Form */}
      <Card>
        <form onSubmit={handleSubmit} className="space-y-6">
          {showCommunityNotice && (
            <div className="bg-blue-50 border-l-4 border-blue-500 p-4 rounded">
              <div className="flex items-start gap-3">
                <Heart className="w-5 h-5 text-blue-600 flex-shrink-0 mt-0.5" />
                <div>
                  <h3 className="font-semibold text-blue-900 mb-1">Posting on your own</h3>
                  <p className="text-sm text-blue-800 mb-2">
                    You're not in a community yet. Your need will be visible to everyone on the network.
                  </p>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => navigate('/communities')}
                      className="text-sm text-blue-700 hover:text-blue-900 underline"
                    >
                      Browse communities
                    </button>
                    <span className="text-blue-400">•</span>
                    <button
                      type="button"
                      onClick={() => navigate('/communities/create')}
                      className="text-sm text-blue-700 hover:text-blue-900 underline"
                    >
                      Create a community
                    </button>
                  </div>
                </div>
              </div>
            </div>
          )}

          {errors.length > 0 && (
            <ErrorMessage message={errors.join(', ')} />
          )}

          {/* Simple Need Entry */}
          <div className="space-y-4">
            <h3 className="font-semibold text-gray-900">What do you need?</h3>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-2">
                Title *
              </label>
              <input
                type="text"
                name="title"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g., Gardening Tools, Help Moving Furniture, Winter Coat"
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
                required
              />
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-2">
                Description
              </label>
              <textarea
                name="description"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={4}
                placeholder="Tell us more about what you need... why you need it, what it's for, any specific requirements..."
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
              />
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-2">
                Photo (optional)
              </label>
              <input
                type="file"
                accept="image/*"
                onChange={handlePhotoChange}
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
              />
              <p className="text-xs text-gray-500 mt-1">
                Upload a reference photo if helpful
              </p>
              {photoPreview && (
                <div className="mt-3">
                  <img
                    src={photoPreview}
                    alt="Preview"
                    className="max-w-xs rounded-lg border-2 border-blue-300"
                  />
                </div>
              )}
            </div>
          </div>

          {/* Quantity */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-2">
                Quantity *
              </label>
              <input
                type="number"
                step="0.01"
                min="0"
                value={quantity}
                onChange={(e) => setQuantity(e.target.value)}
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
                required
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-2">
                Unit *
              </label>
              <select
                value={unit}
                onChange={(e) => setUnit(e.target.value)}
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
                required
              >
                {COMMON_UNITS.map((u) => (
                  <option key={u} value={u}>
                    {u}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Location */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-2">
              Location
            </label>
            <select
              value={location}
              onChange={(e) => setLocation(e.target.value)}
              className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
            >
              <option value="">No specific location</option>
              {COMMON_LOCATIONS.map((loc) => (
                <option key={loc} value={loc}>
                  {loc}
                </option>
              ))}
            </select>
          </div>

          {/* Availability */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-2">
                Needed From
              </label>
              <input
                type="date"
                value={availableFrom}
                onChange={(e) => setAvailableFrom(e.target.value)}
                min={new Date().toISOString().split('T')[0]}
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
              />
              <p className="text-xs text-gray-500 mt-1">When do you need this by?</p>
            </div>
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-2">
                Needed Until
              </label>
              <input
                type="date"
                value={availableUntil}
                onChange={(e) => setAvailableUntil(e.target.value)}
                min={availableFrom || new Date().toISOString().split('T')[0]}
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
              />
              <p className="text-xs text-gray-500 mt-1">Deadline for this need</p>
            </div>
          </div>

          {/* Visibility */}
          <VisibilitySelector
            value={visibility}
            onChange={(val) => setVisibility(val as any)}
          />

          {/* Actions */}
          <div className="flex gap-3">
            <Button
              type="button"
              variant="secondary"
              onClick={() => navigate(-1)}
              className="flex-1"
            >
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={createNeed.isPending}
              className="flex-1"
            >
              {createNeed.isPending ? 'Creating...' : 'Express Need'}
            </Button>
          </div>
        </form>
      </Card>
    </div>
  );
}
