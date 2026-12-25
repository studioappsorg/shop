/** Codes: money off, and gift codes worth a product. */

import { Pages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { formatDay, fromCents, money, toCents } from '../accountSettings';
import { api, type Discount, type GiftCode, type ProductBrief } from '../api';
import { ask, FormBox } from '../box';
import { useTitle } from '../hooks';
import { Link } from '../router';
import { Tabs } from '../tabs';
import { Button, Checkbox, CopyText, count, describe, EmptyState, Field, Loading, Notice, PageHeader, Select, useLoad, useSubmit } from '../ui';

export function Codes() {
  useTitle('Codes');
  return (
    <>
      <PageHeader title="Codes" />
      <Tabs label="Codes" tabs={[
        ['discounts', 'Discounts', () => <Discounts />],
        ['gifts', 'Gifts', () => <Gifts />],
      ]} />
    </>
  );
}

const day = (iso: string) => formatDay(new Date(`${iso}T00:00`));

function when(d: Discount): string {
  const uses = d.max_uses ? `used ${d.uses} of ${count(d.max_uses, 'time')}` : `used ${count(d.uses, 'time')}`;
  const dates = d.starts_on && d.ends_on ? `${day(d.starts_on)} to ${day(d.ends_on)}` : d.ends_on ? `until ${day(d.ends_on)}` : d.starts_on ? `from ${day(d.starts_on)}` : '';
  return [uses, dates].filter(Boolean).join(' · ');
}

function Discounts() {
  const [result, reload] = useLoad(() => api<{ data: Discount[] }>('/discounts'));
  const [products] = useLoad(() => api<{ data: ProductBrief[] }>('/products'));
  const [editing, setEditing] = useState<Discount | 'new' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const remove = async (d: Discount) => { if (await ask(`Delete ${d.code}?`, 'Delete it', 'Nobody can use it any more. Orders that used it stay as they are.')) { setError(null); api(`/discounts/${d.id}`, 'DELETE').then(reload).catch((e) => setError(describe(e))); } };
  const list = products.state === 'ready' ? products.data.data : [];
  const named = (ids: string[]) => ids.map((id) => list.find((p) => p.id === id)?.name).filter(Boolean).join(', ');
  return (
    <>
      <div class="toolbar"><Button variant="primary" onClick={() => setEditing('new')}>Add a code</Button></div>
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={result}>{() => result.state === 'ready' && (result.data.data.length === 0 ? <EmptyState title="No discount codes"><p>Buyers type a code at the checkout for money off.</p></EmptyState> : (
        <Pages items={result.data.data} row={56}>{(shown) => <table class="table stack-table">
          <thead><tr><th>Code</th><th>Takes off</th><th>Used</th><th /></tr></thead>
          <tbody>{shown.map((d) => (
            <tr key={d.id}>
              <td><strong>{d.code}</strong> {!d.active && <span class="badge badge--grey">Off</span>}</td>
              <td>{d.kind === 'percent' ? `${d.value}%` : money(d.value)}{d.products.length > 0 && <div class="muted small">{named(d.products)}</div>}</td>
              <td class="muted small">{when(d)}</td>
              <td class="table__actions"><span class="row-actions"><Button onClick={() => setEditing(d)}>Change</Button><Button variant="danger" onClick={() => void remove(d)}>Delete</Button></span></td>
            </tr>
          ))}</tbody>
        </table>}</Pages>
      ))}</Loading>
      {editing && <EditDiscount initial={editing === 'new' ? null : editing} products={list} onClose={() => setEditing(null)} onDone={() => { setEditing(null); reload(); }} />}
    </>
  );
}

function EditDiscount({ initial, products, onClose, onDone }: { initial: Discount | null; products: ProductBrief[]; onClose: () => void; onDone: () => void }) {
  const [v, setV] = useState({
    code: initial?.code ?? '', kind: initial?.kind ?? 'percent', value: initial ? (initial.kind === 'amount' ? fromCents(initial.value) : String(initial.value)) : '',
    products: initial?.products ?? [], starts_on: initial?.starts_on ?? '', ends_on: initial?.ends_on ?? '', max_uses: initial?.max_uses ? String(initial.max_uses) : '', active: initial?.active ?? true,
  });
  const set = (patch: Partial<typeof v>) => setV({ ...v, ...patch });
  const { busy, error, onSubmit } = useSubmit(async () => {
    const body = { ...v, value: v.kind === 'amount' ? toCents(v.value) : Math.round(Number(v.value)), starts_on: v.starts_on || null, ends_on: v.ends_on || null, max_uses: Number(v.max_uses || 0) };
    await (initial ? api(`/discounts/${initial.id}`, 'PUT', body) : api('/discounts', 'POST', body));
    onDone();
  });
  return (
    <FormBox title={initial ? initial.code : 'Add a discount code'} action={initial ? 'Save' : 'Add'} busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      <div class="form-grid">
        <Field label="Code" value={v.code} onValue={(code) => set({ code: code.toUpperCase() })} required placeholder="SOLSTICE" />
        <span />
        <Select label="Takes off" value={v.kind} onValue={(kind) => set({ kind: kind as Discount['kind'] })} options={[['percent', 'A percentage'], ['amount', 'An amount, once per order']]} />
        <Field label={v.kind === 'percent' ? 'Percent' : 'Amount'} type="number" min={0} step="any" value={v.value} onValue={(value) => set({ value })} required placeholder={v.kind === 'percent' ? '20' : '10.00'} />
        <label class="field"><span>From</span><input type="date" value={v.starts_on} onInput={(e) => set({ starts_on: e.currentTarget.value })} /></label>
        <label class="field"><span>Until (that day too)</span><input type="date" value={v.ends_on} onInput={(e) => set({ ends_on: e.currentTarget.value })} /></label>
        <Field label="Most times it can be used" type="number" min={0} value={v.max_uses} onValue={(max_uses) => set({ max_uses })} placeholder="No limit" />
      </div>
      {products.length > 1 && <details open={v.products.length > 0}><summary>Only for some products</summary>{products.map((p) => <Checkbox key={p.id} label={p.name} checked={v.products.includes(p.id)} onChecked={(on) => set({ products: on ? [...v.products, p.id] : v.products.filter((x) => x !== p.id) })} />)}</details>}
      <Checkbox label="It can be used" checked={v.active} onChecked={(active) => set({ active })} />
    </FormBox>
  );
}

const STATE: Record<GiftCode['state'], [string, string]> = { unused: ['Not used yet', 'blue'], used: ['Used', 'green'], expired: ['Run out', 'grey'], cancelled: ['Cancelled', 'grey'] };

function Gifts() {
  const [result, reload] = useLoad(() => api<{ data: GiftCode[]; redeem: string }>('/gift-codes'));
  const [products] = useLoad(() => api<{ data: ProductBrief[] }>('/products'));
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cancel = async (g: GiftCode) => { if (await ask(`Cancel ${g.code}?`, 'Cancel it', 'It stops working.')) { setError(null); api(`/gift-codes/${g.id}/cancel`, 'POST').then(reload).catch((e) => setError(describe(e))); } };
  const list = (products.state === 'ready' ? products.data.data : []).filter((p) => !p.join_url);
  return (
    <>
      <div class="toolbar"><Button variant="primary" disabled={!list.length} onClick={() => setAdding(true)}>Make codes</Button>
        {result.state === 'ready' && <span class="muted small">People use them at <CopyText text={result.data.redeem} /></span>}</div>
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={result}>{() => result.state === 'ready' && (result.data.data.length === 0 ? <EmptyState title="No gift codes"><p>Each is worth one product, once. Buyers get one when they buy a gift, or make some yourself to give away.</p></EmptyState> : (
        <Pages items={result.data.data} row={56}>{(shown) => <table class="table stack-table">
          <thead><tr><th>Code</th><th>Worth</th><th>From</th><th>Status</th><th /></tr></thead>
          <tbody>{shown.map((g) => (
            <tr key={g.id}>
              <td><code>{g.code}</code></td><td>{g.product}</td>
              <td class="muted small">{g.bought ? <>Bought, <Link href={`/orders/${g.bought.id}`}>order #{g.bought.number}</Link>{g.recipient && ` for ${g.recipient}`}</> : g.source === 'test' ? 'You, to test with' : `You${g.note && `: ${g.note}`}`}</td>
              <td><span class={`badge badge--${STATE[g.state][1]}`}>{STATE[g.state][0]}</span><div class="muted small">{g.used_order ? <Link href={`/orders/${g.used_order.id}`}>Order #{g.used_order.number}</Link> : g.state === 'unused' ? `Until ${day(g.expires_on)}` : ''}</div></td>
              <td class="table__actions">{g.state === 'unused' && <Button variant="danger" onClick={() => void cancel(g)}>Cancel</Button>}</td>
            </tr>
          ))}</tbody>
        </table>}</Pages>
      ))}</Loading>
      {adding && <MakeGifts products={list} onClose={() => setAdding(false)} onDone={() => { setAdding(false); reload(); }} />}
    </>
  );
}

function MakeGifts({ products, onClose, onDone }: { products: ProductBrief[]; onClose: () => void; onDone: () => void }) {
  const [product, setProduct] = useState(products[0]!.id);
  const [many, setMany] = useState('1');
  const [note, setNote] = useState('');
  const [test, setTest] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => { await api('/gift-codes', 'POST', { product_id: product, count: Number(many), note, source: test ? 'test' : 'owner' }); onDone(); });
  return (
    <FormBox title="Make gift codes" intro="Each is worth one product, once." action="Make them" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      <Select label="Worth" value={product} onValue={setProduct} options={products.map((p) => [p.id, p.name])} />
      <div class="form-grid"><Field label="How many" type="number" min={1} max={100} value={many} onValue={setMany} required />
        <Field label="What they’re for (only you see it)" value={note} onValue={setNote} placeholder="Podcast giveaway" /></div>
      <Checkbox label="They’re for testing" checked={test} onChecked={setTest} hint="A way to try the whole thing without paying. Test orders aren’t counted in your figures." />
    </FormBox>
  );
}
