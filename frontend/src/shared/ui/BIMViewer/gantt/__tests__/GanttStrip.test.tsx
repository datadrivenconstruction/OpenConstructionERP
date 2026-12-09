import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { GanttStrip } from '../GanttStrip';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? _k,
    i18n: { dir: () => (document.documentElement.dir === 'rtl' ? 'rtl' : 'ltr') },
  }),
}));

const D = (s: string) => Date.parse(s);
const acts = [
  { id: 'a', name: 'Foundations', start_date: '2026-01-01', end_date: '2026-01-31' },
  { id: 'b', name: 'Walls', start_date: '2026-02-01', end_date: '2026-02-28' },
];
const links = new Map<string, readonly string[]>([['e1', ['a']], ['e2', ['b']], ['e3', ['b']]]);

function setup(over: Partial<React.ComponentProps<typeof GanttStrip>> = {}) {
  const onSeek = vi.fn();
  const onIsolate = vi.fn();
  render(
    <GanttStrip
      activities={acts}
      elementToActivities={links}
      startMs={D('2026-01-01')}
      endMs={D('2026-02-28')}
      currentMs={D('2026-01-15')}
      onSeek={onSeek}
      selectedElementIds={[]}
      onIsolate={onIsolate}
      {...over}
    />,
  );
  return { onSeek, onIsolate };
}

describe('GanttStrip', () => {
  it('colours bars by status at the cursor date and draws the cursor', () => {
    setup();
    const bars = screen.getAllByTestId('bim-4d-gantt-bar');
    expect(bars.map((b) => b.dataset.status)).toEqual(['in_progress', 'not_started']);
    expect(screen.getByTestId('bim-4d-gantt-cursor')).toBeTruthy();
  });

  it('click isolates the bar elements and jumps the date', () => {
    const { onSeek, onIsolate } = setup();
    fireEvent.click(screen.getAllByTestId('bim-4d-gantt-bar')[1]!);
    expect(onSeek).toHaveBeenCalledWith(D('2026-02-01'));
    expect(onIsolate).toHaveBeenCalledWith(['e2', 'e3']);
  });

  it('keyboard moves the active bar and Enter activates it', () => {
    const { onSeek, onIsolate } = setup();
    const list = screen.getByTestId('bim-4d-gantt-list');
    fireEvent.keyDown(list, { key: 'ArrowDown' });
    fireEvent.keyDown(list, { key: 'Enter' });
    expect(onSeek).toHaveBeenCalledWith(D('2026-02-01'));
    expect(onIsolate).toHaveBeenCalledWith(['e2', 'e3']);
  });

  it('selected elements highlight their bars', () => {
    setup({ selectedElementIds: ['e1'] });
    const [a, b] = screen.getAllByTestId('bim-4d-gantt-bar');
    expect(a!.getAttribute('aria-selected')).toBe('true');
    expect(b!.getAttribute('aria-selected')).toBe('false');
  });

  it('zoom keys narrow the view and the fit button restores it', () => {
    setup();
    const fit = screen.getByTestId('bim-4d-gantt-fit') as HTMLButtonElement;
    expect(fit.disabled).toBe(true);
    fireEvent.keyDown(screen.getByTestId('bim-4d-gantt-list'), { key: '+' });
    expect(fit.disabled).toBe(false);
    fireEvent.click(fit);
    expect(fit.disabled).toBe(true);
  });

  it('mounts only the visible rows for 5000 activities', () => {
    const many = Array.from({ length: 5000 }, (_, i) => ({
      id: `n${i}`, name: `N${i}`, start_date: '2026-01-01', end_date: '2026-02-28',
    }));
    setup({ activities: many, elementToActivities: new Map() });
    expect(screen.getAllByTestId('bim-4d-gantt-bar').length).toBeLessThan(20);
  });

  it('flips the cursor to the inline-start side logically in RTL', () => {
    document.documentElement.dir = 'rtl';
    setup();
    const style = (screen.getByTestId('bim-4d-gantt-cursor') as HTMLElement).style;
    expect(style.insetInlineStart).not.toBe('');
    document.documentElement.dir = 'ltr';
  });

  it('ctrl+wheel zoom is cancelable (non-passive listener)', () => {
    setup();
    const track = screen.getByTestId('bim-4d-gantt-list').parentElement!;
    const ev = new WheelEvent('wheel', { ctrlKey: true, deltaY: -100, bubbles: true, cancelable: true });
    track.dispatchEvent(ev);
    expect(ev.defaultPrevented).toBe(true);
  });
});
