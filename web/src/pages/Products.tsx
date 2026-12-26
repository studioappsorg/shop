/** What the shop sells: the list, and adding one. */

import { Pages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { money, toCents } from '../accountSettings';
import { api, type Delivery, type Product, type ProductBrief, type Question, type StartingSet, type Status, type StoreView } from '../api';
import { FormBox } from '../box';
import { useTitle } from '../hooks';
import { moved, Order } from '../lists';
import { Link, navigate, rowLink } from '../router';
import { Button, describe, EmptyState, Field, Loading, Notice, PageHeader, Select, useLoad, useSubmit } from '../ui';

const STATUS: Record<Status, [string, string]> = {
  draft: ['Not on sale', 'grey'], live: ['On sale', 'green'], sold_out: ['Sold out', 'amber'], archived: ['Archived', 'grey'],
};

export function StatusBadge({ status }: { status: Status }) {
  const [label, colour] = STATUS[status];
  return <span class={`badge badge--${colour}`}>{label}</span>;
}

export const DELIVERY: Record<Delivery, string> = {
  download: 'Download', made: 'Made to order', access: 'Access in Members', arranged: 'Sent or arranged by you',
};

/** A picture small, whole, whatever its shape. */
export function Thumb({ src, alt = '' }: { src?: string; alt?: string }) {
  return <span class="thumb">{src ? <img src={src} alt={alt} loading="lazy" /> : null}</span>;
}

export function Products() {
  useTitle('Products');
  const [archived, setArchived] = useState(false);
  const [ordering, setOrdering] = useState(false);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, reload] = useLoad(() => api<{ data: ProductBrief[] }>(`/products?archived=${archived}`), [archived]);
  const [shop] = useLoad(() => api<StoreView>('/settings/store'));
  const list = result.state === 'ready' ? result.data.data : [];
  const move = (n: number, by: number) => {
    setError(null);
    api('/products/order', 'PUT', { ids: moved(list, n, by).map((p) => p.id) }).then(reload).catch((e) => setError(describe(e)));
  };
  return (
    <>
      <PageHeader title="Products" actions={<>
        {shop.state === 'ready' && <a class="btn" href={`${shop.data.path}/`} target="_blank" rel="noopener">See your shop</a>}
        {list.length > 1 && <Button onClick={() => setOrdering(!ordering)}>{ordering ? 'Done' : 'Change the order'}</Button>}
        <Button variant="primary" onClick={() => setAdding(true)}>Add a product</Button>
      </>} />
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={result}>{() => list.length === 0 ? (
        <EmptyState title="No products yet"><p>Add something personalised, a download, or anything else you sell.</p></EmptyState>
      ) : (
        <Pages items={list} row={64}>{(shown) => (
          <table class="table products-table stack-table">
            <thead><tr><th colSpan={2}>Product</th><th>How they get it</th><th class="num">Price</th><th class="num">Sold</th>{ordering && <th />}</tr></thead>
            <tbody>{shown.map((p) => {
              const n = list.indexOf(p);
              return (
                <tr key={p.id} {...rowLink(`/products/${p.id}`)}>
                  <td class="products-table__pic"><Thumb src={p.picture?.small} /></td>
                  <td><Link href={`/products/${p.id}`} class="row-link"><strong>{p.name}</strong></Link> <StatusBadge status={p.status} />{p.category && <div class="muted small">{p.category}</div>}</td>
                  <td class="small muted">{p.join_url ? 'Bought somewhere else' : <>{p.personal && <>Personalised<br /></>}{DELIVERY[p.delivery]}</>}</td>
                  <td class="num">{p.price ? money(p.price) : 'Free'}</td><td class="num">{p.sold.toLocaleString()}</td>
                  {ordering && <td class="table__actions"><Order n={n} of={list.length} name={p.name} move={(by) => move(n, by)} /></td>}
                </tr>
              );
            })}</tbody>
          </table>
        )}</Pages>
      )}</Loading>
      <p class="small"><button type="button" class="link-btn" onClick={() => setArchived(!archived)}>{archived ? 'Hide archived products' : 'Show archived products'}</button></p>
      {adding && <NewProduct onClose={() => setAdding(false)} />}
    </>
  );
}

interface Kind { key: string; name: string; about: string; delivery: Delivery; sections?: string }

const KINDS: Kind[] = [
  { key: 'personal', name: 'Personalised product', about: 'Buyers choose or tell you something: a size, a photo, a birth date', delivery: 'made' },
  { key: 'download', name: 'Something to download', about: 'A book, a recording, a template', delivery: 'download', sections: 'reports' },
  { key: 'food', name: 'Food or drink', about: 'With ingredients, allergens and nutrition', delivery: 'arranged', sections: 'food' },
  { key: 'goods', name: 'Something you send', about: 'Goods, or anything you arrange yourself', delivery: 'arranged', sections: 'goods' },
];

