// @ts-nocheck
/**
 * Coordination-workspace additions to FederatedViewerScene: member look, camera state, markers, selection by key.
 *
 * Counter-intuitive design note
 * -----------------------------
 * jsdom has no WebGL context, so we mock ``THREE.WebGLRenderer`` and
 * ``GLTFLoader``. The rest of three.js (``Scene``, ``Group``, ``Mesh``,
 * ``Material``) is pure JS and runs in jsdom unchanged.
 *
 * GLTFLoader mocking strategy:
 *   We mock ``three/examples/jsm/loaders/GLTFLoader.js`` to expose a
 *   ``GLTFLoader`` class whose ``parse(buffer, _path, onLoad, _onError)``
 *   invokes ``onLoad`` with a pre-built scene that the test stages via
 *   ``__setNextGLTF(scene)`` BEFORE calling ``scene.addMember``. This
 *   gives each test full control over the mesh tree, IfcClass userData,
 *   and material count without parsing real GLB bytes.
 */
import {
  describe,
  expect,
  it,
  vi,
  beforeEach,
  afterEach,
} from 'vitest';
import * as THREE from 'three';

/* ── Three.js mocks ─────────────────────────────────────────────────── */

// Track the "next gltf.scene" that GLTFLoader.parse() should yield.
let nextGltfScene: THREE.Group | null = null;
let nextParseError: Error | null = null;
function __setNextGLTF(scene: THREE.Group): void {
  nextGltfScene = scene;
  nextParseError = null;
}
function __setNextGLTFError(err: Error): void {
  nextGltfScene = null;
  nextParseError = err;
}

vi.mock('three/examples/jsm/loaders/GLTFLoader.js', () => {
  class FakeGLTFLoader {
    parse(
      _buffer: ArrayBuffer,
      _path: string,
      onLoad: (gltf: { scene: THREE.Group }) => void,
      onError: (err: Error) => void,
    ): void {
      if (nextParseError) {
        onError(nextParseError);
        return;
      }
      const scene = nextGltfScene ?? new THREE.Group();
      onLoad({ scene });
    }
  }
  return { GLTFLoader: FakeGLTFLoader };
});

vi.mock('three/examples/jsm/controls/OrbitControls.js', () => {
  class FakeOrbitControls {
    target = new THREE.Vector3();
    enableDamping = false;
    dampingFactor = 0;
    rotateSpeed = 0;
    panSpeed = 0;
    zoomSpeed = 0;
    minDistance = 0;
    maxDistance = 0;
    minPolarAngle = 0;
    maxPolarAngle = Math.PI;
    private listeners: Record<string, Array<() => void>> = {};
    constructor(_camera: unknown, _dom: HTMLElement) {}
    update(): boolean {
      return false;
    }
    addEventListener(type: string, cb: () => void): void {
      (this.listeners[type] ??= []).push(cb);
    }
    dispose(): void {}
  }
  return { OrbitControls: FakeOrbitControls };
});

vi.mock('three', async () => {
  const actual = await vi.importActual<typeof import('three')>('three');
  class FakeWebGLRenderer {
    domElement: HTMLCanvasElement;
    shadowMap = { enabled: false };
    toneMapping = 0;
    toneMappingExposure = 1;
    constructor(opts: { canvas?: HTMLCanvasElement } = {}) {
      this.domElement =
        opts.canvas ?? (document.createElement('canvas') as HTMLCanvasElement);
    }
    setPixelRatio(): void {}
    setSize(): void {}
    setClearColor(): void {}
    render(): void {}
    dispose(): void {}
  }
  return {
    ...actual,
    WebGLRenderer: FakeWebGLRenderer,
  };
});

/* ── Helpers ────────────────────────────────────────────────────────── */

function mountCanvas(): HTMLCanvasElement {
  const wrap = document.createElement('div');
  Object.defineProperty(wrap, 'clientWidth', { value: 800, configurable: true });
  Object.defineProperty(wrap, 'clientHeight', {
    value: 600,
    configurable: true,
  });
  const canvas = document.createElement('canvas');
  wrap.appendChild(canvas);
  document.body.appendChild(wrap);
  return canvas;
}

function makeMember(ifcClasses: string[]): THREE.Group {
  const root = new THREE.Group();
  for (const cls of ifcClasses) {
    const geom = new THREE.BoxGeometry(1, 1, 1);
    const mat = new THREE.MeshStandardMaterial({ color: 0x888888 });
    const mesh = new THREE.Mesh(geom, mat);
    mesh.name = `${cls}_001`;
    root.add(mesh);
  }
  return root;
}

// jsdom returns null from canvas.getContext('webgl2'), which the scene's
// canUseWebGL2() guard reads as "no WebGL2" and would make the constructor
// throw WebGLUnavailableError. The WebGLRenderer itself is already mocked, so
// stub getContext to report a usable context for the webgl2 probe and keep the
// happy-path tests exercising the real construction flow.
let _origGetContext: typeof HTMLCanvasElement.prototype.getContext;

// Force-stub rAF so animate() loop does not retain timers across tests.
beforeEach(() => {
  vi.stubGlobal('requestAnimationFrame', (() => 0) as unknown as typeof requestAnimationFrame);
  vi.stubGlobal('cancelAnimationFrame', (() => undefined) as unknown as typeof cancelAnimationFrame);
  _origGetContext = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function getContext(
    this: HTMLCanvasElement,
    contextId: string,
    ...rest: unknown[]
  ) {
    if (contextId === 'webgl2' || contextId === 'webgl') {
      return {} as unknown as RenderingContext;
    }
    return _origGetContext.call(this, contextId, ...rest);
  } as typeof HTMLCanvasElement.prototype.getContext;
  nextGltfScene = null;
  nextParseError = null;
});

