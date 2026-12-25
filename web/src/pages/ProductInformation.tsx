/** A product's information sections: nutrition, terms, a sample, anything. */

import { useState } from 'preact/hooks';
import { api, type FileInfo, type ProductSection, type Section, type SectionKind, type SharedSection, type StartingSet } from '../api';
import { ask, askFor, FormBox } from '../box';
import { moved, Order } from '../lists';
import { uploadFile } from '../upload';
import { Button, Checkbox, count, describe, Field, Notice, Select, TextArea, useLoad, useSubmit } from '../ui';
import type { Part } from './Product';

const KIND: Record<SectionKind, string> = { text: 'Writing', table: 'A table', files: 'Files to look at' };

export function blank(s: Section): boolean {
  if (s.kind === 'text') return !s.content.body?.trim();
  if (s.kind === 'files') return !s.content.files?.length;
  return !(s.content.rows ?? []).some((row) => (row.length > 1 ? row.slice(1) : row).some((cell) => cell.trim()));
}

export function Information({ product: p, reload }: Part) {
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ n: number; section: Section; shared: string | null } | null>(null);
  const [shared, reloadShared] = useLoad(() => api<{ data: SharedSection[] }>('/sections'));
  const [sets, reloadSets] = useLoad(() => api<{ data: StartingSet[] }>('/sets'));
  const list = p.sections;
  const put = (next: ProductSection[]) => api(`/products/${p.id}`, 'PATCH', {
    sections: next.map(({ shared_id, ...section }) => (shared_id ? { shared_id } : { section })),
  });
  const act = (work: Promise<unknown>) => { setError(null); work.then(() => { reload(); reloadShared(); }).catch((e) => setError(describe(e))); };
  const starts = sets.state === 'ready' ? sets.data.data.filter((s) => s.kind === 'sections') : [];
  const add = (sections: Section[]) => act(put([...list, ...sections.map((s) => ({ ...s, shared_id: null }))]));
  const others = shared.state === 'ready' ? shared.data.data.filter((s) => !list.some((x) => x.shared_id === s.id)) : [];
  const saveSet = async () => {
    const name = await askFor({ title: 'Save these as a starting set', intro: 'Then any product can begin with the same sections.', label: 'Its name', yes: 'Save' });
    if (name) { setError(null); api('/sets', 'POST', { kind: 'sections', name, content: list.map(({ shared_id, ...s }) => s) }).then(reloadSets).catch((e) => setError(describe(e))); }
  };
  const share = async (n: number) => {
    const s = list[n]!;
    if (!(await ask(`Use “${s.title}” on other products too?`, 'Share it', 'It’s then written once: a change to it shows on every product that has it.'))) return;
    const { shared_id, ...section } = s;
    act(api<SharedSection>('/sections', 'POST', section).then((made) => put(list.map((x, i) => (i === n ? { ...x, shared_id: made.id } : x)))));
  };
  return (
    <section class="card form-card">
      <div class="card__titlebar"><h2>Information</h2><span class="row-actions">
        <Button variant="primary" onClick={() => setEditing({ n: -1, section: { title: '', kind: 'text', agree: false, content: { body: '' } }, shared: null })}>Add a section</Button>
      </span></div>
      {error && <Notice tone="error">{error}</Notice>}
      {!list.length && <p class="muted">Headed sections under the description: ingredients, nutrition, what’s inside, a sample, terms. Empty ones aren’t shown.</p>}
      <ul class="plain-list">{list.map((s, n) => (
        <li key={`${s.shared_id ?? ''}${n}${s.title}`}>
          <span><strong>{s.title}</strong> {blank(s) && <span class="badge badge--grey">Empty, not shown</span>} {s.shared_id && <span class="badge badge--blue">Shared</span>} {s.agree && <span class="badge badge--amber">Buyers must agree</span>}<div class="muted small">{KIND[s.kind]}</div></span>
          <span class="row-actions">
            <Order n={n} of={list.length} name={s.title} move={(by) => act(put(moved(list, n, by)))} />
            <Button onClick={() => setEditing({ n, section: s, shared: s.shared_id })}>{blank(s) ? 'Fill it in' : 'Change'}</Button>
            {!s.shared_id && !blank(s) && <Button onClick={() => void share(n)}>Share</Button>}
            <Button variant="danger" onClick={() => act(put(list.filter((_, i) => i !== n)))}>Remove</Button>
          </span>
        </li>
      ))}</ul>
      <div class="row-actions">
        {starts.length > 0 && <select aria-label="Start with a set of sections" value="" onChange={(e) => { const s = starts.find((x) => x.id === e.currentTarget.value); if (s?.kind === 'sections') add(s.content); e.currentTarget.value = ''; }}>
          <option value="">Add a set of sections…</option>{starts.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>}
        {others.length > 0 && <select aria-label="Add a shared section" value="" onChange={(e) => { const s = others.find((x) => x.id === e.currentTarget.value); if (s) act(put([...list, { ...s, shared_id: s.id }])); }}>
          <option value="">Add a shared section…</option>{others.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}</select>}
        {list.length > 1 && <button type="button" class="link-btn small" onClick={() => void saveSet()}>Save these as a set</button>}
      </div>
      {editing && <Edit initial={editing.section} isNew={editing.n < 0} shared={shared.state === 'ready' ? shared.data.data.find((s) => s.id === editing.shared) : undefined}
                        onClose={() => setEditing(null)}
                        onSave={async (section) => {
                          if (editing.shared) await api(`/sections/${editing.shared}`, 'PUT', section);
                          else if (editing.n < 0) await put([...list, { ...section, shared_id: null }]);
                          else await put(list.map((s, i) => (i === editing.n ? { ...section, shared_id: null } : s)));
                          setEditing(null);
                          reload();
                          reloadShared();
                        }} />}
    </section>
  );
}

