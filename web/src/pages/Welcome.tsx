/** The first steps, straight after setting up and again from Help. Nothing changes until a button is
 * pressed, so running them again is safe. */

import type { ComponentChildren } from 'preact';
import { useState } from 'preact/hooks';
import { api, type DashboardInfo, type Product } from '../api';
import { Link, navigate } from '../router';
import { useHub, useIsOwner } from '../session';
import { Button, Loading, Notice, PageHeader, useLoad } from '../ui';
import { useNewProduct } from './Products';

export function Welcome() {
  const owner = useIsOwner();
  const hub = useHub();
  const [info, reload] = useLoad(() => api<DashboardInfo>('/dashboard'));
  const [product, setProduct] = useState<Product | null>(null);
  const done = (key: string) => info.state === 'ready' && Boolean(info.data.steps.find((s) => s.key === key)?.done);
  const steps: Array<[title: string, done: boolean, body: () => ComponentChildren]> = [
    ['Your first product', product !== null || done('product'), () => <First onMade={(p) => { setProduct(p); reload(); }} />],
    ['Fill it in, and put it on sale', done('live'), () => (
      <div class="form"><p>Add a picture and a description, then press Put it on sale. Everything has a tab of its own.</p>
        <div><Button variant="primary" onClick={() => navigate(product ? `/products/${product.id}?tab=pictures` : '/products')}>Open {product?.name ?? 'your products'}</Button></div></div>
    )],
    ...(owner ? [['Take payments', done('payments'), () => (
      <div class="form"><p>Connect Stripe for cards, PayPal, or both. It takes a few minutes, and you only do it once. The money goes straight to you.</p>
        <div><Button variant="primary" onClick={() => navigate('/settings?tab=payments')}>Set up payments</Button></div></div>
    )] as [string, boolean, () => ComponentChildren]] : []),
    ...(owner && !hub ? [['Email', done('email'), () => (
      <div class="form"><p>So buyers get their receipt, and the link to what they’ve bought.</p>
        <div><Button variant="primary" onClick={() => navigate('/settings?tab=email')}>Set up email</Button></div></div>
    )] as [string, boolean, () => ComponentChildren]] : []),
  ];
  const at = steps.findIndex(([, d]) => !d);
  return (
    <>
      <PageHeader title="Let's get you selling" intro="A few quick steps. You can change everything later." />
      <Loading result={info}>{() => (
        <ol class="steps">
          {steps.map(([title, d, body], n) => (
            <li key={title} class={`step${d ? ' is-done' : ''}${n === at ? ' is-open' : ''}`}>
              <div class="step__head"><span class="step__mark" aria-hidden="true">{d ? '✓' : n + 1}</span><h2>{title}</h2></div>
              {n === at && <div class="step__body">{body()}</div>}
            </li>
          ))}
        </ol>
      )}</Loading>
      {info.state === 'ready' && at < 0 && <Notice tone="success">You’re ready to sell. Try it yourself with a test code, from <Link href="/codes?tab=gifts">Codes</Link>.</Notice>}
    </>
  );
}

function First({ onMade }: { onMade: (p: Product) => void }) {
  const { fields, busy, error, onSubmit } = useNewProduct(onMade);
  return (
    <form class="form" onSubmit={onSubmit}>
      {error && <Notice tone="error">{error}</Notice>}
      {fields}
      <div><Button type="submit" variant="primary" busy={busy}>Add it</Button></div>
    </form>
  );
}
