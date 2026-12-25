/** Settings: how the shop looks and runs, and where it is. */

import { useState } from 'preact/hooks';
import { api, type Picture, type StoreSettings, type StoreView } from '../api';
import { useDirty } from '../hooks';
import { useHub } from '../session';
import { Button, Checkbox, CopyText, describe, Field, Loading, Notice, TextArea, useLoad, useSubmit } from '../ui';
import { uploadPicture } from '../upload';

export function StoreCard({ part }: { part: 'look' | 'selling' }) {
  const [result, reload] = useLoad(() => api<StoreView>('/settings/store'));
  return <Loading result={result}>{() => result.state === 'ready' && (part === 'look' ? <Look initial={result.data} reload={reload} /> : <Selling initial={result.data} />)}</Loading>;
}

/** Each part saves only its own. */
async function save(patch: Partial<StoreSettings>): Promise<void> {
  const { url, path, logo_picture, logo_dark_picture, ...rest } = await api<StoreView>('/settings/store');
  await api('/settings/store', 'PUT', { ...rest, ...patch });
}

function Look({ initial, reload }: { initial: StoreView; reload: () => void }) {
  const [v, setV] = useState({ accent: initial.accent, intro: initial.intro });
  const [saved, setSaved] = useState(true);
  const [error, setError] = useState<string | null>(null);
  useDirty(!saved);
  const set = (patch: Partial<typeof v>) => { setV({ ...v, ...patch }); setSaved(false); };
  const form = useSubmit(async () => { await save(v); setSaved(true); });
  const logo = (which: 'logo' | 'logo_dark', file: File | null) => {
    setError(null);
    (file ? uploadPicture(file).then((p) => p.id) : Promise.resolve('')).then((id) => save({ [which]: id })).then(reload).catch((e) => setError(describe(e)));
  };
  return (
    <form class="card form-card" onSubmit={form.onSubmit}>
      <h2>Look</h2>
      <p class="muted small">Your shop is at <CopyText text={`${initial.url}/`} /> Opened from a website you’ve connected, it wears that website’s design instead.</p>
      {(form.error || error) && <Notice tone="error">{form.error ?? error}</Notice>}
      <div class="form-grid">
        <Logo label="Logo" picture={initial.logo_picture} onFile={(f) => logo('logo', f)} />
        <Logo label="Logo for dark mode" picture={initial.logo_dark_picture} onFile={(f) => logo('logo_dark', f)} dark />
        <label class="field"><span>Colour</span><input type="color" value={v.accent} onInput={(e) => set({ accent: e.currentTarget.value })} /></label>
      </div>
      <TextArea label="At the top of the shop" value={v.intro} onValue={(intro) => set({ intro })} hint="A few words of welcome. Markdown works." />
      <div><Button type="submit" variant="primary" busy={form.busy} disabled={saved}>Save</Button></div>
    </form>
  );
}

function Logo({ label, picture, onFile, dark }: { label: string; picture: Picture | null; onFile: (file: File | null) => void; dark?: boolean }) {
  return (
    <div class="field"><span>{label}</span>
      {picture && <span class={`logo-shown${dark ? ' logo-shown--dark' : ''}`}><img src={picture.url} alt="" /></span>}
      <span class="row-actions"><label class="btn">{picture ? 'Change it' : 'Choose a picture'}<input type="file" accept="image/*" class="sr-only" onChange={(e) => { const f = e.currentTarget.files?.[0]; if (f) onFile(f); }} /></label>
        {picture && <Button onClick={() => onFile(null)}>Remove</Button>}</span>
    </div>
  );
}

function Selling({ initial: i }: { initial: StoreView }) {
  const [v, setV] = useState({ support_email: i.support_email, notify_email: i.notify_email, privacy_url: i.privacy_url, tax_name: i.tax_name, tax_rate: String(i.tax_rate || ''), keep_days: String(i.keep_days), users_refund: i.users_refund });
  const [saved, setSaved] = useState(true);
  useDirty(!saved);
  const set = (patch: Partial<typeof v>) => { setV({ ...v, ...patch }); setSaved(false); };
  const { busy, error, onSubmit } = useSubmit(async () => { await save({ ...v, tax_rate: Number(v.tax_rate || 0), keep_days: Number(v.keep_days || 90) }); setSaved(true); });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Selling</h2>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="form-grid">
        <Field label="Tell this address about each order" type="email" value={v.notify_email} onValue={(notify_email) => set({ notify_email })} placeholder="you@example.com" />
        <Field label="Buyers’ replies go to" type="email" value={v.support_email} onValue={(support_email) => set({ support_email })} />
        <Field label="Tax included in prices" value={v.tax_name} onValue={(tax_name) => set({ tax_name })} placeholder="GST" hint="Leave it empty if you don’t charge any." />
        <Field label="Tax rate, %" type="number" min={0} step="any" value={v.tax_rate} onValue={(tax_rate) => set({ tax_rate })} placeholder="10" />
        <Field label="Privacy page" type="url" value={v.privacy_url} onValue={(privacy_url) => set({ privacy_url })} placeholder="https://…" />
        <Field label="Keep buyers’ answers, in days" type="number" min={1} value={v.keep_days} onValue={(keep_days) => set({ keep_days })} hint="After delivery. Birth details and other answers are then deleted." />
      </div>
      <Checkbox label="People who aren’t owners can refund orders" checked={v.users_refund} onChecked={(users_refund) => set({ users_refund })} />
      <div><Button type="submit" variant="primary" busy={busy} disabled={saved}>Save</Button></div>
    </form>
  );
}

