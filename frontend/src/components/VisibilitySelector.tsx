import React from 'react';

interface VisibilitySelectorProps {
  value?: string;
  onChange: (value: string) => void;
  helperText?: string;
}

const visibilityOptions = [
  {
    value: 'my_cell',
    label: 'My Circle Only',
    description: 'Only your closest group (5-50 people)',
  },
  {
    value: 'my_community',
    label: 'My Community',
    description: 'Everyone in your community',
  },
  {
    value: 'trusted_network',
    label: 'My Community and Neighbors (Default)',
    description: 'Your community and the communities it connects with',
  },
  {
    value: 'anyone_local',
    label: 'Anyone Nearby',
    description: 'Anyone in your local area',
  },
  {
    value: 'network_wide',
    label: 'Everyone on the Network',
    description: 'Anyone in the network',
  },
];

export const VisibilitySelector: React.FC<VisibilitySelectorProps> = ({
  value = 'trusted_network',
  onChange,
  helperText,
}) => {
  return (
    <div>
      <label className="block text-sm font-medium text-gray-700 mb-2">
        Who can see this?
      </label>
      <select
        value={value}
        onChange={(e: React.ChangeEvent<HTMLSelectElement>) => onChange(e.target.value)}
        className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-solarpunk-500 focus:border-solarpunk-500"
      >
        {visibilityOptions.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label} - {option.description}
          </option>
        ))}
      </select>
      {helperText && (
        <p className="mt-1 text-sm text-gray-500">{helperText}</p>
      )}
      {!helperText && (
        <p className="mt-1 text-sm text-gray-500">
          This controls who can discover and see your listing. You're always in control.
        </p>
      )}
    </div>
  );
};
