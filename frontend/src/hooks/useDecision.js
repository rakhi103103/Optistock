import { useCallback } from 'react';
import { useToast } from '../context/ToastContext.jsx';
import { ApiError, errorMessage } from '../api/client.js';

/**
 * Sends an approve/reject decision and updates the row on screen without a reload.
 * 409 -> refresh the list and say it was already decided. 403 -> keep data unchanged.
 */
export function useDecision(decideFn, list) {
  const toast = useToast();
  return useCallback(
    async (item, decision, note) => {
      try {
        const res = await decideFn(item.recommendation_id, { decision, ...(note ? { note } : {}) });
        list.updateItem((it) => it.recommendation_id === item.recommendation_id, {
          status: res?.status || decision,
          decision,
          note: note || null,
        });
        toast.success(decision === 'approved' ? 'Recommendation approved.' : 'Recommendation rejected.');
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) list.reload();
        if (!(err instanceof ApiError && err.status === 401)) toast.error(errorMessage(err));
        throw err;
      }
    },
    [decideFn, list, toast]
  );
}
