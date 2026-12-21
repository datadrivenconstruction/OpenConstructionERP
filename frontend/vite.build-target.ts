/**
 * Browser floor for every bundle, including the MapLibre worker.
 *
 * Vite 6's default target (es2020) makes esbuild lower `a ||= b` while
 * minifying, and it emits an undeclared variable for it (`a||(e=[])`). That
 * broke the MapLibre worker with "ReferenceError: e is not defined" (#869).
 * Keep the floor at ES2021 or above.
 */
export const BUILD_TARGET = ['es2021', 'chrome87', 'edge88', 'firefox79', 'safari14'];
