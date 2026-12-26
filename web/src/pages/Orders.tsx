/** Orders: what's waiting, everything else, and one order. */

import { Pages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { money } from '../accountSettings';
import { api, apiUrl, uploadForm, type ItemStatus, type Order, type OrderBrief, type OrderItem } from '../api';
import { ask, askFor, FormBox } from '../box';
import { useTitle } from '../hooks';
import { Link, rowLink } from '../router';
import { useIsOwner } from '../session';
import { Tabs } from '../tabs';
import { size } from '../upload';
import { Button, Checkbox, count, describe, EmptyState, Field, formatDate, Loading, Notice, PageHeader, Select, TextArea, useDebounced, useLoad, useSubmit } from '../ui';

const STATUS: Record<OrderBrief['status'], [words: string, colour: string]> = {
  started: ['Not paid', 'grey'], pending: ['Payment on hold', 'amber'], paid: ['Paid', 'blue'], completed: ['Done', 'green'],
  refunded: ['Refunded', 'grey'], disputed: ['Payment questioned', 'red'], failed: ['Payment failed', 'grey'],
};

type Doing = Pick<OrderBrief['items'][number], 'status' | 'delivery' | 'trouble' | 'check_place' | 'gift'>;

function doing(i: Doing): [words: string, colour: string] {
  if (i.status === 'waiting' && i.trouble) return ['Couldn’t be made', 'red'];
  if (i.status === 'waiting' && i.check_place) return ['Place to check', 'red'];
  const words: Record<ItemStatus, [string, string]> = {
    waiting: [{ made: 'To make', arranged: 'To do', access: 'Waiting for Members', download: 'Waiting' }[i.delivery], 'amber'],
    making: ['Being made', 'blue'], ready: ['Ready, being emailed', 'blue'],
    delivered: [i.gift ? 'Gift sent' : i.delivery === 'arranged' || i.delivery === 'access' ? 'Done' : 'Sent', 'green'], refunded: ['Refunded', 'grey'],
  };
  return words[i.status];
}

function Badge({ of: [words, colour] }: { of: [string, string] }) {
  return <span class={`badge badge--${colour}`}>{words}</span>;
}

export function Orders() {
  useTitle('Orders');
  return (
    <>
      <PageHeader title="Orders" />
      <Tabs label="Orders" tabs={[
        ['todo', 'To do', () => <List view="todo" />],
        ['all', 'All', () => <List view="all" />],
      ]} />
    </>
  );
}

function List({ view }: { view: 'todo' | 'all' }) {
  const [typed, setTyped] = useState('');
  const [page, setPage] = useState(1);
  const q = useDebounced(typed);
  const [result] = useLoad(() => api<{ data: OrderBrief[]; count: number; per_page: number }>(`/orders?view=${view}&page=${page}&q=${encodeURIComponent(q)}`), [view, page, q]);
  return (
    <>
      {view === 'all' && (
        <div class="toolbar"><input type="search" class="toolbar__search" aria-label="Find an order" placeholder="Find an order: number, name, email or product" value={typed}
                                    onInput={(e) => { setTyped(e.currentTarget.value); setPage(1); }} /></div>
      )}
      <Loading result={result}>{() => {
        if (result.state !== 'ready') return null;
        const { data, count: found, per_page } = result.data;
        if (!data.length) {
          return view === 'todo'
            ? <EmptyState title="Nothing to do"><p>Orders you need to do something about are listed here.</p></EmptyState>
            : <EmptyState title={q ? 'Nothing found' : 'No orders yet'}>{!q && <p>They’ll be here as people buy.</p>}</EmptyState>;
        }
        const pages = Math.ceil(found / per_page);
        return (
          <>
            <Pages items={data} row={52}>{(shown) => (
              <table class="table orders-table">
                <thead><tr><th>Order</th><th>Who</th><th>What</th><th class="num">Total</th><th>When</th></tr></thead>
                <tbody>{shown.map((o) => (
                  <tr key={o.id} {...rowLink(`/orders/${o.id}`)}>
                    <td><Link href={`/orders/${o.id}`} class="row-link"><strong>#{o.number}</strong></Link>{o.test && <> <span class="badge badge--grey">Test</span></>}</td>
                    <td class="one-line">{o.name || o.email || <span class="muted">Deleted</span>}</td>
                    <td><ul class="what">{o.items.map((i) => <li key={i.id}><span class="one-line">{i.name}{i.quantity > 1 && ` × ${i.quantity}`}</span> {o.status === 'paid' || o.status === 'completed' ? <Badge of={doing(i)} /> : null}</li>)}</ul></td>
                    <td class="num">{money(o.total, o.currency)}{o.status !== 'paid' && o.status !== 'completed' && <div><Badge of={STATUS[o.status]} /></div>}</td>
                    <td class="small muted">{formatDate(o.paid_at ?? o.created_at)}</td>
                  </tr>
                ))}</tbody>
              </table>
            )}</Pages>
            {pages > 1 && <p class="row-actions pager"><Button disabled={page <= 1} onClick={() => setPage(page - 1)}>Newer</Button><span class="muted small">{page} of {pages}</span><Button disabled={page >= pages} onClick={() => setPage(page + 1)}>Older</Button></p>}
          </>
        );
      }}</Loading>
    </>
  );
}

// ---------------------------------------------------------------------------
// One order

export function OrderPage({ id }: { id: string }) {
  const [result, reload] = useLoad(() => api<Order>(`/orders/${id}`), [id]);
  return <Loading result={result}>{() => result.state === 'ready' && <OrderBody order={result.data} reload={reload} />}</Loading>;
}

function OrderBody({ order: o, reload }: { order: Order; reload: () => void }) {
  useTitle(`Order ${o.number}`);
  const asked = o.items.some((i) => i.questions.length > 0);
  return (
    <>
      <PageHeader title={`Order #${o.number}`} intro={[o.name, o.email].filter(Boolean).join(' · ') || 'The buyer’s details have been deleted.'} />
      <Tabs label={`Order ${o.number}`} tabs={[
        ['items', 'Items', () => <Items order={o} reload={reload} />],
        ...(asked ? [['answers', 'Answers', () => <Answers order={o} reload={reload} />] as [string, string, () => preact.JSX.Element]] : []),
        ['payment', 'Payment', () => <Payment order={o} reload={reload} />],
        ['history', 'History', () => <History order={o} />],
      ]} />
    </>
  );
}

const OPEN = new Set<ItemStatus>(['waiting', 'making', 'ready']);

function Items({ order: o, reload }: { order: Order; reload: () => void }) {
  return <div class="order-items">{o.items.map((i) => <Item key={i.id} item={i} order={o} reload={reload} />)}</div>;
}

/** The colour and size and so on, where whoever's packing it looks first. */
const chosen = (i: OrderItem) => i.answers.filter((a) => a.kind === 'choice' && a.value).map((a) => `${a.label}: ${a.words}`).join(' · ');

function Item({ item: i, order: o, reload }: { item: OrderItem; order: Order; reload: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const live = (o.status === 'paid' || o.status === 'completed') && i.status !== 'refunded';
  const act = (work: Promise<unknown>) => { setError(null); return work.then(reload).catch((e) => setError(describe(e))); };
  const send = async (files: FileList | null) => {
    if (!files?.length) return;
    setSending(true);
    const many = files.length > 1;
    await act((async () => {
      for (const file of Array.from(files)) {
        const form = new FormData();
        form.append('file', file);
        await uploadForm(`/items/${i.id}/files${many ? '?wait=true' : ''}`, form);
      }
      if (many) await api(`/items/${i.id}/deliver`, 'POST');
    })());
    setSending(false);
  };
  const remove = async (id: string, title: string) => { if (await ask(`Take ${title} off this order?`, 'Take it off', 'The buyer can’t download it any more.')) void act(api(`/items/${i.id}/files/${id}`, 'DELETE')); };
  return (
    <section class="card form-card">
      <div class="card__titlebar"><h2>{i.name}{i.quantity > 1 && ` × ${i.quantity}`}</h2><Badge of={doing({ ...i, gift: Boolean(i.gift) })} /></div>
      {error && <Notice tone="error">{error}</Notice>}
      {i.trouble && i.status === 'waiting' && <Notice tone="error">It couldn’t be made: {i.trouble}</Notice>}
      {i.check_place && i.status !== 'delivered' && <Notice tone="error">The buyer’s town wasn’t in the list. Check it under Answers.</Notice>}
      {chosen(i) && <p>{chosen(i)}</p>}
      {i.gift && <p class="muted">A gift{i.gift.to && ` for ${i.gift.to}`}. {i.gifts.length === 1 ? 'Its code' : 'Their codes'}: {i.gifts.map((g, n) => <span key={g.id}>{n > 0 && ', '}<code>{g.code}</code> {g.used_order ? <>(used, <Link href={`/orders/${g.used_order.id}`}>order #{g.used_order.number}</Link>)</> : g.state === 'unused' ? '(not used yet)' : `(${g.state})`}</span>)}</p>}
      {i.files.length > 0 && (
        <ul class="plain-list">{i.files.map((f) => (
          <li key={f.id}><span class="one-line"><strong>{f.title}</strong> <span class="muted small">{size(f.size)}</span></span>
            <span class="row-actions"><a class="btn" href={apiUrl(`/items/${i.id}/files/${f.id}`)}>Open</a><Button variant="danger" onClick={() => void remove(f.id, f.title)}>Take off</Button></span></li>
        ))}</ul>
      )}
      {live && !i.gift && i.delivery === 'made' && (
        <label class="dropzone" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); void send(e.dataTransfer?.files ?? null); }}>
          {sending ? <span role="status">Sending…</span> : <><strong>{i.status === 'delivered' ? 'Drop a corrected file here to replace it' : 'Drop the finished file here, or choose it'}</strong>
            <span class="muted small">{i.status === 'delivered' ? 'The buyer isn’t emailed again unless you press Email them again.' : 'The buyer is emailed a private link straight away.'}</span>
            <input type="file" multiple onChange={(e) => { void send(e.currentTarget.files); e.currentTarget.value = ''; }} /></>}
        </label>
      )}
      {live && !i.gift && (
        <div class="actions">
          {i.delivery === 'arranged' && OPEN.has(i.status) && <Button variant="primary" onClick={() => void act(api(`/items/${i.id}/deliver`, 'POST'))}>Mark as done</Button>}
          {i.delivery === 'access' && OPEN.has(i.status) && <Button onClick={() => void act(api(`/items/${i.id}/deliver`, 'POST'))}>I’ve given them access</Button>}
          {i.delivery === 'made' && i.status === 'waiting' && !i.files.length && <Button onClick={() => void act(api(`/items/${i.id}/status`, 'POST', { status: 'started' }))}>I’ve started it</Button>}
          {i.delivery === 'made' && i.files.length > 0 && <Button variant={OPEN.has(i.status) ? 'primary' : 'plain'} onClick={() => void act(api(`/items/${i.id}/deliver`, 'POST'))}>{OPEN.has(i.status) ? 'Send it' : 'Email them again'}</Button>}
        </div>
      )}
    </section>
  );
}

function Answers({ order: o, reload }: { order: Order; reload: () => void }) {
  const [fixing, setFixing] = useState<OrderItem | null>(null);
  const [copied, setCopied] = useState('');
  const asked = o.items.filter((i) => i.questions.length > 0);
  return (
    <div class="order-items">
      {asked.map((i) => (
        <section key={i.id} class="card form-card">
          <div class="card__titlebar"><h2>{i.name}</h2>
            {i.answers.length > 0 && <span class="row-actions">
              <Button onClick={() => void navigator.clipboard?.writeText(i.answers_text).then(() => setCopied(i.id))}>{copied === i.id ? 'Copied' : 'Copy all'}</Button>
              {i.status !== 'delivered' && i.status !== 'refunded' && <Button onClick={() => setFixing(i)}>Put right</Button>}
            </span>}
          </div>
          {i.check_place && <Notice tone="error">Their town wasn’t in the list. Press Put right, and choose the nearest one that is.</Notice>}
          {i.answers.length ? <dl class="answers">{i.answers.map((a) => <div key={a.key}><dt>{a.label}</dt><dd class="pre">{a.kind === 'picture' && a.value ? <Sent item={i} name={a.key} words={a.words} /> : a.words || '—'}</dd></div>)}</dl>
            : <p class="muted">{i.gift ? 'Whoever the gift is for answers these when they use their code.' : i.answers_gone ? 'Deleted. What buyers tell you is only kept for a while after delivery.' : 'Nothing yet.'}</p>}
        </section>
      ))}
      {fixing && <PutRight item={fixing} onClose={() => setFixing(null)} onDone={() => { setFixing(null); reload(); }} />}
    </div>
  );
}

/** A picture the buyer sent: small here, and just as they sent it when it's opened. */
function Sent({ item, name, words }: { item: OrderItem; name: string; words: string }) {
  const url = apiUrl(`/items/${item.id}/pictures/${name}`);
  return <a class="sent-picture" href={url} target="_blank" rel="noopener"><img src={url} alt="" loading="lazy" /><span>{words}</span></a>;
}

/** The answers as the form has them. */
function asForm(i: OrderItem): Record<string, string> {
  const form: Record<string, string> = {};
  for (const a of i.answers) {
    const v = a.value as { known?: boolean; time?: string | null; label?: string; typed?: string; picture?: string } | string | number | boolean | null | undefined;
    if (a.kind === 'time' && v && typeof v === 'object') {
      if (v.known) form[a.key] = v.time ?? ''; else form[`${a.key}_unknown`] = '1';
    } else if (a.kind === 'place' && v && typeof v === 'object') form[a.key] = v.label ?? v.typed ?? '';
    else if (a.kind === 'picture' && v && typeof v === 'object') form[a.key] = v.picture ?? '';
    else if (a.kind === 'tick') form[a.key] = v ? '1' : '';
    else form[a.key] = v === null || v === undefined ? '' : String(v);
  }
  return form;
}

function PutRight({ item: i, onClose, onDone }: { item: OrderItem; onClose: () => void; onDone: () => void }) {
  const [form, setForm] = useState(() => asForm(i));
  const set = (key: string, value: string) => setForm({ ...form, [key]: value });
  const { busy, error, onSubmit } = useSubmit(async () => { await api(`/items/${i.id}/answers`, 'PUT', { answers: form }); onDone(); });
  return (
    <FormBox title="Put their answers right" intro="Check with the buyer first. Do this before the work starts." action="Save" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      {i.questions.map((q) => {
        const value = form[q.key] ?? '';
        const change = (v: string) => set(q.key, v);
        if (q.kind === 'tick') return <Checkbox key={q.key} label={q.label} checked={Boolean(value)} onChecked={(on) => change(on ? '1' : '')} />;
        if (q.kind === 'long') return <TextArea key={q.key} label={q.label} value={value} onValue={change} />;
        if (q.kind === 'choice') return <Select key={q.key} label={q.label} value={value} onValue={change} options={[['', '—'], ...q.options.map((x): [string, string] => [x, x])]} />;
        if (q.kind === 'time') return (
          <div key={q.key}><Field label={q.label} value={value} onValue={change} placeholder="06:42" />
            {q.unknown && <Checkbox label="They don’t know the time" checked={Boolean(form[`${q.key}_unknown`])} onChecked={(on) => set(`${q.key}_unknown`, on ? '1' : '')} />}</div>
        );
        if (q.kind === 'picture') return value ? <div key={q.key} class="field"><span>{q.label}</span><Sent item={i} name={q.key} words="Their picture stays as it is" /></div> : null;
        if (q.kind === 'place') return <PlaceField key={q.key} label={q.label} value={value} onValue={change} />;
        return <Field key={q.key} label={q.label} value={value} onValue={change} placeholder={q.kind === 'date' ? '1985-03-14' : ''} />;
      })}
    </FormBox>
  );
}

function PlaceField({ label, value, onValue }: { label: string; value: string; onValue: (v: string) => void }) {
  const q = useDebounced(value, 200);
  const [found] = useLoad(() => (q.length > 1 ? api<{ data: Array<{ label: string; time_zone: string }> }>(`/places?q=${encodeURIComponent(q)}`) : Promise.resolve({ data: [] })), [q]);
  const options = found.state === 'ready' ? found.data.data.filter((p) => p.label !== value) : [];
  return (
    <div>
      <Field label={label} value={value} onValue={onValue} />
      {options.length > 0 && <div class="row-actions places">{options.slice(0, 5).map((p) => <button key={p.label} type="button" class="chip" onClick={() => onValue(p.label)}>{p.label}</button>)}</div>}
    </div>
  );
}

const PROVIDER: Record<string, string> = { stripe: 'Card, through Stripe', paypal: 'PayPal', free: 'Nothing to pay' };

function Payment({ order: o, reload }: { order: Order; reload: () => void }) {
  const owner = useIsOwner();
  const [refunding, setRefunding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState('');
  const act = (work: Promise<unknown>, words: string) => { setError(null); setDone(''); work.then(() => { setDone(words); reload(); }).catch((e) => setError(describe(e))); };
  const forget = async () => { if (await ask('Delete who the buyer is?', 'Delete it', 'Their name, email, answers and files go for good. The amounts stay, for your books.')) act(api(`/orders/${o.id}/forget`, 'POST'), 'Deleted.'); };
  const invoice = async () => { const url = await askFor({ title: 'Link an invoice', intro: 'If your accounting app made one. The buyer sees it with their order.', label: 'Its address', type: 'url', yes: 'Link it', value: o.invoice_url, optional: true }); if (url !== null) act(api(`/orders/${o.id}/invoice`, 'PUT', { invoice_url: url }), 'Saved.'); };
  const canRefund = (o.status === 'paid' || o.status === 'completed') && o.items.some((i) => i.status !== 'refunded');
  return (
    <section class="card form-card">
      {error && <Notice tone="error">{error}</Notice>}
      {done && <Notice tone="success">{done}</Notice>}
      <div class="order-money">
        <dl class="sum">
          {o.items.map((i) => <div key={i.id}><dt>{i.name}{i.quantity > 1 && ` × ${i.quantity}`}{i.status === 'refunded' && <> <span class="muted small">refunded</span></>}</dt><dd>{money(i.price * i.quantity, o.currency)}</dd></div>)}
          {o.discount > 0 && <div><dt>Discount{o.code && ` (${o.code})`}</dt><dd>−{money(o.discount, o.currency)}</dd></div>}
          <div class="sum__total"><dt>Total</dt><dd>{money(o.total, o.currency)}</dd></div>
          {o.tax > 0 && <div class="muted"><dt>Includes {o.tax_name || 'tax'}</dt><dd>{money(o.tax, o.currency)}</dd></div>}
          {o.refunded > 0 && <div><dt>Refunded</dt><dd>−{money(o.refunded, o.currency)}</dd></div>}
        </dl>
        <dl class="answers">
          <div><dt>Status</dt><dd><Badge of={STATUS[o.status]} />{o.test && <> <span class="badge badge--grey">Test: no real money</span></>}</dd></div>
          <div><dt>Paid with</dt><dd>{PROVIDER[o.provider] ?? o.provider}</dd></div>
          <div><dt>Paid</dt><dd>{formatDate(o.paid_at)}</dd></div>
          {o.payment && <div><dt>Payment</dt><dd><code class="small">{o.payment}</code></dd></div>}
          {o.site && <div><dt>From</dt><dd>{o.site.replace(/^https?:\/\//, '')}</dd></div>}
          <div><dt>Invoice</dt><dd>{o.invoice_url && <><a href={o.invoice_url} target="_blank" rel="noopener">Open it</a> · </>}<button type="button" class="link-btn" onClick={() => void invoice()}>{o.invoice_url ? 'Change' : 'Link one'}</button></dd></div>
          {o.agreements.map((a) => <div key={a.title}><dt>Agreed to</dt><dd><details><summary>{a.title}</summary><p class="pre small">{a.body}</p></details></dd></div>)}
        </dl>
      </div>
      <div class="actions">
        {canRefund && <Button variant="danger" onClick={() => setRefunding(true)}>Refund</Button>}
        {o.email && o.paid_at && o.status !== 'refunded' && <Button onClick={() => act(api(`/orders/${o.id}/link`, 'POST'), `A new link is on its way to ${o.email}.`)}>Email them a new link</Button>}
        {owner && o.email && <Button onClick={() => void forget()}>Delete the buyer’s details</Button>}
      </div>
      {refunding && <Refund order={o} onClose={() => setRefunding(false)} onDone={() => { setRefunding(false); setDone('Refunded.'); reload(); }} />}
    </section>
  );
}

function Refund({ order: o, onClose, onDone }: { order: Order; onClose: () => void; onDone: () => void }) {
  const can = o.items.filter((i) => i.status !== 'refunded');
  const [ids, setIds] = useState(can.map((i) => i.id));
  const total = can.filter((i) => ids.includes(i.id)).reduce((sum, i) => sum + i.paid, 0);
  const { busy, error, onSubmit } = useSubmit(async () => { await api(`/orders/${o.id}/refund`, 'POST', { items: ids }); onDone(); });
  return (
    <FormBox title="Refund" intro="The money goes back the way it came. Their downloads of what’s refunded stop, and any gift code stops working." action={`Refund ${money(total, o.currency)}`}
             busy={busy} disabled={!ids.length} error={error} onSubmit={onSubmit} onClose={onClose}>
      {can.map((i) => <Checkbox key={i.id} label={`${i.name}${i.quantity > 1 ? ` × ${i.quantity}` : ''}: ${money(i.paid, o.currency)}`} checked={ids.includes(i.id)}
                                onChecked={(on) => setIds(on ? [...ids, i.id] : ids.filter((x) => x !== i.id))} />)}
    </FormBox>
  );
}

const APPS: Record<string, string> = { ledger: 'Ledger', reports: 'The report maker', inbox: 'Inbox', members: 'Members' };
const TOLD: Record<string, string> = { sent: 'Told', waiting: 'Waiting to tell', failed: 'Couldn’t tell', skipped: 'Gave up on' };

function History({ order: o }: { order: Order }) {
  return (
    <section class="card form-card">
      <ul class="history">{o.history.map((h) => <li key={h.id}><span>{h.words}{h.by_name && <span class="muted"> · {h.by_name}</span>}</span><time class="muted small">{formatDate(h.at)}</time></li>)}</ul>
      {o.sent.length > 0 && <>
        <h3>Other apps</h3>
        <ul class="history">{o.sent.map((m) => <li key={m.id}><span>{TOLD[m.status] ?? m.status} {APPS[m.app] ?? new URL(m.url).host}: <code>{m.event}</code>{m.last_error && <div class="small muted">{m.last_error}{m.attempts > 1 && `, ${count(m.attempts, 'try', 'tries')}`}</div>}</span><time class="muted small">{formatDate(m.created_at)}</time></li>)}</ul>
      </>}
    </section>
  );
}

