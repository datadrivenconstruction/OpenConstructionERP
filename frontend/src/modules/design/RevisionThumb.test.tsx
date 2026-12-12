import { describe, expect, it } from 'vitest';
import { thumbnailPath, type RevisionView } from './data/revisions';

const rev = (files?: { path: string; role: string }[]) => ({ manifest: { files } }) as Pick<RevisionView, 'manifest'>;

describe('thumbnailPath', () => {
  it('finds the file with role thumbnail', () => {
    expect(thumbnailPath(rev([{ path: 'geometry.glb', role: 'geometry' }, { path: 'preview/t.png', role: 'thumbnail' }]))).toBe('preview/t.png');
  });
  it('is null without a thumbnail or without a file list', () => {
    expect(thumbnailPath(rev([{ path: 'geometry.glb', role: 'geometry' }]))).toBeNull();
    expect(thumbnailPath(rev())).toBeNull();
  });
});
