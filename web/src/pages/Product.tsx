/** One product: a tab for each part of it. */

import { useState } from 'preact/hooks';
import { fromCents, toCents } from '../accountSettings';
import { api, type FileInfo, type Picture, type Product, type ProductPicture, type Status } from '../api';
import { ask, askFor } from '../box';
import { useDirty, useTitle } from '../hooks';
import { moved, Order } from '../lists';
import { MarkdownField, settled } from '../markdown';
import { navigate } from '../router';
import { Tabs } from '../tabs';
import { size, uploadFile, uploadPicture } from '../upload';
import { Button, Checkbox, CopyText, describe, Field, Loading, Notice, PageHeader, Select, TextArea, useLoad, useSubmit } from '../ui';
import { Information } from './ProductInformation';
import { Questions } from './ProductQuestions';
import { DELIVERY, StatusBadge } from './Products';

export function ProductPage({ id }: { id: string }) {
  const [result, reload] = useLoad(() => api<Product>(`/products/${id}`), [id]);
  return <Loading result={result}>{() => result.state === 'ready' && <Body product={result.data} reload={reload} />}</Loading>;
}

export interface Part { product: Product; reload: () => void }

function Body({ product: p, reload }: Part) {
  useTitle(p.name);
  const [error, setError] = useState<string | null>(null);
  const act = (work: Promise<unknown>) => { setError(null); work.then(reload).catch((e) => setError(describe(e))); };
  const status = (next: Status) => act(api(`/products/${p.id}`, 'PATCH', { status: next }));
  const copy = () => { setError(null); api<Product>(`/products/${p.id}/copy`, 'POST').then((made) => navigate(`/products/${made.id}`)).catch((e) => setError(describe(e))); };
  const remove = async () => { if (await ask(`Delete ${p.name}?`, 'Delete it', 'This can’t be undone.')) api(`/products/${p.id}`, 'DELETE').then(() => navigate('/products')).catch((e) => setError(describe(e))); };
  const onSale = p.status === 'live' || p.status === 'sold_out';
  return (
    <>
      <PageHeader title={p.name} actions={<>
        {!onSale && <Button variant="primary" onClick={() => status('live')}>Put it on sale</Button>}
        {onSale && <a class="btn" href={p.url} target="_blank" rel="noopener">See it</a>}
        {p.status === 'live' && <Button onClick={() => status('sold_out')}>Mark as sold out</Button>}
        {p.status === 'sold_out' && <Button onClick={() => status('live')}>Back in stock</Button>}
        {onSale && <Button onClick={() => status('draft')}>Take off sale</Button>}
        <Button onClick={copy}>Copy</Button>
        {!onSale && p.status !== 'archived' && <Button onClick={() => status('archived')}>Archive</Button>}
        {!onSale && <Button variant="danger" onClick={() => void remove()}>Delete</Button>}
      </>} />
      <p class="status-line"><StatusBadge status={p.status} />{onSale && <CopyText text={p.url} />}</p>
      {error && <Notice tone="error">{error}</Notice>}
      {!onSale && p.status !== 'archived' && p.missing.length > 0 && <Notice>Before it can go on sale: {p.missing.join(' ')}</Notice>}
      <Tabs label={p.name} tabs={[
        ['details', 'Details', () => <Details product={p} reload={reload} />],
        ['pictures', 'Pictures', () => <Pictures product={p} reload={reload} />],
        ['description', 'Description', () => <Description product={p} reload={reload} />],
        ['information', 'Information', () => <Information product={p} reload={reload} />],
        ['questions', 'Personalise', () => <Questions product={p} reload={reload} />],
        ['delivery', 'Delivery', () => <DeliveryTab product={p} reload={reload} />],
      ]} />
    </>
  );
}