afterEach(() => {
  vi.unstubAllGlobals();
  HTMLCanvasElement.prototype.getContext = _origGetContext;
  document.body.innerHTML = '';
});

/* ── Tests ──────────────────────────────────────────────────────────── */

async function sceneWith(ids: Array<[string, string[]]>) {
  const { FederatedViewerScene } = await import('../FederatedViewerScene');
  const scene = new FederatedViewerScene(mountCanvas());
  for (const [id, classes] of ids) {
    __setNextGLTF(makeMember(classes));
    await scene.addMember({
      modelId: id,
      discipline: 'arch',
      glbBuffer: new ArrayBuffer(8),
      originOffset: { x: 0, y: 0, z: 0 },
    });
  }
  return scene;
}

function firstMaterial(scene, id): THREE.Material {
  let mat: THREE.Material | null = null;
  scene.getMemberGroup(id)!.traverse((o) => {
    if (o instanceof THREE.Mesh && !mat) mat = Array.isArray(o.material) ? o.material[0] : o.material;
  });
  return mat!;
}

describe('FederatedViewerScene workspace additions', () => {
  it('applies opacity and colour per member without touching the others', async () => {
    const scene = await sceneWith([['a', ['IfcWall']], ['b', ['IfcDuctSegment']]]);
    scene.setMemberStyle('a', { color: '#ff0000', opacity: 0.4 });
    const a = firstMaterial(scene, 'a') as THREE.MeshStandardMaterial;
    const b = firstMaterial(scene, 'b') as THREE.MeshStandardMaterial;
    expect(a.opacity).toBeCloseTo(0.4);
    expect(a.transparent).toBe(true);
    expect(a.color.getHexString()).toBe('ff0000');
    expect(b.opacity).toBe(1);
    expect(b.transparent).toBe(false);
    scene.dispose();
  });

  it('a style set before the member loads is applied on load', async () => {
    const { FederatedViewerScene } = await import('../FederatedViewerScene');
    const scene = new FederatedViewerScene(mountCanvas());
    scene.setMemberStyle('late', { color: null, opacity: 0.5 });
    __setNextGLTF(makeMember(['IfcWall']));
    await scene.addMember({
      modelId: 'late',
      discipline: 'arch',
      glbBuffer: new ArrayBuffer(8),
      originOffset: { x: 0, y: 0, z: 0 },
    });
    expect((firstMaterial(scene, 'late') as THREE.MeshStandardMaterial).opacity).toBeCloseTo(0.5);
    scene.dispose();
  });

  it('resetting a member to plain restores its original material', async () => {
    const scene = await sceneWith([['a', ['IfcWall']]]);
    const original = firstMaterial(scene, 'a');
    scene.setMemberStyle('a', { color: '#00ff00', opacity: 0.3 });
    expect(firstMaterial(scene, 'a')).not.toBe(original);
    scene.setMemberStyle('a', { color: null, opacity: 1 });
    expect(firstMaterial(scene, 'a')).toBe(original);
    scene.dispose();
  });

  it('keeps member looks when discipline colouring is switched off again', async () => {
    const scene = await sceneWith([['a', ['IfcWall']]]);
    scene.setMemberStyle('a', { color: null, opacity: 0.6 });
    scene.setDisciplineColoringEnabled(true);
    scene.setDisciplineColoringEnabled(false);
    expect((firstMaterial(scene, 'a') as THREE.MeshStandardMaterial).opacity).toBeCloseTo(0.6);
    scene.dispose();
  });

  it('round-trips the camera state exactly', async () => {
    const scene = await sceneWith([['a', ['IfcWall']]]);
    const state = {
      position: { x: 12, y: 7, z: -3 },
      target: { x: 1, y: 2, z: 3 },
      up: { x: 0, y: 1, z: 0 },
      fov: 42,
    };
    scene.setCameraState(state);
    const back = scene.getCameraState();
    expect(back.position).toEqual(state.position);
    expect(back.target).toEqual(state.target);
    expect(back.fov).toBe(42);
    scene.dispose();
  });

  it('selects a mesh by element key and reports how many keys matched', async () => {
    const scene = await sceneWith([['a', ['IfcWall', 'IfcSlab']]]);
    const meshes: THREE.Mesh[] = [];
    scene.getMemberGroup('a')!.traverse((o) => {
      if (o instanceof THREE.Mesh) meshes.push(o);
    });
    meshes[0].userData.element_key = 'GUID-WALL';
    expect(scene.selectByKeys(['GUID-WALL', 'GUID-MISSING'])).toBe(1);
    expect(scene.selectByKeys([])).toBe(0);
    scene.dispose();
  });

  it('shows, replaces and clears markers', async () => {
    const scene = await sceneWith([['a', ['IfcWall']]]);
    scene.setMarkers([
      { id: 'clash:1', kind: 'clash', point: { x: 1, y: 1, z: 1 } },
      { id: 'issue:2', kind: 'issue', point: { x: 2, y: 2, z: 2 }, selected: true },
    ]);
    expect(scene.getMarkerCount()).toBe(2);
    scene.setMarkers([{ id: 'clash:1', kind: 'clash', point: { x: 1, y: 1, z: 1 } }]);
    expect(scene.getMarkerCount()).toBe(1);
    scene.setMarkers([]);
    expect(scene.getMarkerCount()).toBe(0);
    scene.dispose();
  });
});
