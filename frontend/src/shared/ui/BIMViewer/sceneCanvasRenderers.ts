// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

/**
 * Canvases of live 3D scenes with a synchronous render. A screen capture calls
 * it right before `drawImage`, because a WebGL canvas that is not preserving
 * its buffer reads back blank. Kept apart from SceneManager so the chat does
 * not pull in the 3D engine.
 */
export const sceneCanvasRenderers = new WeakMap<HTMLCanvasElement, () => void>();
