import { useCallback, useState } from 'react';

import { toApiError } from '../../api/client';
import type { ApiError } from '../../api/client';
import type { CommandWorkspace, User } from '../../api/types';
import { Notice } from '../ui';

export interface CommandPanelProps {
  workspace: CommandWorkspace;
  user: User;
  onChanged: () => Promise<void>;
}

export function useAction() {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const run = useCallback(async (key: string, task: () => Promise<unknown>, success?: string) => {
    setBusy(key);
    setError(null);
    setNotice(null);
    try {
      await task();
      if (success) setNotice(success);
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setBusy(null);
    }
  }, []);

  const clear = useCallback(() => {
    setError(null);
    setNotice(null);
  }, []);

  return { busy, error, notice, run, clear };
}

export function ActionFeedback({
  error,
  notice,
  onDismiss,
}: {
  error: ApiError | null;
  notice: string | null;
  onDismiss?: () => void;
}) {
  if (!error && !notice) return null;
  return (
    <div className="space-y-2" role="status" aria-live="polite">
      {error && (
        <Notice
          tone="warning"
          action={
            onDismiss ? (
              <button type="button" className="text-[11px] underline" onClick={onDismiss}>
                Dismiss
              </button>
            ) : undefined
          }
        >
          {error.message}
          {Object.keys(error.fieldErrors).length > 0 && (
            <span className="block text-[11px] text-slate-300">
              {Object.entries(error.fieldErrors)
                .map(([field, msg]) => `${field}: ${msg}`)
                .join(' · ')}
            </span>
          )}
        </Notice>
      )}
      {notice && (
        <Notice
          tone="success"
          action={
            onDismiss ? (
              <button type="button" className="text-[11px] underline" onClick={onDismiss}>
                Dismiss
              </button>
            ) : undefined
          }
        >
          {notice}
        </Notice>
      )}
    </div>
  );
}

export interface KnownUser {
  id: string;
  name: string;
}

export function knownUsers(workspace: CommandWorkspace, currentUser: User): KnownUser[] {
  const map = new Map<string, string>();
  map.set(currentUser.id, `${currentUser.full_name} (you)`);
  const add = (id: string | null, name: string | null | undefined) => {
    if (!id || !name) return;
    if (!map.has(id)) map.set(id, name);
  };
  for (const a of [...workspace.roles.active, ...workspace.roles.history]) add(a.user_id, a.user_name);
  for (const c of workspace.comments) add(c.author_id, c.author_name);
  for (const d of workspace.decisions) add(d.proposed_by, d.proposed_by_name);
  for (const h of workspace.handovers) add(h.from_user_id, h.from_user_name);
  return [...map.entries()].map(([id, name]) => ({ id, name }));
}

export function isUuid(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value.trim());
}
