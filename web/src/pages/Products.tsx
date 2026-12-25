/** What the shop sells: the list, and adding one. */

import { Pages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { money, toCents } from '../accountSettings';
import { api, type Delivery, type Product, type ProductBrief, type StartingSet, type Status, type StoreView } from '../api';
import { FormBox } from '../box';
import { useTitle } from '../hooks';
import { moved, Order } from '../lists';
import { Link, navigate, rowLink } from '../router';
import { Button, describe, EmptyState, Field, Loading, Notice, PageHeader, useLoad, useSubmit } from '../ui';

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
        <EmptyState title="No products yet"><p>Add a report, a download, or anything else you sell.</p></EmptyState>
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
                  <td class="small muted">{p.join_url ? 'Bought somewhere else' : DELIVERY[p.delivery]}</td>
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

interface Kind { key: string; name: string; about: string; delivery: Delivery; questions?: string; sections?: string }

const KINDS: Kind[] = [
  { key: 'birth', name: 'Astrology report', about: 'Asks for birth details, and is made for each buyer', delivery: 'made', questions: 'birth', sections: 'reports' },
  { key: 'download', name: 'Something to download', about: 'A book, a recording, a template', delivery: 'download', sections: 'reports' },
  { key: 'food', name: 'Food or drink', about: 'With ingredients, allergens and nutrition', delivery: 'arranged', sections: 'food' },
  { key: 'goods', name: 'Something you send', about: 'Goods, or anything you arrange yourself', delivery: 'arranged', sections: 'goods' },
  { key: 'made', name: 'Something else made to order', about: 'You write what to ask', delivery: 'made' },
];

/** A new product, with the right questions and information already in it. */
export async function makeProduct(kind: Kind, name: string, price: number): Promise<Product> {
  const [made, sets] = await Promise.all([
    api<Product>('/products', 'POST', { name, price }),
    api<{ data: StartingSet[] }>('/sets'),
  ]);
  const content = (id?: string) => sets.data.find((s) => s.id === id && !s.own)?.content ?? [];
  return api<Product>(`/products/${made.id}`, 'PATCH', {
    delivery: kind.delivery, questions: content(kind.questions), sections: content(kind.sections).map((section) => ({ section })),
  });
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
  const { busy, error, onSubmit } = useSubmit(async () => onMade(await makeProduct(kind, name.trim(), toCents(price))));
  const fields = (
    <>
      <KindPicker kind={kind} onKind={setKind} />
      <div class="form-grid">
        <Field label="Name" value={name} onValue={setName} required placeholder={kind.key === 'birth' ? 'Natal Report' : ''} />
        <Field label="Price" type="number" min={0} step="any" value={price} onValue={setPrice} required placeholder="79.00" hint="With tax included." />
      </div>
    </>
  );
  return { fields, busy, error, onSubmit };
}

function NewProduct({ onClose }: { onClose: () => void }) {
  const { fields, busy, error, onSubmit } = useNewProduct((p) => navigate(`/products/${p.id}?tab=pictures`));
  return (
    <FormBox title="Add a product" action="Add" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      {fields}
    </FormBox>
  );
}
