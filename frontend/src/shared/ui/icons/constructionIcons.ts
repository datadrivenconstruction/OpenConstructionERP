// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { createLucideIcon } from 'lucide-react';

/** Dimension line: two witness lines, the line between them, two arrow heads. */
export const LengthIcon = createLucideIcon('OeLength', [
  ['path', { d: 'M3 6v12', key: 'a' }],
  ['path', { d: 'M21 6v12', key: 'b' }],
  ['path', { d: 'M3 12h18', key: 'c' }],
  ['path', { d: 'm7 9-4 3 4 3', key: 'd' }],
  ['path', { d: 'm17 9 4 3-4 3', key: 'e' }],
]);

/** Open chain of straight segments with a node at every click point. */
export const PolylineIcon = createLucideIcon('OePolyline', [
  ['circle', { cx: '4', cy: '18', r: '2', key: 'a' }],
  ['circle', { cx: '9', cy: '7', r: '2', key: 'b' }],
  ['circle', { cx: '15', cy: '16', r: '2', key: 'c' }],
  ['circle', { cx: '20', cy: '6', r: '2', key: 'd' }],
  ['path', { d: 'M4.83 16.18 8.17 8.82', key: 'e' }],
  ['path', { d: 'M10.11 8.66l3.78 5.68', key: 'f' }],
  ['path', { d: 'M15.89 14.21l3.22-6.42', key: 'g' }],
]);
