import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ViewerLoadProgress } from '../components/ViewerLoadProgress';
import { downloadPercent, readTextWithProgress } from '../lib/entity-load-progress';

describe('entity load progress', () => {
  it('reports bytes while the body streams and returns the whole text', async () => {
    const enc = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(enc.encode('[{"a":'));
        c.enqueue(enc.encode('1}]'));
        c.close();
      },
    });
    const res = new Response(body, { headers: { 'content-length': '9' } });
    const seen: Array<[number, number]> = [];
    const text = await readTextWithProgress(res, (l, t) => seen.push([l, t]));
    expect(text).toBe('[{"a":1}]');
    expect(seen).toEqual([
      [6, 9],
      [9, 9],
    ]);
  });

  it('gives a percent only when the total is known', () => {
    expect(downloadPercent({ phase: 'download', loaded: 50, total: 200 })).toBe(25);
    expect(downloadPercent({ phase: 'download', loaded: 50, total: 0 })).toBeNull();
    expect(downloadPercent({ phase: 'parse', loaded: 200, total: 200 })).toBeNull();
  });
});

describe('ViewerLoadProgress', () => {
  it('marks download as current with bytes, parse as pending', () => {
    render(<ViewerLoadProgress progress={{ phase: 'download', loaded: 1024, total: 4096 }} />);
    const items = screen.getAllByRole('listitem');
    expect(items[0]!.getAttribute('data-state')).toBe('current');
    expect(items[1]!.getAttribute('data-state')).toBe('pending');
    expect(screen.getByTestId('dwg-load-bytes')).toBeTruthy();
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('25');
  });

  it('ticks download and marks parse current once the bytes are in', () => {
    render(<ViewerLoadProgress progress={{ phase: 'parse', loaded: 4096, total: 4096 }} />);
    const items = screen.getAllByRole('listitem');
    expect(items[0]!.getAttribute('data-state')).toBe('done');
    expect(items[1]!.getAttribute('data-state')).toBe('current');
  });

  it('shows an indeterminate bar before the first byte', () => {
    render(<ViewerLoadProgress progress={null} />);
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBeNull();
  });
});
