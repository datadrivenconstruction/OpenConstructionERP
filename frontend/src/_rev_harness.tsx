import React from 'react';
import ReactDOM from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { initialLocaleReady } from './app/i18n';
import './index.css';
import { RevisionWorkspace } from './features/takeoff/revisions/RevisionWorkspace';

const qs = new URLSearchParams(location.search);
if (qs.get('dark') === '1') document.documentElement.classList.add('dark');
if (qs.get('rtl') === '1') document.documentElement.dir = 'rtl';
const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
initialLocaleReady.then(() => {
  ReactDOM.createRoot(document.getElementById('root')!).render(
    <QueryClientProvider client={qc}>
      <RevisionWorkspace open onClose={() => undefined} projectId="p1" fromId="docA" toId="docB" fromLabel="A-101 rev B" toLabel="A-101 rev C" />
    </QueryClientProvider>,
  );
});
