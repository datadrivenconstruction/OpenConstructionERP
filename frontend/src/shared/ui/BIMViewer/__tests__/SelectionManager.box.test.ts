// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Box (rectangle) selection through the real SelectionManager + ElementManager
 * (placeholder boxes, real camera maths, no WebGL).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as THREE from 'three';
import { SelectionManager } from '../SelectionManager';
import { ElementManager, type BIMElementData } from '../ElementManager';
import type { SceneManager } from '../SceneManager';

const bb = (x: number) => ({ min_x: x, min_y: 0, min_z: 0, max_x: x + 1, max_y: 1, max_z: 1 });
const ELEMENTS: BIMElementData[] = [
  { id: 'w1', name: 'W1', element_type: 'Walls', discipline: 'architectural', bounding_box: bb(0) },
  { id: 'w2', name: 'W2', element_type: 'Walls', discipline: 'architectural', bounding_box: bb(2) },
  { id: 'w3', name: 'W3', element_type: 'Walls', discipline: 'architectural', bounding_box: bb(4) },
];

function setup() {
  const parent = document.createElement('div');
  const canvas = document.createElement('canvas');
  parent.appendChild(canvas);
  document.body.appendChild(parent);
  const rect = { left: 0, top: 0, right: 100, bottom: 100, width: 100, height: 100, x: 0, y: 0, toJSON() {} } as DOMRect;
  canvas.getBoundingClientRect = () => rect;
  parent.getBoundingClientRect = () => rect;
  Object.defineProperty(canvas, 'clientWidth', { value: 100 });
  Object.defineProperty(canvas, 'clientHeight', { value: 100 });

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100);
  camera.position.set(2.5, 0.5, 10);
  camera.lookAt(2.5, 0.5, 0);
  camera.updateMatrixWorld(true);
  const controls = { enabled: true };
  const sceneManager = {
    renderer: { domElement: canvas },
    camera,
    scene,
    controls,
    requestRender: vi.fn(),
    zoomToFit: vi.fn(),
  } as unknown as SceneManager;
  const elements = new ElementManager(sceneManager);
  elements.loadElements(ELEMENTS, { skipPlaceholders: false });
  scene.updateMatrixWorld(true);
  const onSelectionChange = vi.fn();
  const selection = new SelectionManager(sceneManager, elements, { onSelectionChange });
  return { canvas, parent, controls, elements, selection, onSelectionChange };
}

function ptr(canvas: HTMLCanvasElement, type: string, x: number, y: number, mods: MouseEventInit = {}) {
  canvas.dispatchEvent(new MouseEvent(type, { clientX: x, clientY: y, button: 0, bubbles: true, ...mods }));
}

function drag(
  h: ReturnType<typeof setup>,
  from: [number, number],
  to: [number, number],
  mods: MouseEventInit = {},
) {
  ptr(h.canvas, 'pointerdown', from[0], from[1], mods);
  ptr(h.canvas, 'pointermove', to[0], to[1], mods);
  ptr(h.canvas, 'pointerup', to[0], to[1], mods);
}

beforeEach(() => {
  vi.stubGlobal('requestAnimationFrame', vi.fn(() => 1));
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
});
afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

describe('SelectionManager area pick for the chat', () => {
  it('takes the elements whose centre is inside the outline and keeps the selection as it was', () => {
    const h = setup();
    const rect = (x1: number) => [{ x: 0, y: 0 }, { x: x1, y: 0 }, { x: x1, y: 100 }, { x: 0, y: 100 }];
    // w2 reaches into the first box, but its centre (50 px) does not.
    expect(h.selection.pickIdsInOutline(rect(47))).toEqual(['w1']);
    expect(h.selection.pickIdsInOutline(rect(60)).sort()).toEqual(['w1', 'w2']);
    // A lasso around the right-hand wall only.
    expect(h.selection.pickIdsInOutline([{ x: 60, y: 20 }, { x: 98, y: 50 }, { x: 60, y: 80 }])).toEqual(['w3']);
    expect(h.selection.pickIdsInOutline(rect(3))).toEqual([]);
    expect(h.selection.getSelectedIds()).toEqual([]);
  });
});

