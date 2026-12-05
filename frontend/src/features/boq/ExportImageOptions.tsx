import { createLocalPref } from '@/shared/lib/localPref';

export interface ExportImagePrefs {
  /** PDF, Excel and GAEB: draw the position images. */
  includeImages: boolean;
  /** CSV: add a column with the image reference. */
  includeImageReference: boolean;
  /** A line without its own image exports with its section's image. */
  useGroupImage: boolean;
}

/** Editor: lines without their own image show their section's image, marked as inherited. */
export const groupImageDisplayPref = createLocalPref<boolean>('oe_boq_group_image_display_v1', (raw) =>
  typeof raw === 'boolean' ? raw : true,
);

export const exportImagePref = createLocalPref<ExportImagePrefs>('oe_boq_export_images_v1', (raw) => {
  const src = (raw && typeof raw === 'object' ? raw : {}) as Partial<Record<keyof ExportImagePrefs, unknown>>;
  return {
    includeImages: typeof src.includeImages === 'boolean' ? src.includeImages : true,
    includeImageReference: typeof src.includeImageReference === 'boolean' ? src.includeImageReference : false,
    useGroupImage: typeof src.useGroupImage === 'boolean' ? src.useGroupImage : true,
  };
});

/** Query params the export endpoints read for the image options; nothing for other formats. */
export function imageExportParams(format: string, prefs: ExportImagePrefs): Record<string, string> {
  const group = { use_group_image: String(prefs.useGroupImage) };
  if (format === 'pdf' || format === 'excel') return { include_images: String(prefs.includeImages), ...group };
  if (format === 'gaeb' || format === 'gaeb_x84') return { include_images: String(prefs.includeImages) };
  if (format === 'csv' && prefs.includeImageReference) return { include_image_reference: 'true', ...group };
  return {};
}

export function ExportImageOptions({
  t,
}: {
  t: (key: string, options?: Record<string, string | number>) => string;
}) {
  const prefs = exportImagePref.use();
  const row = 'flex items-center gap-2 text-xs text-content-secondary';
  return (
    <div className="flex flex-col gap-1 border-b border-border-light px-3 py-2" data-testid="boq-export-image-options">
      <label className={row}>
        <input
          type="checkbox"
          checked={prefs.includeImages}
          onChange={(e) => exportImagePref.write({ ...prefs, includeImages: e.target.checked })}
        />
        {t('boq.thumbnail.export_include', { defaultValue: 'Include position images (PDF, Excel, GAEB)' })}
      </label>
      <label className={row}>
        <input
          type="checkbox"
          checked={prefs.includeImageReference}
          onChange={(e) => exportImagePref.write({ ...prefs, includeImageReference: e.target.checked })}
        />
        {t('boq.thumbnail.export_reference', { defaultValue: 'Include image reference (CSV)' })}
      </label>
      <label className={row}>
        <input
          type="checkbox"
          checked={prefs.useGroupImage}
          disabled={!prefs.includeImages && !prefs.includeImageReference}
          onChange={(e) => exportImagePref.write({ ...prefs, useGroupImage: e.target.checked })}
        />
        {t('boq.thumbnail.export_group', { defaultValue: 'Use the group image when a position has none' })}
      </label>
    </div>
  );
}
