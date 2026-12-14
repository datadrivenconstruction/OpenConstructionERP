// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Shared upload routine for the file manager.
 *
 * Extracted from ``UploadDialog`` so the same ``doUpload`` path can drive
 * both the dialog and the page-level drag-and-drop drop zone. Routes each
 * upload to the endpoint that owns its kind so files land in the right
 * pipeline instead of all becoming generic documents:
 *   - BIM models (RVT / IFC / ...) -> POST /api/v1/bim_hub/upload-cad/
 *   - DWG / DXF drawings           -> POST /api/v1/dwg_takeoff/drawings/upload/
 *   - site photos                  -> POST /api/v1/documents/photos/upload/
 *   - everything else              -> POST /api/v1/documents/upload/
 * Large document uploads take the resumable chunked client; the dedicated
 * BIM/DWG/photo endpoints stream server-side. Progress rolls up into the
 * same FloatingQueuePanel used everywhere else.
 */

import { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { useToastStore } from '@/stores/useToastStore';
import { trackedUpload, DuplicateUploadError } from '@/shared/lib/trackedUpload';
import { fileManagerKeys } from './hooks';
import type { FileKind } from './types';
// Name-only mesh check (three.js-free) so recognising a 3D file here does not
// pull the BIM viewer's loader graph into the file-manager bundle.
import { isMeshImportFile } from '@/features/bim/meshImport/formats';

/** Map FileKind -> documents-module category. Used only by the documents
 * pipeline (the kinds that don't have a dedicated endpoint). */
function categoryForKind(kind: FileKind | null): string {
  if (kind === 'photo') return 'photo';
  if (kind === 'sheet') return 'drawing';
  return 'other';
}

export interface UseFileUploadResult {
  /** Upload the given files into the pipeline for ``kind``. ``onDone`` runs
   *  once the batch has been queued (not once each transfer finishes). */
  doUpload: (files: FileList | File[], kind: FileKind | null, onDone?: () => void) => Promise<void>;
  uploading: boolean;
}

export function useFileUpload(projectId: string | null | undefined): UseFileUploadResult {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [uploading, setUploading] = useState(false);

  // Resolve where a kind's upload should go. ``bim_model`` and
  // ``dwg_drawing`` have their own ingest endpoints (and their own storage +
  // conversion pipelines); site photos go to the photo pipeline so a real
  // ProjectPhoto is created; everything else stays on the documents endpoint.
  const directUploadUrl = useCallback(
    (kind: FileKind | null): string | null => {
      if (kind === 'bim_model') {
        return `/api/v1/bim_hub/upload-cad/?project_id=${projectId}`;
      }
      if (kind === 'dwg_drawing') {
        return `/api/v1/dwg_takeoff/drawings/upload/?project_id=${projectId}`;
      }
      if (kind === 'photo') {
        return `/api/v1/documents/photos/upload/?project_id=${projectId}`;
      }
      return null;
    },
    [projectId],
  );

  const doUpload = useCallback(
    async (files: FileList | File[], kind: FileKind | null, onDone?: () => void) => {
      if (!projectId) {
        addToast({
          type: 'error',
          title: t('files.upload_no_project', { defaultValue: 'No active project' }),
        });
        return;
      }

      const validFiles = Array.from(files);
      if (validFiles.length === 0) return;

      const cat = categoryForKind(kind);
      // Non-null for BIM/DWG/photo kinds -> upload goes straight to that
      // module's ingest endpoint (single-shot, server-streamed) instead of
      // the documents pipeline / resumable client.
      const directUrl = directUploadUrl(kind);
      setUploading(true);

      // Count 3D mesh files in the batch so we can nudge the user toward the
      // BIM Hub 3D uploader (which actually views/measures them) after queuing.
      let meshCount = 0;

      for (const file of validFiles) {
        // Common 3D mesh formats (OBJ/STL/glTF/GLB/DAE/FBX/PLY/3DS/…) are not
        // server-convertible CAD: the raw-CAD ingest endpoint would reject
        // them (400). Keep them on the documents pipeline so they are stored
        // safely as a file, and point the user to the BIM Hub 3D uploader to
        // actually view and measure them.
        const isMesh = isMeshImportFile(file.name);
        if (isMesh) meshCount += 1;
        const fileDirectUrl = isMesh ? null : directUrl;
        const refreshLists = () => {
          queryClient.invalidateQueries({ queryKey: [fileManagerKeys.tree, projectId] });
          queryClient.invalidateQueries({ queryKey: [fileManagerKeys.list, projectId] });
          if (kind === 'photo') {
            queryClient.invalidateQueries({
              predicate: (q) =>
                q.queryKey.some((k) => typeof k === 'string' && k.toLowerCase().includes('photo')),
            });
          }
        };

        // Every upload goes through the tracked upload: real byte progress,
        // then a named server stage, cancel, automatic retry on a dropped
        // connection or an overloaded server, and no second upload of a file
        // still in flight. Large documents are sent in resumable chunks;
        // BIM/DWG/photo files post to their own ingest endpoint.
        trackedUpload({
          file,
          url: fileDirectUrl ?? `/api/v1/documents/upload/?project_id=${projectId}&category=${cat}`,
          stage: fileDirectUrl && kind !== 'photo' ? 'convert' : 'process',
          resumable: fileDirectUrl ? undefined : { projectId, category: cat },
          doneMessage: t('files.uploaded', { defaultValue: 'Uploaded' }),
          onSuccess: refreshLists,
        }).catch((err: unknown) => {
          if (err instanceof DuplicateUploadError) {
            addToast({
              type: 'warning',
              title: t('upload_progress.already_processing', {
                defaultValue: '{{name}} is already being uploaded or processed.',
                name: file.name,
              }),
            });
          }
        });
      }

      addToast({
        type: 'info',
        title: t('files.upload_queued', {
          defaultValue: '{{count}} file(s) queued',
          count: validFiles.length,
        }),
      });

      // 3D mesh files are stored here as documents, but the place to actually
      // view and measure them is the BIM Hub 3D uploader (it reads OBJ/STL/
      // glTF/… in the browser). Surface that once per batch, not per file.
      if (meshCount > 0) {
        addToast({
          type: 'info',
          title: t('files.mesh_saved_title', {
            defaultValue: '3D mesh saved',
          }),
          message: t('files.mesh_saved_hint', {
            defaultValue:
              'Open the BIM Hub 3D uploader and drop the file there to view, measure and extract geometry quantities.',
          }),
        });
      }

      setUploading(false);
      onDone?.();
    },
    [projectId, directUploadUrl, addToast, queryClient, t],
  );

  return { doUpload, uploading };
}
