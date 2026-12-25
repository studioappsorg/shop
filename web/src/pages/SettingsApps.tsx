/** Settings: other apps, the websites that show the products, what's been sent, and plain webhooks. */

import { Pages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, type AppKind, type Message, type Site, type Webhook } from '../api';
import { ask, FormBox } from '../box';
import { Button, Checkbox, CopyText, describe, Field, formatDate, Loading, Notice, useLoad, useSubmit } from '../ui';

const APPS: Array<{ key: Exclude<AppKind, ''>; name: string; does: string; without: string }> = [
  { key: 'ledger', name: 'Ledger', does: 'Is told about each sale and refund, so it can make the tax invoice.', without: 'Shop emails its own receipt.' },
  { key: 'reports', name: 'A report maker', does: 'Is sent each order that has to be made, with the buyer’s answers, and sends the finished file back.', without: 'Each one waits in Orders for you to add the file.' },
  { key: 'inbox', name: 'Inbox', does: 'Sends the “your report is ready” email, so replies land with you.', without: 'Shop sends that email itself.' },
  { key: 'members', name: 'Members', does: 'Opens a course or membership when it’s bought here.', without: 'You open it yourself, and mark the order done.' },
];

function useHooks() {
  const [result, reload] = useLoad(() => api<{ data: Webhook[]; events: string[] }>('/webhooks'));
  const [secret, setSecret] = useState<{ words: string; app: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const act = (work: Promise<unknown>) => { setError(null); work.then(reload).catch((e) => setError(describe(e))); };
  const messages = (
    <>
      {secret && <Notice tone="success">Give {secret.app} this signing secret, so it knows messages are from Shop. It won’t be shown again: <CopyText text={secret.words} /></Notice>}
      {error && <Notice tone="error">{error}</Notice>}
    </>
  );
  return { result, reload, act, messages, setSecret };
}

function How({ w }: { w: Webhook }) {
  if (!w.active) return <span class="badge badge--grey">Off</span>;
  if (!w.last) return <span class="muted small">Nothing sent yet</span>;
  if (w.last.status === 'sent') return <span class="muted small">Last told {formatDate(w.last.created_at)}</span>;
  return <span class="badge badge--red">{w.last.last_error || 'Not getting through'}</span>;
}

export function AppsCard() {
  const { result, reload, act, messages, setSecret } = useHooks();
  const [adding, setAdding] = useState<(typeof APPS)[number] | null>(null);
  const remove = async (w: Webhook, name: string) => { if (await ask(`Disconnect ${name}?`, 'Disconnect', 'It isn’t told about anything after this.')) act(api(`/webhooks/${w.id}`, 'DELETE')); };
  return (
    <section class="card form-card">
      <h2>Apps</h2>
      <p class="muted small">Shop works on its own. Connect these when you want them to take over a step. The other app has to be able to receive Shop’s messages too.</p>
      {messages}
      <Loading result={result}>{() => result.state === 'ready' && (
        <ul class="plain-list">{APPS.map((a) => {
          const w = result.data.data.find((x) => x.app === a.key);
          return (
            <li key={a.key}>
              <span><strong>{a.name}</strong> {w && <How w={w} />}<div class="muted small">{a.does}{!w && ` Without it: ${a.without.replace(/^(Each|You)/, (x) => x.toLowerCase())}`}</div>{w && <div class="muted small one-line">{w.url}</div>}</span>
              <span class="row-actions">
                {w && <Button onClick={() => act(api(`/webhooks/${w.id}`, 'PATCH', { active: !w.active }))}>{w.active ? 'Pause' : 'Start again'}</Button>}
                {w ? <Button variant="danger" onClick={() => void remove(w, a.name)}>Disconnect</Button> : <Button onClick={() => setAdding(a)}>Connect</Button>}
              </span>
            </li>
          );
        })}</ul>
      )}</Loading>
      {adding && <ConnectApp app={adding} onClose={() => setAdding(null)} onAdded={(s) => { setSecret({ words: s, app: adding.name }); setAdding(null); reload(); }} />}
    </section>
  );
}

function ConnectApp({ app, onAdded, onClose }: { app: (typeof APPS)[number]; onAdded: (secret: string) => void; onClose: () => void }) {
  const [url, setUrl] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => { onAdded((await api<Webhook>('/webhooks', 'POST', { app: app.key, url, answers: app.key === 'reports' })).secret ?? ''); });
  return (
    <FormBox title={`Connect ${app.name}`} intro={app.does} action="Connect" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      <Field label="Where it takes messages" type="url" value={url} onValue={setUrl} required placeholder="https://…" />
      {app.key === 'reports' && <Notice>It’s sent what the buyer told you, such as birth details, because it can’t make the report without them. It sends the file back with an API key: make it one under Webhooks and keys.</Notice>}
    </FormBox>
  );
}