/** What a personalised product starts by asking: the sets ticked, and how it reaches the buyer. */
interface Personal { sets: string[]; delivery: Delivery | null }

/** Most things with a size or a photo are posted; most made from a date are a file. */
const POSTED = new Set(['colour_size', 'own_picture', 'personal']);
const reaches = (p: Personal): Delivery => p.delivery ?? (p.sets.some((s) => POSTED.has(s)) ? 'arranged' : 'made');

/** A new product, with the right questions and information already in it. */
async function makeProduct(kind: Kind, personal: Personal, sets: StartingSet[], name: string, price: number): Promise<Product> {
  const own = kind.key === 'personal';
  const delivery = own ? reaches(personal) : kind.delivery;
  const about = own ? (delivery === 'made' ? 'reports' : 'goods') : kind.sections;
  const questions: Question[] = [];
  if (own) for (const s of sets) if (s.kind === 'questions' && personal.sets.includes(s.id)) questions.push(...s.content.filter((q) => !questions.some((x) => x.key === q.key)));
  const sections = sets.find((s) => s.id === about && !s.own)?.content ?? [];
  const made = await api<Product>('/products', 'POST', { name, price });
  return api<Product>(`/products/${made.id}`, 'PATCH', { delivery, questions, sections: sections.map((section) => ({ section })) });
}

/** Tick what buyers give you. Every part of it can be changed afterwards. */
function PersonalPicker({ sets, value: v, onValue }: { sets: StartingSet[]; value: Personal; onValue: (v: Personal) => void }) {
  return (
    <>
      <fieldset class="field picks"><legend>What do buyers choose or tell you?</legend>
        {sets.filter((s) => s.kind === 'questions').map((s) => (
          <label key={s.id} class={`pick${v.sets.includes(s.id) ? ' is-active' : ''}`}>
            <input type="checkbox" checked={v.sets.includes(s.id)} onChange={(e) => onValue({ ...v, sets: e.currentTarget.checked ? [...v.sets, s.id] : v.sets.filter((x) => x !== s.id) })} />{s.name}
          </label>
        ))}
        <small class="muted">Tick any that suit. You can change these and add your own questions next.</small>
      </fieldset>
      <Select label="How do they get it?" value={reaches(v)} onValue={(d) => onValue({ ...v, delivery: d as Delivery })}
              options={[['made', 'As a file you make for them, such as a PDF'], ['arranged', 'You post it, or arrange it yourself']]} />
    </>
  );
}

export function KindPicker({ kind, onKind }: { kind: Kind; onKind: (k: Kind) => void }) {
  return (
    <fieldset class="field kinds"><legend>What is it?</legend>
      {KINDS.map((k) => (
        <label key={k.key} class={`kind${k.key === kind.key ? ' is-active' : ''}`}>
          <input type="radio" name="kind" checked={k.key === kind.key} onChange={() => onKind(k)} />
          <span><strong>{k.name}</strong><small class="muted">{k.about}</small></span>
        </label>
      ))}
    </fieldset>
  );
}

export function useNewProduct(onMade: (p: Product) => void) {
  const [kind, setKind] = useState<Kind>(KINDS[0]!);
  const [name, setName] = useState('');
  const [price, setPrice] = useState('');
  const [personal, setPersonal] = useState<Personal>({ sets: [], delivery: null });
  const [found] = useLoad(() => api<{ data: StartingSet[] }>('/sets'));
  const sets = found.state === 'ready' ? found.data.data : [];
  const { busy, error, onSubmit } = useSubmit(async () => onMade(await makeProduct(kind, personal, sets, name.trim(), toCents(price))));
  const fields = (
    <>
      <KindPicker kind={kind} onKind={setKind} />
      {kind.key === 'personal' && <PersonalPicker sets={sets} value={personal} onValue={setPersonal} />}
      <div class="form-grid">
        <Field label="Name" value={name} onValue={setName} required placeholder={kind.key === 'personal' ? 'Birth chart report' : ''} />
        <Field label="Price" type="number" min={0} step="any" value={price} onValue={setPrice} required placeholder="79.00" hint="With tax included." />
      </div>
    </>
  );
  return { fields, busy, error, onSubmit };
}

function NewProduct({ onClose }: { onClose: () => void }) {
  const { fields, busy, error, onSubmit } = useNewProduct((p) => navigate(`/products/${p.id}?tab=${p.questions.length || p.delivery === 'made' ? 'questions' : 'pictures'}`));
  return (
    <FormBox title="Add a product" action="Add" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      {fields}
    </FormBox>
  );
}
