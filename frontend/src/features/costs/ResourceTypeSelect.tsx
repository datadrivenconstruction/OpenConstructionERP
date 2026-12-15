import { useTranslation } from 'react-i18next';
import { RESOURCE_TYPES, resourceTypeLabel, type ResourceType } from './resourceTypes';

interface Props {
  value: ResourceType | '';
  onChange: (value: ResourceType | '') => void;
  id?: string;
}

/** Resource type picker used by the create and edit cost item dialogs. */
export function ResourceTypeSelect({ value, onChange, id }: Props) {
  const { t } = useTranslation();
  return (
    <div>
      <label className="oe-label" htmlFor={id}>
        {t('costs.resource_type_field_label', { defaultValue: 'Resource type' })}
        <span className="text-content-quaternary ml-1">({t('costs.optional', 'optional')})</span>
      </label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value as ResourceType | '')}
        className="oe-select w-full"
      >
        <option value="">{t('costs.resource_type_unset', { defaultValue: 'Not set' })}</option>
        {RESOURCE_TYPES.map((rt) => (
          <option key={rt} value={rt}>
            {resourceTypeLabel(t, rt)}
          </option>
        ))}
      </select>
      <p className="text-2xs text-content-tertiary mt-1">
        {t('costs.resource_type_field_hint', {
          defaultValue: 'Labor, material or equipment. It is carried into bid schedule lines and cost reports.',
        })}
      </p>
    </div>
  );
}
