/**
 * The panels beside every screen. Left: what to do next, and what's coming up. Right: how to do
 * what this screen is for, in a few short steps, with the exact words on the buttons.
 */

import type { PanelContent } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, changes, type DashboardInfo } from './api';
import { prefsBoolean } from './prefsx';
import { money } from './accountSettings';
import { Link } from './router';
import { useHub, useIsOwner, useSession } from './session';

// ---------------------------------------------------------------------------
// Left: what to do next

export function useNextSteps(address: string): PanelContent {
  const { session } = useSession();
  const account = session.account?.id;
  const [info, setInfo] = useState<DashboardInfo | null>(null);
  useEffect(() => {
    if (!account) return;
    let current = true;
    let soon: ReturnType<typeof setTimeout>;
    const read = () => void api<DashboardInfo>('/dashboard').then((d) => current && setInfo(d)).catch(() => undefined);
    const changed = () => { clearTimeout(soon); soon = setTimeout(read, 500); };
    read();
    changes.addEventListener('change', changed);
    return () => {
      current = false;
      clearTimeout(soon);
      changes.removeEventListener('change', changed);
    };
  }, [address, account]);
  return { title: 'What to do next', count: info?.attention.length ?? 0, body: info && <NextSteps info={info} /> };
}

/** What gets a shop selling, until it's done (or hidden). */
const SET_UP: Record<string, { title: string; detail: string; href: string; owners?: boolean; alone?: boolean }> = {
  product: { title: 'Add your first product', detail: 'A few quick steps', href: '/welcome' },
  live: { title: 'Put a product on sale', detail: 'Fill it in first', href: '/products' },
  payments: { title: 'Set up payments', detail: 'So people can pay you', href: '/settings?tab=payments', owners: true },
  email: { title: 'Set up email', detail: 'For receipts and links', href: '/settings?tab=email', owners: true, alone: true },
  sale: { title: 'Make your first sale', detail: 'Share a product’s address', href: '/products' },
};

function Next({ href, title, detail, now }: { href: string; title: string; detail: string; now?: boolean }) {
  return (
    <li class={`next${now ? ' next--now' : ''}`}>
      <Link href={href} class="next__link"><strong>{title}</strong>{detail && <span>{detail}</span>}</Link>
    </li>
  );
}

function NextSteps({ info }: { info: DashboardInfo }) {
  const owner = useIsOwner();
  const hub = useHub();
  const [hidden, setHidden] = prefsBoolean('guide_hidden', false);
  const setUp = hidden ? [] : info.steps.filter((s) => !s.done && SET_UP[s.key] && (owner || !SET_UP[s.key]!.owners) && !(hub && SET_UP[s.key]!.alone));
  return (
    <>
      <ul class="next-list">
        {info.attention.map((a) => <Next key={a.key} now={a.level === 'urgent'} href={a.link} title={a.text} detail="" />)}
        {setUp.slice(0, info.attention.length ? 1 : 2).map((s) => <Next key={s.key} {...SET_UP[s.key]!} />)}
        {!info.attention.length && !setUp.length && <li class="muted">Nothing waiting. You’re up to date.</li>}
      </ul>
      {setUp.length > 0 && <p class="next-hide"><button type="button" class="link-btn small" onClick={() => setHidden(true)}>Hide set-up tips</button></p>}
      <h3 class="side-title">This month</h3>
      <dl class="side-figures">
        {info.figures.taken_month !== undefined && <div><dt>Taken</dt><dd>{money(info.figures.taken_month, info.figures.currency)}</dd></div>}
        <div><dt>Orders</dt><dd>{info.figures.orders_month.toLocaleString()}</dd></div>
        <div><dt>Last 7 days</dt><dd>{info.figures.orders_week.toLocaleString()}</dd></div>
      </dl>
    </>
  );
}

// ---------------------------------------------------------------------------
// Right: how to

interface Help { steps?: string[]; good?: string[] }

