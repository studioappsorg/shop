/** A Markdown field: the writing editor, or a plain box if it can't load. */

import { useEffect, useState } from 'preact/hooks';
import { api, type StoreView } from './api';
import { TextArea } from './ui';

export function MarkdownField({ label, value, onValue }: { label: string; value: string; onValue: (v: string) => void }) {
  const [mod, setMod] = useState<typeof import('./Writer') | null>(null);
  const [path, setPath] = useState('');
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    Promise.all([import('./Writer'), api<StoreView>('/settings/store')])
      .then(([m, p]) => { setPath(p.path); setMod(m); }, () => setFailed(true));
  }, []);
  if (failed) return <TextArea label={label} rows={14} value={value} onValue={onValue} hint="Markdown works." />;
  return <div class="field"><span>{label}</span>{mod ? <mod.Writer value={value} onValue={onValue} label={label} path={path} /> : <p class="muted">Loading the editor…</p>}</div>;
}

/** The editor reports typing a moment after it happens; a form waits for it before saving. */
export const settled = () => new Promise<void>((done) => { setTimeout(done, 350); });