function Details({ product: p, reload }: Part) {
  const [v, setV] = useState({ name: p.name, price: fromCents(p.price), summary: p.summary, category: p.category, label: p.label, slug: p.slug, most: p.most ? String(p.most) : '', giftable: p.giftable });
  const [saved, setSaved] = useState(true);
  useDirty(!saved);
  const [told, setTold] = useState(false);
  const [lists] = useLoad(() => api<{ categories: string[] }>('/products?archived=true'));
  const set = (patch: Partial<typeof v>) => { setV({ ...v, ...patch }); setSaved(false); setTold(false); };
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api(`/products/${p.id}`, 'PATCH', { ...v, price: toCents(v.price), most: Number(v.most || 0) });
    setSaved(true);
    setTold(true);
    reload();
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      {error && <Notice tone="error">{error}</Notice>}
      {told && <Notice tone="success">Saved.</Notice>}
      <div class="form-grid">
        <Field label="Name" value={v.name} onValue={(name) => set({ name })} required />
        <Field label="Price" type="number" min={0} step="any" value={v.price} onValue={(price) => set({ price })} required hint="With tax included. 0 is free." />
        <Field label="One line about it" value={v.summary} onValue={(summary) => set({ summary })} hint="Shown in lists, and to search engines." />
        <label class="field"><span>Category</span>
          <input list="categories" value={v.category} onInput={(e) => set({ category: e.currentTarget.value })} />
          <datalist id="categories">{lists.state === 'ready' && lists.data.categories.map((c) => <option key={c} value={c} />)}</datalist>
          <small class="muted">For filtering. Leave it empty if you don’t need one.</small>
        </label>
        <Field label="Label" value={v.label} onValue={(label) => set({ label })} placeholder="New" hint="A small tag on its picture." />
        <Field label="Web address" value={v.slug} onValue={(slug) => set({ slug })} required />
        <Field label="Most in one order" type="number" min={0} value={v.most} onValue={(most) => set({ most })} placeholder="No limit" />
      </div>
      <Checkbox label="It can be bought as a gift" checked={v.giftable} onChecked={(giftable) => set({ giftable })}
                hint="The buyer gets a card with a code. Whoever it’s for uses the code and fills in their own details." />
      <div><Button type="submit" variant="primary" busy={busy} disabled={saved}>Save</Button></div>
    </form>
  );
}

// ---------------------------------------------------------------------------
// Pictures

function Pictures({ product: p, reload }: Part) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const put = (pictures: ProductPicture[]) => api(`/products/${p.id}/pictures`, 'PUT', { pictures: pictures.map((x) => ({ id: x.id, alt: x.alt, dark_id: x.dark?.id ?? null })) });
  const act = async (work: () => Promise<unknown>) => {
    setError(null);
    setBusy(true);
    await work().then(reload).catch((e) => setError(describe(e)));
    setBusy(false);
  };
  const add = (files: FileList | null) => {
    const chosen = Array.from(files ?? []);
    if (!chosen.length) return;
    void act(async () => {
      const made: Picture[] = [];
      for (const file of chosen) made.push(await uploadPicture(file));
      await put([...p.pictures, ...made.map((m) => ({ ...m, alt: '', dark: null }))]);
    });
  };
  const change = (n: number, patch: Partial<ProductPicture>) => act(() => put(p.pictures.map((x, i) => (i === n ? { ...x, ...patch } : x))));
  const words = async (n: number) => { const alt = await askFor({ title: 'Describe the picture', intro: 'For people who can’t see it, and search engines.', label: 'What it shows', yes: 'Save', value: p.pictures[n]!.alt, optional: true }); if (alt !== null) void change(n, { alt }); };
  return (
    <section class="card form-card">
      {error && <Notice tone="error">{error}</Notice>}
      <label class="dropzone" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); add(e.dataTransfer?.files ?? null); }}>
        {busy ? <span role="status">Working…</span> : <><strong>Drop pictures here, or choose them</strong><span class="muted small">Up to 12. The first is the main one. They’re always shown whole.</span>
          <input type="file" accept="image/*" multiple onChange={(e) => { add(e.currentTarget.files); e.currentTarget.value = ''; }} /></>}
      </label>
      {p.pictures.length > 0 && <ul class="pictures">{p.pictures.map((x, n) => (
        <li key={x.id}>
          <span class="pictures__pic"><img src={x.small} alt={x.alt} /></span>
          {n === 0 && <span class="badge badge--blue">Main</span>}
          <span class="row-actions"><Order n={n} of={p.pictures.length} name={`picture ${n + 1}`} move={(by) => void act(() => put(moved(p.pictures, n, by)))} />
            <button type="button" class="link-btn small" onClick={() => void words(n)}>{x.alt ? 'Description ✓' : 'Describe it'}</button></span>
          <span class="row-actions">
            {x.dark ? <button type="button" class="link-btn small" onClick={() => void change(n, { dark: null })}>Remove dark version</button>
              : <label class="link-btn small">Add a dark version<input type="file" accept="image/*" class="sr-only" onChange={(e) => { const file = e.currentTarget.files?.[0]; if (file) void act(async () => { const dark = await uploadPicture(file); await put(p.pictures.map((y, i) => (i === n ? { ...y, dark } : y))); }); }} /></label>}
            <button type="button" class="link-btn small" onClick={() => void act(() => put(p.pictures.filter((_, i) => i !== n)))}>Remove</button></span>
        </li>
      ))}</ul>}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Description

