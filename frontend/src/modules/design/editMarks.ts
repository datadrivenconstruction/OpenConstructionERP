// Design module (ERP side of the design editor link).
/** User Timing marks of one preview edit (read by frontend/bench); no effect on behaviour. */
export type EditStage = 'key' | 'fire' | 'brief' | 'post' | 'gen' | 'url' | 'state';

export function editMark(stage: EditStage, seq: number): void {
  try {
    performance.mark(`oe:edit-${stage}`, { detail: { seq } });
  } catch { /* no User Timing */ }
}
