// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * One text field of a form that saves itself. It follows the server until somebody types, and keeps what was
 * typed until the server holds the same text, so the answer to an earlier save cannot wipe it.
 * `release` lets the next server value in: call it before asking the server to replace the text.
 */
export function useServerField(server: string) {
  const [value, setValue] = useState(server);
  const typed = useRef<string | null>(null);
  useEffect(() => {
    if (typed.current === null || typed.current === server) {
      typed.current = null;
      setValue(server);
    }
  }, [server]);
  const set = useCallback((next: string) => {
    typed.current = next;
    setValue(next);
  }, []);
  const release = useCallback(() => {
    typed.current = null;
  }, []);
  return [value, set, release] as const;
}