/** Most specific first: the first that matches is used. `alone`: only where Shop isn't behind StudioHub. */
const HELP: Array<[screen: RegExp, help: Help, alone?: true]> = [
  [/^\/orders\/.+tab=answers/, { steps: ['Press Copy all to use them somewhere else.', 'Something wrong? Press Put right.'], good: ['Dates and times are just as the buyer gave them.', 'They’re deleted a while after delivery.'] }],
  [/^\/orders\/.+tab=payment/, { steps: ['Press Refund.', 'Choose which items.', 'Press Refund again.'], good: ['The money goes back the way it came.'] }],
  [/^\/orders\/.+tab=history/, { good: ['Everything that’s happened to this order, and who did it.'] }],
  [/^\/orders\/.+/, { steps: ['Drop the finished file on the item.', 'Or press Mark as done.'], good: ['The buyer is emailed a private link.', 'A corrected file replaces the first.'] }],
  [/^\/orders\?tab=all/, { good: ['Type a number, a name or an email to find an order.', 'Press one to open it.'] }],
  [/^\/orders/, { steps: ['Press an order to open it.', 'Do what it needs.', 'It leaves this list by itself.'], good: ['The oldest is at the top.'] }],

  [/^\/products\/.+tab=pictures/, { steps: ['Drop your pictures in.', 'Press ↑ to move one up. The first is the main one.', 'Press Describe it on each.'], good: ['Add a dark version if a picture looks wrong in dark mode.'] }],
  [/^\/products\/.+tab=description/, { steps: ['Write about it.', 'Press Save.'], good: ['Type / for headings, lists, tables and pictures.'] }],
  [/^\/products\/.+tab=information/, { steps: ['Choose a set of sections, or press Add a section.', 'Press Fill it in on each.'], good: ['Empty sections aren’t shown.', 'Share a section to use it on many products.'] }],
  [/^\/products\/.+tab=questions/, { steps: ['Choose a ready-made set, or press Add a question.', 'Change any of them to suit: your own colours, sizes or words.'], good: ['Buyers fill it in before it goes in their cart.', 'Each one they buy is filled in by itself.'] }],
  [/^\/products\/.+tab=delivery/, { steps: ['Say how buyers get it.', 'For a download, add its file.', 'Press Save.'] }],
  [/^\/products\/.+/, { steps: ['Go through the tabs from left to right.', 'Press Put it on sale.'], good: ['Nobody can buy it until then.'] }],
  [/^\/products/, { steps: ['Press Add a product.', 'Say what kind it is, its name and price.', 'Fill in the tabs, then put it on sale.'] }],

  [/^\/codes\?tab=gifts/, { steps: ['Press Make codes.', 'Choose the product, and how many.', 'Give them to people.'], good: ['Tick “for testing” to try your shop without paying.'] }],
  [/^\/codes/, { steps: ['Press Add a code.', 'Say what it takes off.', 'Tell people the code.'], good: ['Buyers type it on the last page of the checkout.'] }],

  [/^\/settings\?tab=payments/, { steps: ['Choose Cards or PayPal.', 'Paste in what it asks for.', 'Press Connect.'], good: ['Start with test keys: nobody is charged.', 'You can have both: people choose how to pay.', 'The money goes straight to you.'] }],
  [/^\/settings\?tab=email/, { steps: ['Fill in the details from your email provider.', 'Press Save.', 'Press Send a test.'], good: ['You only do this once.'] }],
  [/^\/settings\?tab=apps/, { good: ['You don’t need any of these to sell.', 'Messages sent shows what each app was told, and lets you send it again.'] }],
  [/^\/settings\?tab=files/, { good: ['Most people can leave this alone.', 'For lots of big files, Cloudflare R2 is better.'] }],
  [/^\/settings\?tab=webhooks/, { good: ['Most people never need this page.', 'It’s for connecting other programs.'] }],
  [/^\/settings\?tab=backups/, { steps: ['Press Download a backup.', 'Keep the file somewhere safe.'], good: ['It holds everything in this account.', 'Restoring one replaces what’s here now.'] }],
  [/^\/settings/, { steps: ['Add your logo and colour.', 'Under Selling, put in where to tell you about orders.', 'Press Save.'], good: ['To take payments, choose Payments.'] }],
  [/^\/users/, { steps: ['Press Add someone.', 'Put in their name, email and a first password.', 'Tell them the password.'], good: ['These are the people who work here, not your buyers.'] }, true],
  [/^\/users/, { good: ['Add people and change what they can do in StudioHub.'] }],
  [/^\/help/, { good: ['Click a question to see its answer.'] }],
  [/^\/welcome/, { good: ['Do these in order. It takes a few minutes.', 'You can change everything later.'] }],
  [/^\/accounts/, { good: ['Each business here is kept completely apart.'] }],
  [/^\/account/, { good: ['Changing your password logs you out everywhere else.'] }],
];

export function useHelp(address: string): PanelContent {
  const hub = useHub();
  const help = HELP.find(([screen, , alone]) => screen.test(address) && !(alone && hub))?.[1] ?? { good: ['Choose a section at the top.'] };
  return {
    title: 'How to',
    body: (
      <div class="howto">
        {help.steps && <ol class="howto__steps">{help.steps.map((s) => <li key={s}>{s}</li>)}</ol>}
        {help.steps && help.good && <h3 class="side-title">Good to know</h3>}
        {help.good && <ul class="howto__good">{help.good.map((g) => <li key={g}>{g}</li>)}</ul>}
        {address !== '/help' && <p class="howto__more"><Link href="/help">More answers</Link></p>}
      </div>
    ),
  };
}
