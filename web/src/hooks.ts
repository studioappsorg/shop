/** Small hooks shared by screens: titles for the browser tab, and the account's logins. */

import { useEffect, useState } from 'preact/hooks';
import { all, type Member } from './api';

/** Sets the browser tab title. */
export function useTitle(title: string | null | undefined): void {
  useEffect(() => {
    if (!title) return;
    document.title = `${title} · Shop`;
  }, [title]);
}

let staffCache: Promise<Member[]> | null = null;

export function resetStaff(): void {
  staffCache = null;
}

/** The logins in the open account (for owner names and pickers). */
export function useStaff(): Member[] {
  const [staff, setStaff] = useState<Member[]>([]);
  useEffect(() => {
    staffCache ??= all<Member>('/users').catch(() => []);
    void staffCache.then(setStaff);
  }, []);
  return staff;
}

export function memberName(staff: Member[], id: string | null | undefined): string {
  if (!id) return '';
  const found = staff.find((m) => m.id === id);
  return found ? found.name || found.email : '';
}

/** Warn before leaving the page with unsaved changes. */
export function useDirty(dirty: boolean): void {
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);
}