function Description({ product: p, reload }: Part) {
  const [text, setText] = useState(p.description);
  const [saved, setSaved] = useState(true);
  const [told, setTold] = useState(false);
  useDirty(!saved);
  const latest = useState({ text: p.description })[0];
  const { busy, error, onSubmit } = useSubmit(async () => {
    await settled();
    await api(`/products/${p.id}`, 'PATCH', { description: latest.text });
    setSaved(true);
    setTold(true);
    reload();
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      {error && <Notice tone="error">{error}</Notice>}
      <MarkdownField label="Say as much as you like: headings, lists, tables and pictures" value={text} onValue={(v) => { latest.text = v; setText(v); setSaved(false); setTold(false); }} />
      <div class="actions"><Button type="submit" variant="primary" busy={busy} disabled={saved}>Save</Button>{told && <span class="save-status save-status--saved">Saved</span>}</div>
    </form>
  );
}

// ---------------------------------------------------------------------------
// Delivery

function DeliveryTab({ product: p, reload }: Part) {
  const [v, setV] = useState({ delivery: p.delivery, delivery_note: p.delivery_note, member_product: p.member_product, join_url: p.join_url });
  const [files, setFiles] = useState<FileInfo[]>(p.files);
  const [sent, setSent] = useState<number | null>(null);
  const [saved, setSaved] = useState(true);
  const [told, setTold] = useState(false);
  const [trouble, setTrouble] = useState<string | null>(null);
  useDirty(!saved);
  const [others] = useLoad(() => api<{ data: FileInfo[] }>('/files'));
  const set = (patch: Partial<typeof v>) => { setV({ ...v, ...patch }); setSaved(false); setTold(false); };
  const change = (next: FileInfo[]) => { setFiles(next); setSaved(false); setTold(false); };
  const upload = async (list: FileList | null) => {
    setTrouble(null);
    const made: FileInfo[] = [];
    try {
      for (const file of Array.from(list ?? [])) made.push(await uploadFile(file, setSent));
    } catch (e) {
      setTrouble(describe(e));
    }
    setSent(null);
    if (made.length) change([...files, ...made]);
  };
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api(`/products/${p.id}`, 'PATCH', { ...v, files: files.map((f) => f.id) });
    setSaved(true);
    setTold(true);
    reload();
  });
  const left = others.state === 'ready' ? others.data.data.filter((f) => !files.some((x) => x.id === f.id)) : [];
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      {(error || trouble) && <Notice tone="error">{error ?? trouble}</Notice>}
      {told && <Notice tone="success">Saved.</Notice>}
      <Select label="How do buyers get it?" value={v.delivery} onValue={(d) => set({ delivery: d as Product['delivery'] })} options={Object.entries(DELIVERY)}
              hint={{ download: 'They can download it as soon as they’ve paid.', made: 'It’s made for each buyer. You add the finished file to the order, or a connected app does.', access: 'It opens something in Members.', arranged: 'You send it, book it or do it, then mark the order as done.' }[v.delivery]} />
      {v.delivery === 'download' && (
        <div class="field"><span>Files they get</span>
          {files.length > 0 && <ul class="plain-list">{files.map((f, n) => <li key={f.id}><span class="one-line"><strong>{f.title}</strong> <span class="muted small">{size(f.size)}</span></span><span class="row-actions"><Order n={n} of={files.length} name={f.title} move={(by) => change(moved(files, n, by))} /><Button onClick={() => change(files.filter((x) => x.id !== f.id))}>Take off</Button></span></li>)}</ul>}
          <span class="row-actions">
            <label class="btn">{sent === null ? 'Upload a file' : `Sending: ${Math.round(sent * 100)}%`}<input type="file" multiple class="sr-only" onChange={(e) => { void upload(e.currentTarget.files); e.currentTarget.value = ''; }} /></label>
            {left.length > 0 && <select aria-label="Use a file that’s already here" value="" onChange={(e) => { const f = left.find((x) => x.id === e.currentTarget.value); if (f) change([...files, f]); }}><option value="">Use one that’s already here…</option>{left.map((f) => <option key={f.id} value={f.id}>{f.title}</option>)}</select>}
          </span>
        </div>
      )}
      {v.delivery === 'access' && <Field label="What it opens in Members" value={v.member_product} onValue={(member_product) => set({ member_product })} placeholder="tarot-course" hint="The product’s web address name in Members." />}
      <TextArea label="A note for the buyer" rows={2} value={v.delivery_note} onValue={(delivery_note) => set({ delivery_note })} hint="Shown on the product, and on their order."
                placeholder={v.delivery === 'made' ? 'Ready within two days.' : v.delivery === 'arranged' ? 'Posted within three days. Free in Australia.' : ''} />
      <details open={Boolean(p.join_url)}><summary>It’s bought somewhere else</summary>
        <Field label="Address" type="url" value={v.join_url} onValue={(join_url) => set({ join_url })} placeholder="https://…" hint="The product shows a Join button that goes there, in place of Add to cart. For a membership in Members, say." />
      </details>
      <div><Button type="submit" variant="primary" busy={busy} disabled={saved}>Save</Button></div>
    </form>
  );
}

