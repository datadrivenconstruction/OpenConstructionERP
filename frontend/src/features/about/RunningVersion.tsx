// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Which version this server is running, next to the one installed on disk.
 *
 * An upgrade made outside the app (pip in another terminal, an installer, a
 * second launcher) leaves the old process serving until it restarts, which
 * reads as "the upgrade did nothing". Shown only when the two differ, so a
 * healthy install adds no line.
 */

import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { apiGet } from '@/shared/lib/api';

interface VersionInfo {
  running_version: string;
  installed_version: string;
  restart_required: boolean;
}

export function RunningVersion() {
  const { t } = useTranslation();
  const { data } = useQuery<VersionInfo>({
    queryKey: ['system-version-info'],
    queryFn: () => apiGet<VersionInfo>('/system/version-info'),
    retry: false,
    staleTime: 60_000,
  });

  if (!data || !data.restart_required) return null;
  return (
    <p role="status" data-testid="restart-required" className="mt-2 text-xs text-semantic-warning">
      {t('about.restart_required', {
        defaultValue:
          'The server is still running v{{running}}, but v{{installed}} is installed. Close every running instance and start the app again to use the new version.',
        running: data.running_version,
        installed: data.installed_version,
      })}
    </p>
  );
}
