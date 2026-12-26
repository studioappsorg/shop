/** What makes a product personalised: what buyers choose, type or send before it goes in their cart. */

import { useState } from 'preact/hooks';
import { api, type Question, type QuestionKind, type StartingSet } from '../api';
import { askFor, FormBox } from '../box';
import { moved, Order } from '../lists';
import { Button, Checkbox, describe, Field, Notice, Select, TextArea, useLoad, useSubmit } from '../ui';
import type { Part } from './Product';

const KIND: Record<QuestionKind, string> = {
  text: 'A line of writing', long: 'Longer writing', choice: 'Choose one', tick: 'A tick', number: 'A number', date: 'A date', time: 'A time',
  place: 'A town or city (with its time zone)', email: 'An email address', phone: 'A phone number', picture: 'A picture they send',
};

function keyFor(label: string, taken: string[]): string {
  const plain = label.normalize('NFKD').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^[^a-z]+|_+$/g, '').slice(0, 30) || 'question';
  let key = plain;
  for (let n = 2; taken.includes(key); n++) key = `${plain}_${n}`;
  return key;
}

export function Questions({ product: p, reload }: Part) {
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [sets, reloadSets] = useLoad(() => api<{ data: StartingSet[] }>('/sets'));
  const list = p.questions;
  const put = (questions: Question[]) => api(`/products/${p.id}`, 'PATCH', { questions });
  const act = (work: Promise<unknown>) => { setError(null); work.then(reload).catch((e) => setError(describe(e))); };
  const starts = sets.state === 'ready' ? sets.data.data.filter((s) => s.kind === 'questions') : [];
  const saveSet = async () => {
    const name = await askFor({ title: 'Save these as a starting set', label: 'Its name', yes: 'Save' });
    if (name) { setError(null); api('/sets', 'POST', { kind: 'questions', name, content: list }).then(reloadSets).catch((e) => setError(describe(e))); }
  };
  return (
    <section class="card form-card">
      <div class="card__titlebar"><h2>What buyers fill in</h2><Button variant="primary" onClick={() => setEditing(-1)}>Add a question</Button></div>
      {error && <Notice tone="error">{error}</Notice>}
      <p class="muted small">{list.length ? 'Filled in on the product’s page before it goes in the cart, once for each one bought, so two people’s details never get mixed up. The answers are locked away, and deleted a while after delivery.' : 'Add something here to make this a personalised product: a colour and size, a name to print, a photo, a birth date. Leave it empty and it goes straight in the cart.'}</p>
      <ul class="plain-list">{list.map((q, n) => (
        <li key={q.key}>
          <span><strong>{q.label}</strong> {!q.required && <span class="muted small">optional</span>}<div class="muted small">{KIND[q.kind]}{q.kind === 'choice' && `: ${q.options.join(', ')}`}{q.unknown && ', or “I don’t know”'}</div></span>
          <span class="row-actions">
            <Order n={n} of={list.length} name={q.label} move={(by) => act(put(moved(list, n, by)))} />
            <Button onClick={() => setEditing(n)}>Change</Button>
            <Button variant="danger" onClick={() => act(put(list.filter((_, i) => i !== n)))}>Remove</Button>
          </span>
        </li>
      ))}</ul>
      <div class="row-actions">
        {starts.length > 0 && <select aria-label="Add a set of questions" value="" onChange={(e) => {
          const s = starts.find((x) => x.id === e.currentTarget.value);
          if (s?.kind === 'questions') act(put([...list, ...s.content.filter((q) => !list.some((x) => x.key === q.key))]));
          e.currentTarget.value = '';
        }}><option value="">Add a ready-made set…</option>{starts.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>}
        {list.length > 1 && <button type="button" class="link-btn small" onClick={() => void saveSet()}>Save these as a set</button>}
      </div>
      {editing !== null && <Edit initial={list[editing]} onClose={() => setEditing(null)} onSave={async (q) => {
        const key = q.key || keyFor(q.label, list.map((x) => x.key));
        await put(editing < 0 ? [...list, { ...q, key }] : list.map((x, i) => (i === editing ? { ...q, key } : x)));
        setEditing(null);
        reload();
      }} />}
    </section>
  );
}

const EMPTY: Question = { key: '', label: '', kind: 'text', help: '', required: true, options: [], unknown: false, most: 0 };

function Edit({ initial, onSave, onClose }: { initial?: Question; onSave: (q: Question) => Promise<void>; onClose: () => void }) {
  const [q, setQ] = useState(initial ?? EMPTY);
  const [options, setOptions] = useState((initial?.options ?? []).join('\n'));
  const set = (patch: Partial<Question>) => setQ({ ...q, ...patch });
  const { busy, error, onSubmit } = useSubmit(() => onSave({
    ...q, label: q.label.trim(), unknown: q.kind === 'time' && q.unknown, options: q.kind === 'choice' ? options.split('\n').map((x) => x.trim()).filter(Boolean) : [],
  }));
  return (
    <FormBox title={initial ? 'Change the question' : 'Add a question'} action={initial ? 'Save' : 'Add'} busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      <Field label="Question" value={q.label} onValue={(label) => set({ label })} required placeholder="Date of birth" />
      <Select label="The answer is" value={q.kind} onValue={(kind) => set({ kind: kind as QuestionKind })} options={Object.entries(KIND)} />
      {q.kind === 'choice' && <TextArea label="Choices, one on each line" value={options} onValue={setOptions} required />}
      <Field label="A little help" value={q.help} onValue={(help) => set({ help })} hint="Shown in small print beside it." />
      <Checkbox label="It has to be answered" checked={q.required} onChecked={(required) => set({ required })} />
      {q.kind === 'time' && <Checkbox label="Offer “I don’t know the time”" checked={q.unknown} onChecked={(unknown) => set({ unknown })} />}
      {q.key && <p class="muted small">Other apps see it as <code>{q.key}</code>.</p>}
    </FormBox>
  );
}
