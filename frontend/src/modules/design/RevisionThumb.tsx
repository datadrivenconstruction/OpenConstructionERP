// Design module (ERP side of the design editor link).
/** Preview image of a revision (package role `thumbnail`), read with the session; nothing is drawn when there is none. */

import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { readRevisionFile } from './draftApi';
import { thumbnailPath, type RevisionView } from './data/revisions';

const MIME: Record<string, string> = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp' };

export default function RevisionThumb({ revision }: { revision: RevisionView }) {
  const path = thumbnailPath(revision);
  const { data } = useQuery({
    queryKey: ['design-thumb', revision.revision_id, path],
    queryFn: () => readRevisionFile(revision.revision_id, path as string),
    enabled: path !== null,
    staleTime: Infinity, // a revision's files never change
    retry: false,
  });
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!data || !path) return;
    const ext = path.split('.').pop()?.toLowerCase() ?? '';
    const u = URL.createObjectURL(new Blob([data as BlobPart], { type: MIME[ext] ?? 'image/png' }));
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [data, path]);
  if (!url) return null;
  return <img src={url} alt="" loading="lazy" data-testid="revision-thumb" className="size-12 shrink-0 rounded border border-border-light object-cover" />;
}