describe('SelectionManager box select', () => {
  it('window (left to right) takes only fully enclosed elements', () => {
    const h = setup();
    h.selection.setBoxSelectMode(true);
    drag(h, [0, 0], [50, 100]);
    expect(h.selection.getSelectedIds()).toEqual(['w1']);
  });

  it('crossing (right to left) takes every element the box touches', () => {
    const h = setup();
    h.selection.setBoxSelectMode(true);
    drag(h, [50, 100], [0, 0]);
    expect(h.selection.getSelectedIds().sort()).toEqual(['w1', 'w2']);
  });

  it('a plain drag does not box-select without the toggle, and leaves the camera alone', () => {
    const h = setup();
    drag(h, [0, 0], [100, 100]);
    expect(h.selection.getSelectedIds()).toEqual([]);
    expect(h.controls.enabled).toBe(true);
  });

  it('shift+drag box-selects and adds to the current selection', () => {
    const h = setup();
    h.selection.selectByIds(['w3']);
    drag(h, [0, 0], [50, 100], { shiftKey: true });
    expect(h.selection.getSelectedIds().sort()).toEqual(['w1', 'w3']);
  });

  it('a plain box replaces the selection', () => {
    const h = setup();
    h.selection.setBoxSelectMode(true);
    h.selection.selectByIds(['w3']);
    drag(h, [0, 0], [50, 100]);
    expect(h.selection.getSelectedIds()).toEqual(['w1']);
  });

  it('leaves hidden elements out', () => {
    const h = setup();
    h.elements.hideElements(new Set(['w1']));
    h.selection.setBoxSelectMode(true);
    drag(h, [0, 0], [100, 100]);
    expect(h.selection.getSelectedIds().sort()).toEqual(['w2', 'w3']);
  });

  it('switches the camera controls off only for the drag, and only if it did', () => {
    const h = setup();
    h.selection.setBoxSelectMode(true);
    ptr(h.canvas, 'pointerdown', 0, 0);
    expect(h.controls.enabled).toBe(false);
    ptr(h.canvas, 'pointermove', 60, 60);
    ptr(h.canvas, 'pointerup', 60, 60);
    expect(h.controls.enabled).toBe(true);

    h.controls.enabled = false; // something else (walk mode, a tween) owns them
    drag(h, [0, 0], [60, 60]);
    expect(h.controls.enabled).toBe(false);
  });

  it('draws a solid window and a dashed crossing rectangle, removed afterwards', () => {
    const h = setup();
    h.selection.setBoxSelectMode(true);
    ptr(h.canvas, 'pointerdown', 10, 10);
    ptr(h.canvas, 'pointermove', 60, 60);
    const win = h.parent.querySelector<HTMLElement>('[data-testid="bim-box-select-overlay"]')!;
    expect(win.style.border).toContain('solid');
    ptr(h.canvas, 'pointermove', 5, 5);
    expect(win.style.border).toContain('dashed');
    ptr(h.canvas, 'pointerup', 5, 5);
    expect(h.parent.querySelector('[data-testid="bim-box-select-overlay"]')).toBeNull();
  });

  it('Escape cancels the drag and restores the controls', () => {
    const h = setup();
    h.selection.setBoxSelectMode(true);
    ptr(h.canvas, 'pointerdown', 0, 0);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(h.controls.enabled).toBe(true);
    ptr(h.canvas, 'pointerup', 60, 60);
    expect(h.selection.getSelectedIds()).toEqual([]);
  });

  it('skips the per-element outline above the threshold', () => {
    const h = setup();
    const spy = vi.spyOn(h.selection, 'selectElement');
    h.selection.selectByIds(['w1', 'w2'], { outline: false });
    expect(spy).toHaveBeenCalledWith('w1', false);
  });
});

describe('ElementManager visibility for box select', () => {
  it('reports hidden, isolated and batched-away elements as not visible', () => {
    const h = setup();
    expect(h.elements.getVisibleElementIds().sort()).toEqual(['w1', 'w2', 'w3']);
    h.elements.hideElements(new Set(['w2']));
    expect(h.elements.isElementVisible('w2')).toBe(false);
    h.elements.showAll();
    h.elements.isolate(['w3']);
    expect(h.elements.getVisibleElementIds()).toEqual(['w3']);

    h.elements.showAll();
    const mesh = h.elements.getMesh('w1')!;
    let shown = true;
    (mesh.userData as Record<string, unknown>).batchHandle = {
      batched: { visible: true, parent: null, getVisibleAt: () => shown },
      instanceId: 0,
    };
    mesh.visible = false; // the original of a batched mesh is hidden
    expect(h.elements.isElementVisible('w1')).toBe(true);
    shown = false;
    expect(h.elements.isElementVisible('w1')).toBe(false);
  });

  it('gives a world bounding box', () => {
    const h = setup();
    const b = h.elements.getElementBounds('w2')!;
    expect(b.min.x).toBeCloseTo(2);
    expect(b.max.x).toBeCloseTo(3);
    expect(h.elements.getElementBounds('nope')).toBeNull();
  });
});
