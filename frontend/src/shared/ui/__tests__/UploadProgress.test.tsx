// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The shared upload card: real bytes while sending, honest indeterminate bar
// while the server works, the reason and a retry when it fails.

import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { UploadProgress } from '../UploadProgress';

describe('UploadProgress', () => {
  it('shows real bytes, percent, speed and time left while uploading, with cancel', () => {
    const onCancel = vi.fn();
    render(
      <UploadProgress
        filename="plan.pdf"
        phase="uploading"
        loaded={512 * 1024}
        total={2 * 1024 * 1024}
        speedBps={256 * 1024}
        etaS={6}
        onCancel={onCancel}
      />,
    );
    const bar = screen.getByRole('progressbar');
    expect(bar.getAttribute('aria-valuenow')).toBe('25');
    expect(bar.getAttribute('aria-valuemin')).toBe('0');
    expect(bar.getAttribute('aria-valuemax')).toBe('100');
    const status = screen.getByTestId('upload-progress-status').textContent ?? '';
    expect(status).toContain('KB');
    expect(status).toContain('/s');
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
    expect(onCancel).toHaveBeenCalled();
  });

  it('never invents a percent while the server is processing', () => {
    render(
      <UploadProgress
        filename="plan.pdf"
        phase="processing"
        startedAt={Date.now() - 65_000}
        stages={[{ id: 'parse', label: 'Reading pages and text' }]}
        currentStage="parse"
      />,
    );
    const bar = screen.getByRole('progressbar');
    expect(bar.hasAttribute('aria-valuenow')).toBe(false);
    expect(screen.getByTestId('upload-progress-indeterminate')).toBeTruthy();
    const status = screen.getByTestId('upload-progress-status').textContent ?? '';
    expect(status).toContain('Reading pages and text');
    expect(status).toContain('Working for');
    expect(status).not.toMatch(/\d+%/);
  });

  it('uses a real processing percent only when one is given', () => {
    render(<UploadProgress filename="m.ifc" phase="processing" processingPercent={40} startedAt={Date.now()} />);
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('40');
  });

  it('says why it failed and offers a retry', () => {
    const onRetry = vi.fn();
    render(<UploadProgress filename="a.pdf" phase="error" error="This PDF is password-protected" onRetry={onRetry} />);
    expect(screen.getByRole('alert').textContent).toContain('password-protected');
    fireEvent.click(screen.getByRole('button', { name: /retry/i }));
    expect(onRetry).toHaveBeenCalled();
  });

  it('shows a retry note while an automatic resend waits', () => {
    render(<UploadProgress filename="a.pdf" phase="uploading" loaded={1} total={10} note="Connection lost, trying again (1 of 3)" />);
    expect(screen.getByTestId('upload-progress-note').textContent).toContain('trying again');
  });
});