interface ShopAddress {
  host: string;
  status: '' | 'waiting' | 'certificate' | 'live' | 'problem';
  detail: string;
  record: { type: string; name: string; value: string } | null;
  url: string;
  hub_url: string;
  can_choose: boolean;
}

const STATE: Record<string, string> = {
  waiting: 'Waiting for the DNS record',
  certificate: 'Getting a certificate. This usually takes a minute or two.',
  live: 'Live',
  problem: 'There is a problem',
};

/** Where the shop is: StudioHub's address, or a name of the business's own. */
export function AddressCard() {
  const hub = useHub();
  const [result, reload] = useLoad(() => api<ShopAddress>('/settings/address'));
  if (!hub) return <section class="card form-card"><h2>Where the shop is</h2><p class="muted">Its address is the one Shop was installed at. Behind StudioHub it can have a name of its own.</p></section>;
  return <Loading result={result}>{() => result.state === 'ready' && <AddressForm initial={result.data} reload={reload} />}</Loading>;
}

function AddressForm({ initial, reload }: { initial: ShopAddress; reload: () => void }) {
  const [a, setA] = useState(initial);
  const [own, setOwn] = useState(Boolean(initial.host));
  const [host, setHost] = useState(initial.host);
  const save = useSubmit(async () => { setA(await api<ShopAddress>('/settings/address', 'PUT', { host })); });
  const check = useSubmit(async () => { setA(await api<ShopAddress>('/settings/address/check', 'POST')); });
  const drop = useSubmit(async () => { setA(await api<ShopAddress>('/settings/address', 'DELETE')); setOwn(false); setHost(''); reload(); });
  const error = save.error || check.error || drop.error;
  return (
    <div class="card form-card">
      <h2>Where the shop is</h2>
      <p class="muted small">People go to <CopyText text={`${a.url}/`} /></p>
      {error && <Notice tone="error">{error}</Notice>}
      {!a.can_choose && <p class="muted">A name of your own for the shop comes with StudioHub.</p>}
      {a.can_choose && <>
        <label class="field radio-row"><input type="radio" name="where" checked={!own} onChange={() => setOwn(false)} /> <span>On your StudioHub address: <code>{a.hub_url}/</code></span></label>
        <label class="field radio-row"><input type="radio" name="where" checked={own} onChange={() => setOwn(true)} /> <span>On a name of its own, like <code>shop.yourbusiness.com</code></span></label>
        {own && <form class="stack" onSubmit={save.onSubmit}>
          <Field label="Name" value={host} onValue={setHost} placeholder="shop.yourbusiness.com" hint="A name on your own domain." />
          <div><Button type="submit" variant="primary" busy={save.busy}>{a.host && a.host === host.trim().toLowerCase() ? 'Save' : 'Use this name'}</Button></div>
        </form>}
        {a.host && <>
          <Notice tone={a.status === 'live' ? 'success' : a.status === 'problem' ? 'error' : 'info'}>
            <strong>{a.host}</strong>: {STATE[a.status] ?? a.status}
            {a.status !== 'live' && a.detail && <div class="small">{a.detail}</div>}
            {a.status === 'waiting' && a.record && <p class="small">Add this record where your domain's DNS is kept: <strong>{a.record.type}</strong> · name <code>{a.record.name}</code> · value <code>{a.record.value}</code>. StudioHub checks every few minutes.</p>}
            {a.status === 'live' && <p class="small">Links in emails use it, and the old address sends people on to it.</p>}
          </Notice>
          <span class="row-actions">
            {a.status !== 'live' && <Button busy={check.busy} onClick={() => check.onSubmit(new Event("click"))}>Check now</Button>}
            {!own && <Button busy={drop.busy} onClick={() => drop.onSubmit(new Event("click"))}>Go back to the StudioHub address</Button>}
          </span>
        </>}
      </>}
    </div>
  );
}
