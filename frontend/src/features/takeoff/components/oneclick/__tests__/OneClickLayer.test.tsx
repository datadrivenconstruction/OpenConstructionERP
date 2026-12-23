import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { defaultParams, generatePlan } from '../../../lib/oneclick/__tests__/planGen';
import { OneClickLayer, type OneClickLayerProps } from '../OneClickLayer';

const p = { ...defaultParams(3), hatch: false, columns: false, furniture: false, attachedFurniture: false, gridLines: false, noise: false, closet: false, rotateDeg: 0, mirror: false };
const plan = generatePlan(p);

vi.mock('../../../lib/vector/sheet', () => ({
  loadVectorSheet: async () => ({ count: plan.sheet.count, truncated: false, data: plan.sheet }),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_k: string, o?: { defaultValue?: string; defaultValue_one?: string; defaultValue_other?: string; count?: number } & Record<string, unknown>) =>
      (o?.defaultValue ?? (o?.count === 1 ? o?.defaultValue_one : o?.defaultValue_other) ?? _k).replace(/\{\{(\w+)\}\}/g, (_m, n) => String(o?.[n] ?? '')),
  }),
}));

const zoom = 1.5;
const base = (over: Partial<OneClickLayerProps> = {}): OneClickLayerProps => ({
  pdfDoc: { getPage: async () => ({}) as never },
  pageNumber: 1,
  zoom,
  cssWidth: Math.ceil(plan.sheet.width * zoom),
  cssHeight: Math.ceil(plan.sheet.height * zoom),
  scale: { pixelsPerUnit: p.upm, unitLabel: 'm' },
  formatArea: (v) => `${(v / (p.upm * p.upm)).toFixed(1)} m2`,
  existingIds: new Set(),
  onCommitRoom: vi.fn(() => 'id1'),
  onCommitWall: vi.fn(() => 'id2'),
  onCommitAll: vi.fn(),
  onExit: vi.fn(),
  ...over,
});

const click = plan.rooms[0]!.clicks[0]!;
const hoverAt = (cv: HTMLElement) => {
  cv.getBoundingClientRect = () => ({ left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} });
  fireEvent.pointerMove(cv, { clientX: click.x * zoom, clientY: click.y * zoom });
};

describe('OneClickLayer', () => {
  beforeEach(() => {
    HTMLCanvasElement.prototype.getContext = (() => null) as never;
  });

  it('previews the room under the pointer and commits it on click', async () => {
    const props = base();
    render(<OneClickLayer {...props} />);
    const cv = screen.getByLabelText('One-click room detection');
    await screen.findByText('Click inside a room');
    hoverAt(cv);
    const area = plan.rooms[0]!.areaM2;
    await waitFor(() => expect(screen.getByRole('status').textContent).toMatch(new RegExp(`${area.toFixed(1)}`)));
    expect(screen.getByRole('status').textContent).toContain('Click or Enter to add');
    const text = screen.getByRole('status').textContent ?? '';
    expect(text).not.toMatch(/\(s\)/);
    expect(text).toMatch(/\d+ door openings? closed/);
    expect(screen.getByRole('status').querySelectorAll('li svg').length).toBeGreaterThan(0);
    fireEvent.click(cv, { clientX: click.x * zoom, clientY: click.y * zoom });
    expect(props.onCommitRoom).toHaveBeenCalledTimes(1);
    const room = (props.onCommitRoom as ReturnType<typeof vi.fn>).mock.calls[0]![0];
    expect(room.outer.length).toBeGreaterThanOrEqual(4);
  });

  it('does not add the same room twice while it is still on the page', async () => {
    const props = base({ existingIds: new Set(['id1']) });
    render(<OneClickLayer {...props} />);
    const cv = screen.getByLabelText('One-click room detection');
    await screen.findByText('Click inside a room');
    hoverAt(cv);
    await waitFor(() => expect(screen.getByRole('status')).toBeTruthy());
    fireEvent.click(cv, { clientX: click.x * zoom, clientY: click.y * zoom });
    fireEvent.click(cv, { clientX: click.x * zoom, clientY: click.y * zoom });
    expect(props.onCommitRoom).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Already measured'));
  });

  it('keyboard: Enter commits, G toggles doors, Shift+A proposes all, Esc exits', async () => {
    const props = base();
    render(<OneClickLayer {...props} />);
    const cv = screen.getByLabelText('One-click room detection');
    await screen.findByText('Click inside a room');
    hoverAt(cv);
    // The status region exists before the hovered room is detected; Enter only commits once the preview is shown.
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Click or Enter to add'));
    fireEvent.keyDown(window, { key: 'Enter' });
    expect(props.onCommitRoom).toHaveBeenCalledTimes(1);

    expect(screen.getByText('doors closed')).toBeTruthy();
    fireEvent.keyDown(window, { key: 'g' });
    expect(screen.getByText('doors open')).toBeTruthy();
    fireEvent.keyDown(window, { key: 'g' });

    fireEvent.keyDown(window, { key: 'A', shiftKey: true });
    await waitFor(() => expect(props.onCommitAll).toHaveBeenCalledTimes(1));
    const all = (props.onCommitAll as ReturnType<typeof vi.fn>).mock.calls[0]![0] as unknown[];
    expect(all.length).toBeGreaterThanOrEqual(plan.rooms.length - 1);

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(props.onExit).toHaveBeenCalled();
  });

  it('Enter pressed the moment the preview appears commits that room', async () => {
    const props = base();
    render(<OneClickLayer {...props} />);
    const cv = screen.getByLabelText('One-click room detection');
    await screen.findByText('Click inside a room');
    // A MutationObserver runs between the DOM commit and React's passive effects: the earliest a key can arrive.
    const pressed = new Promise<void>((resolve) => {
      const seen = new MutationObserver(() => {
        if (!screen.queryByText('Click or Enter to add')) return;
        seen.disconnect();
        fireEvent.keyDown(window, { key: 'Enter' });
        resolve();
      });
      seen.observe(document.body, { childList: true, subtree: true });
    });
    // outside act(), as in a browser: act() would flush the effects before the observer runs
    const env = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
    const wasAct = env.IS_REACT_ACT_ENVIRONMENT;
    env.IS_REACT_ACT_ENVIRONMENT = false;
    try {
      hoverAt(cv);
      await pressed;
    } finally {
      env.IS_REACT_ACT_ENVIRONMENT = wasAct;
    }
    expect(props.onCommitRoom).toHaveBeenCalledTimes(1);
  });

  it('arrow keys move the virtual cursor so the layer works without a mouse', async () => {
    const props = base();
    render(<OneClickLayer {...props} />);
    await screen.findByText('Click inside a room');
    await act(async () => {
      fireEvent.keyDown(window, { key: 'ArrowRight' });
    });
    await waitFor(() => expect(screen.queryByRole('status')).toBeTruthy());
  });

  it('shows an empty state for a page without vector linework', async () => {
    const mod = await import('../../../lib/vector/sheet');
    const spy = vi.spyOn(mod, 'loadVectorSheet').mockResolvedValueOnce({ count: 0, truncated: false, data: plan.sheet } as never);
    render(<OneClickLayer {...base()} />);
    await screen.findByText('No vector linework on this page');
    spy.mockRestore();
  });
});
