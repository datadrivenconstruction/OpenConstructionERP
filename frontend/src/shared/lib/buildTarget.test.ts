// @vitest-environment node
// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The minified bundle must keep `||=` working (#869: MapLibre worker threw
 * "e is not defined" because esbuild lowered it for Vite 6's es2020 target).
 */
import { describe, it, expect } from 'vitest';
import { transformSync } from 'esbuild';

import { BUILD_TARGET } from '../../../vite.build-target';

const SRC = `export class A{
  m(k){let t=this.x[k];return t||=this.x[k]=[]}
  n(k){let t=this.y[k];return t||=[]}
  constructor(){this.x={};this.y={}}
}`;

function run(target: string[]): unknown {
  const { code } = transformSync(SRC, { minify: true, target, format: 'iife', globalName: 'M' });
  const A = new Function(`${code};return M.A`)() as new () => { m(k: string): unknown[]; n(k: string): unknown[] };
  const a = new A();
  return [a.m('q'), a.n('q')];
}

describe('build target keeps logical assignment intact', () => {
  it('minified output of ||= runs without ReferenceError', () => {
    expect(run(BUILD_TARGET)).toEqual([[], []]);
  });

});