function Edit({ initial, isNew, shared, onSave, onClose }: { initial: Section; isNew: boolean; shared?: SharedSection; onSave: (s: Section) => Promise<void>; onClose: () => void }) {
  const [title, setTitle] = useState(initial.title);
  const [kind, setKind] = useState(initial.kind);
  const [agree, setAgree] = useState(initial.agree);
  const [content, setContent] = useState(initial.content);
  const { busy, error, onSubmit } = useSubmit(() => onSave({ title: title.trim(), kind, agree: agree && kind === 'text', content }));
  return (
    <FormBox title={isNew ? 'Add a section' : title || 'Section'} action={isNew ? 'Add' : 'Save'} busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}
             intro={shared && shared.products > 1 ? `Shared: this changes it on ${count(shared.products, 'product')}.` : undefined}>
      <div class="form-grid">
        <Field label="Heading" value={title} onValue={setTitle} required placeholder="Ingredients" />
        {isNew && <Select label="What’s in it" value={kind} onValue={(k) => { setKind(k as SectionKind); setContent(k === 'table' ? { columns: ['', ''], rows: [['', '']], note: '' } : {}); }} options={Object.entries(KIND)} />}
      </div>
      {kind === 'text' && <TextArea label="Writing" rows={9} value={content.body ?? ''} onValue={(body) => setContent({ body })} hint="Blank lines start a paragraph. - starts a list. **Bold**." />}
      {kind === 'table' && <TableEditor content={content} onContent={setContent} />}
      {kind === 'files' && <FilesEditor ids={content.files ?? []} onIds={(files) => setContent({ files })} />}
      {kind === 'text' && <Checkbox label="Buyers must agree to this before they pay" checked={agree} onChecked={setAgree} hint="For terms. What they agreed to is kept with their order." />}
    </FormBox>
  );
}

function TableEditor({ content, onContent }: { content: Section['content']; onContent: (c: Section['content']) => void }) {
  const columns = content.columns ?? ['', ''];
  const rows = content.rows ?? [];
  const set = (patch: Partial<Section['content']>) => onContent({ columns, rows, note: content.note ?? '', ...patch });
  const cell = (r: number, c: number, value: string) => set({ rows: rows.map((row, i) => (i === r ? columns.map((_, j) => (j === c ? value : row[j] ?? '')) : row)) });
  return (
    <div class="field">
      <div class="grid-editor"><table>
        <thead><tr>{columns.map((name, c) => <th key={c}><input aria-label={`Heading of column ${c + 1}`} placeholder={c ? 'Heading' : ''} value={name} onInput={(e) => set({ columns: columns.map((x, j) => (j === c ? e.currentTarget.value : x)) })} /></th>)}<th /></tr></thead>
        <tbody>{rows.map((row, r) => (
          <tr key={r}>{columns.map((name, c) => <td key={c}><input aria-label={`${row[0] || `Row ${r + 1}`}${name ? `, ${name}` : ''}`} value={row[c] ?? ''} onInput={(e) => cell(r, c, e.currentTarget.value)} /></td>)}
            <td><button type="button" class="icon-btn" aria-label={`Remove row ${r + 1}`} onClick={() => set({ rows: rows.filter((_, i) => i !== r) })}>×</button></td></tr>
        ))}</tbody>
      </table></div>
      <span class="row-actions">
        <Button onClick={() => set({ rows: [...rows, columns.map(() => '')] })}>Add a row</Button>
        {columns.length < 8 && <Button onClick={() => set({ columns: [...columns, ''], rows: rows.map((r) => [...r, '']) })}>Add a column</Button>}
        {columns.length > 1 && <Button onClick={() => set({ columns: columns.slice(0, -1), rows: rows.map((r) => r.slice(0, columns.length - 1)) })}>Remove the last column</Button>}
      </span>
      <Field label="A line under the table" value={content.note ?? ''} onValue={(note) => set({ note })} />
    </div>
  );
}

function FilesEditor({ ids, onIds }: { ids: string[]; onIds: (ids: string[]) => void }) {
  const [files, reload] = useLoad(() => api<{ data: FileInfo[] }>('/files'));
  const [error, setError] = useState<string | null>(null);
  const [part, setPart] = useState<number | null>(null);
  const all = files.state === 'ready' ? files.data.data : [];
  const upload = async (file?: File) => {
    if (!file) return;
    setError(null);
    try {
      const made = await uploadFile(file, setPart);
      onIds([...ids, made.id]);
      reload();
    } catch (e) {
      setError(describe(e));
    }
    setPart(null);
  };
  return (
    <div class="field"><span>Files anyone can open, such as a sample page</span>
      {error && <Notice tone="error">{error}</Notice>}
      {ids.map((id) => { const f = all.find((x) => x.id === id); return f && <span key={id} class="tag tag--big">{f.title}<button type="button" aria-label={`Remove ${f.title}`} onClick={() => onIds(ids.filter((x) => x !== id))}>×</button></span>; })}
      <span class="row-actions">
        <label class="btn">{part === null ? 'Upload a file' : `Sending: ${Math.round(part * 100)}%`}<input type="file" class="sr-only" onChange={(e) => void upload(e.currentTarget.files?.[0])} /></label>
        <select aria-label="Use a file that’s already here" value="" onChange={(e) => { if (e.currentTarget.value) onIds([...ids, e.currentTarget.value]); }}><option value="">Use one that’s already here…</option>{all.filter((f) => !ids.includes(f.id)).map((f) => <option key={f.id} value={f.id}>{f.title}</option>)}</select>
      </span>
    </div>
  );
}
