// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useState } from 'react';
import { Navigate, useLocation, useParams } from 'react-router-dom';
import { fetchTender, resolveLegacyTender, tenderCardPath, tenderEditPath, tenderWorkspacePath } from './api';

/**
 * The old /tendering and /rfq-bidding addresses. /tendering is the tender
 * workspace, so it opens there (on the named package when ``?package=`` is
 * given). An old RFQ link that named one RFQ opens that tender's card; any
 * other lands on the Tenders list filtered to where it came from.
 */
export function LegacyTenderRedirect({ source }: { source: 'tendering' | 'rfq_bidding' }) {
  const { search } = useLocation();
  const { projectId } = useParams<{ projectId?: string }>();
  if (source === 'tendering') {
    return <Navigate to={tenderWorkspacePath(new URLSearchParams(search).get('package'))} replace />;
  }
  return <LegacyRfqRedirect search={search} projectId={projectId} />;
}

function LegacyRfqRedirect({ search, projectId }: { search: string; projectId?: string }) {
  const legacyId = new URLSearchParams(search).get('rfq');
  const list = `${projectId ? `/projects/${projectId}` : ''}/tenders?source=rfq_bidding`;
  const [target, setTarget] = useState<string | null>(legacyId ? null : list);

  useEffect(() => {
    if (!legacyId) return;
    let live = true;
    resolveLegacyTender('oe_rfq_rfq', legacyId)
      .then((r) => live && setTarget(tenderCardPath(r.package_id)))
      .catch(() => live && setTarget(list));
    return () => {
      live = false;
    };
  }, [legacyId, list]);

  return target ? <Navigate to={target} replace /> : null;
}

/**
 * ``/tenders/<id>/edit``: the workspace of the module that holds the tender.
 * An id the tenders register does not know is taken as a workspace package id.
 */
export function TenderEditRedirect() {
  const { tenderId = '' } = useParams<{ tenderId: string }>();
  const [target, setTarget] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    fetchTender(tenderId)
      .then((d) => live && setTarget(tenderEditPath({ ...d, id: d.package.id, project_id: d.package.project_id })))
      .catch(() => live && setTarget(tenderWorkspacePath(tenderId)));
    return () => {
      live = false;
    };
  }, [tenderId]);

  return target ? <Navigate to={target} replace /> : null;
}
