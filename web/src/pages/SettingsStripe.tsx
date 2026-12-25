/** Settings: taking payments, through Stripe. */

import { useState } from 'preact/hooks';
import { api, type StripeInfo } from '../api';
import { ask } from '../box';
import { Button, CopyText, describe, Field, formatDate, Loading, Notice, useLoad, useSubmit } from '../ui';

export function StripeCard() {
  const [result, reload] = useLoad(() => api<StripeInfo>('/settings/stripe'));
  return <Loading result={result}>{() => result.state === 'ready' && <Card s={result.data} reload={reload} />}</Loading>;
}

function Card({ s, reload }: { s: StripeInfo; reload: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const stop = async () => {
    if (!(await ask('Stop taking cards?', 'Stop taking them', 'Refunds for card payments then have to be made in Stripe.'))) return;
    setError(null);
    api('/settings/stripe', 'DELETE').then(reload).catch((e) => setError(describe(e)));
  };
  return (
    <section class="card form-card">
      <h2>Cards</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {s.connected ? (
        <p>Connected to Stripe{s.business && <> as <strong>{s.business}</strong></>}. {s.test_mode && <span class="badge badge--amber">Test mode</span>}</p>
      ) : <p class="muted">Connect Stripe to take cards. Payments go straight to your own Stripe account.</p>}
      {s.connected && (s.webhook_set ? (
        <p class="muted small">{s.heard_at ? `Stripe last reported something ${formatDate(s.heard_at)}.` : "Stripe hasn't reported anything yet. It will with your first sale."}</p>
      ) : <Webhook s={s} reload={reload} />)}
      {s.hosted ? <Onboard s={s} /> : <Key s={s} reload={reload} />}
      {s.connected && s.test_mode && <Notice>Nobody is really charged in test mode. Pay with card 4242 4242 4242 4242, any later date and any code. When it all works, connect your live key.</Notice>}
      {s.connected && !s.hosted && <div><Button variant="danger" onClick={() => void stop()}>Stop taking cards</Button></div>}
    </section>
  );
}

/** On the hosted service: the business's own Stripe account, with no keys to paste. */
function Onboard({ s }: { s: StripeInfo }) {
  const { busy, error, onSubmit } = useSubmit(async () => { const { url } = await api<{ url: string }>('/settings/stripe/onboard', 'POST'); (window.top ?? window).location.href = url; });
  if (s.can_charge) return null;
  return <form class="form" onSubmit={onSubmit}>{error && <Notice tone="error">{error}</Notice>}{s.connected && <Notice>Stripe needs a little more from you before you can sell.</Notice>}<div><Button type="submit" variant="primary" busy={busy}>{s.connected ? 'Finish connecting Stripe' : 'Connect Stripe'}</Button></div></form>;
}

function Key({ s, reload }: { s: StripeInfo; reload: () => void }) {
  const [key, setKey] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => { await api('/settings/stripe/connect', 'POST', { secret_key: key.trim() }); setKey(''); reload(); });
  return (
    <form class="form" onSubmit={onSubmit}>
      {error && <Notice tone="error">{error}</Notice>}
      <Field label={s.connected ? 'Change the secret key' : 'Secret key'} type="password" value={key} onValue={setKey} autoComplete="off" placeholder="sk_live_…"
             hint="In Stripe: Developers > API keys. Start with a test key (sk_test_…) to try it out." />
      <div><Button type="submit" variant={s.connected ? 'plain' : 'primary'} busy={busy} disabled={!key}>Connect</Button></div>
    </form>
  );
}

function Webhook({ s, reload }: { s: StripeInfo; reload: () => void }) {
  const [secret, setSecret] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => { await api('/settings/stripe', 'PATCH', { webhook_secret: secret.trim() }); reload(); });
  return (
    <form class="inset" onSubmit={onSubmit}>
      <Notice tone="error">One more step: Stripe doesn't know where to report sales, so nothing can be sold yet.</Notice>
      <ol>
        <li>In Stripe, open Developers &gt; Webhooks and add an endpoint with this address: <CopyText text={s.webhook_url} /></li>
        <li>Choose API version <code>{s.version}</code> and these events: <span class="small">{s.events.join(', ')}</span></li>
        <li>Copy its signing secret here.</li>
      </ol>
      {error && <Notice tone="error">{error}</Notice>}
      <Field label="Signing secret" type="password" value={secret} onValue={setSecret} placeholder="whsec_…" />
      <div><Button type="submit" variant="primary" busy={busy} disabled={!secret}>Save</Button></div>
    </form>
  );
}
