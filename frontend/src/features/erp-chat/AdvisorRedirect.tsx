// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { Navigate, useLocation } from 'react-router-dom';

/** /advisor is a mode of the one chat; links with ?q= and ?region= keep working. */
export function AdvisorRedirect() {
  const params = new URLSearchParams(useLocation().search);
  params.set('mode', 'advisor');
  return <Navigate to={`/chat?${params.toString()}`} replace />;
}
