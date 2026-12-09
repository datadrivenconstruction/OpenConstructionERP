import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Palette, RotateCcw } from 'lucide-react';
import { resetFourDAppearance, setFourDLook, useFourDAppearance } from './fourDAppearanceStore';
import { LOOK_STAGES, TASK_TYPES, type LookStage } from './fourDTaskTypes';

const STAGE_LABEL: Record<LookStage, [string, string]> = {
  not_started: ['commissioning.status_not_started', 'Not started'],
  in_progress: ['schedule.in_progress', 'In Progress'],
  completed: ['schedule.completed', 'Completed'],
};

/** Per task type, per stage: shown or hidden, colour and opacity of the 4D look. */
export function FourDLooksPanel() {
  const { t } = useTranslation();
  const appearance = useFourDAppearance();
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const title = t('bim.4d_looks_title', { defaultValue: 'Task type appearance' });

  return (
    <div className="absolute bottom-24 end-3 z-20 flex flex-col items-end gap-2" data-testid="bim-4d-looks">
      {open && (
        <div
          id={panelId}
          role="group"
          aria-label={title}
          className="max-h-[50vh] w-80 max-w-[calc(100vw-1.5rem)] overflow-y-auto rounded-lg border border-border-light bg-surface-primary p-3 shadow-lg"
        >
          {TASK_TYPES.map((type) => (
            <fieldset key={type} className="mb-3 min-w-0 last:mb-0" data-testid={`bim-4d-looks-${type}`}>
              <legend className="mb-1 flex items-center gap-2 text-xs font-semibold text-content-primary">
                <span
                  aria-hidden="true"
                  className="inline-block h-2.5 w-2.5 rounded-full border border-border-light"
                  style={{ background: appearance[type].in_progress.color ?? 'var(--oe-bg-secondary)' }}
                />
                {t(`bim.4d_type_${type}`, { defaultValue: type })}
              </legend>
              {LOOK_STAGES.map((stage) => {
                const look = appearance[type][stage];
                const [key, fallback] = STAGE_LABEL[stage];
                const stageName = t(key, { defaultValue: fallback });
                return (
                  <div key={stage} className="flex items-center gap-2 py-0.5 text-2xs text-content-secondary">
                    <span className="w-20 shrink-0 truncate" title={stageName}>
                      {stageName}
                    </span>
                    <input
                      type="checkbox"
                      checked={look.visible}
                      aria-label={`${stageName}: ${t('bim.4d_look_visible', { defaultValue: 'Visible' })}`}
                      data-testid={`bim-4d-visible-${type}-${stage}`}
                      onChange={(e) => setFourDLook(type, stage, { visible: e.target.checked })}
                    />
                    <input
                      type="color"
                      value={look.color ?? '#9ca3af'}
                      disabled={!look.visible}
                      aria-label={`${stageName}: ${t('bim.4d_look_color', { defaultValue: 'Colour' })}`}
                      data-testid={`bim-4d-color-${type}-${stage}`}
                      className="h-5 w-7 shrink-0 cursor-pointer rounded border border-border-light bg-transparent p-0 disabled:opacity-40"
                      onChange={(e) => setFourDLook(type, stage, { color: e.target.value })}
                    />
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={look.opacity}
                      disabled={!look.visible}
                      aria-label={`${stageName}: ${t('dwg_compare.opacity', { defaultValue: 'Opacity' })}`}
                      data-testid={`bim-4d-opacity-${type}-${stage}`}
                      className="min-w-0 flex-1 disabled:opacity-40"
                      onChange={(e) => setFourDLook(type, stage, { opacity: Number(e.target.value) })}
                    />
                  </div>
                );
              })}
            </fieldset>
          ))}
          <button
            type="button"
            data-testid="bim-4d-looks-reset"
            onClick={resetFourDAppearance}
            className="mt-2 inline-flex items-center gap-1 rounded-md border border-border-light px-2 py-1 text-2xs text-content-secondary hover:bg-surface-secondary"
          >
            <RotateCcw size={12} aria-hidden="true" />
            {t('bim.color_reset', { defaultValue: 'Reset' })}
          </button>
        </div>
      )}
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label={title}
        title={title}
        data-testid="bim-4d-looks-toggle"
        onClick={() => setOpen((v) => !v)}
        className="flex h-8 w-8 items-center justify-center rounded-lg border border-border-light bg-surface-primary text-content-secondary shadow-sm hover:bg-surface-secondary"
      >
        <Palette size={16} aria-hidden="true" />
      </button>
    </div>
  );
}