export function SitesCard() {
  const [result, reload] = useLoad(() => api<{ data: Site[] }>('/sites'));
  const [error, setError] = useState<string | null>(null);
  const remove = async (s: Site) => { if (await ask(`Disconnect ${s.name || s.origin}?`, 'Disconnect', 'Its cart stops working, until it’s connected again in Pages.')) { setError(null); api(`/sites/${s.id}`, 'DELETE').then(reload).catch((e) => setError(describe(e))); } };
  return (
    <section class="card form-card">
      <h2>Websites</h2>
      <p class="muted small">In Pages, open Settings, Studio Apps, then Shop. Your products go on the website, and the cart and checkout wear its design.</p>
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={result}>{() => result.state === 'ready' && (result.data.data.length === 0 ? <p class="muted">None yet. Your shop still works at its own address.</p> : (
        <ul class="plain-list">{result.data.data.map((s) => (
          <li key={s.id}><span><strong>{s.name || s.origin.replace(/^https?:\/\//, '')}</strong><div class="muted small">{s.origin} · design from {formatDate(s.updated_at)}</div></span>
            <Button variant="danger" onClick={() => void remove(s)}>Disconnect</Button></li>
        ))}</ul>
      ))}</Loading>
    </section>
  );
}

const STATUS: Record<string, [string, string]> = { sent: ['Sent', 'green'], waiting: ['Waiting', 'amber'], failed: ['Failed', 'red'], skipped: ['Done another way', 'grey'] };

export function MessagesCard() {
  const [result, reload] = useLoad(() => api<{ data: Message[] }>('/messages'));
  const [error, setError] = useState<string | null>(null);
  const again = (m: Message) => { setError(null); api(`/messages/${m.id}/again`, 'POST').then(() => setTimeout(reload, 6000)).then(reload).catch((e) => setError(describe(e))); };
  const to = (m: Message) => APPS.find((a) => a.key === m.app)?.name ?? (m.url ?? '').replace(/^https?:\/\//, '').split('/')[0];
  return (
    <section class="card form-card">
      <div class="card__titlebar"><h2>Messages sent</h2><Button onClick={reload}>Refresh</Button></div>
      <p class="muted small">What Shop has told other apps, for the last 30 days. If one doesn’t answer, it’s tried again for three days.</p>
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={result}>{() => result.state === 'ready' && (result.data.data.length === 0 ? <p class="muted">None yet.</p> : (
        <Pages items={result.data.data} row={58} head={20}>{(shown) => <ul class="plain-list">{shown.map((m) => {
          const [words, colour] = STATUS[m.status] ?? [m.status, 'grey'];
          return (
            <li key={m.id}><span><strong>{to(m)}</strong> <code>{m.event}</code> <span class={`badge badge--${colour}`}>{words}</span><div class="muted small">{formatDate(m.created_at)}{m.last_error && ` · ${m.last_error}`}</div></span>
              {m.status !== 'skipped' && <Button onClick={() => again(m)}>Send again</Button>}</li>
          );
        })}</ul>}</Pages>
      ))}</Loading>
    </section>
  );
}

export function WebhooksCard() {
  const { result, reload, act, messages, setSecret } = useHooks();
  const [adding, setAdding] = useState(false);
  const remove = async (w: Webhook) => { if (await ask('Remove this webhook?', 'Remove it', w.url)) act(api(`/webhooks/${w.id}`, 'DELETE')); };
  return (
    <section class="card form-card">
      <div class="card__titlebar"><h2>Other webhooks</h2><Button variant="primary" onClick={() => setAdding(true)}>Add a webhook</Button></div>
      <p class="muted small">For anything else that wants to hear what happens here.</p>
      {messages}
      <Loading result={result}>{() => {
        if (result.state !== 'ready') return null;
        const list = result.data.data.filter((w) => !w.app);
        return (
          <>
            {list.length === 0 && <p class="muted">None yet.</p>}
            <ul class="plain-list">{list.map((w) => (
              <li key={w.id}><span class="step-words"><strong class="one-line">{w.url}</strong><div class="muted small">{w.events.includes('*') ? 'Everything' : w.events.join(', ')}{w.answers && ', with answers'}</div><How w={w} /></span>
                <Button variant="danger" onClick={() => void remove(w)}>Remove</Button></li>
            ))}</ul>
            {adding && <Add events={result.data.events} onClose={() => setAdding(false)} onAdded={(s) => { setAdding(false); setSecret({ words: s, app: 'it' }); reload(); }} />}
          </>
        );
      }}</Loading>
    </section>
  );
}

function Add({ events, onAdded, onClose }: { events: string[]; onAdded: (secret: string) => void; onClose: () => void }) {
  const [url, setUrl] = useState('');
  const [chosen, setChosen] = useState<string[]>([]);
  const [answers, setAnswers] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => { onAdded((await api<Webhook>('/webhooks', 'POST', { url, events: chosen.length ? chosen : ['*'], answers })).secret ?? ''); });
  return (
    <FormBox title="Add a webhook" action="Add" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      <Field label="Address" type="url" value={url} onValue={setUrl} required placeholder="https://…" />
      <details><summary>Only some events</summary>{events.map((e) => <Checkbox key={e} label={<code>{e}</code>} checked={chosen.includes(e)} onChecked={(on) => setChosen(on ? [...chosen, e] : chosen.filter((x) => x !== e))} />)}</details>
      <Checkbox label="Send what buyers told you, with item.ordered" checked={answers} onChecked={setAnswers} hint="Birth details, say. Only tick this if it needs them." />
    </FormBox>
  );
}
