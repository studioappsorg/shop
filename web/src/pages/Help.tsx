/**
 * Shop ·
 * web/src/pages/Help.tsx
 *
 * Short answers to the common questions, one click from anywhere.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import type { ComponentChildren } from 'preact';
import { Link } from '../router';
import { useHub } from '../session';
import { PageHeader } from '../ui';

function questions(hub: boolean): Array<[string, ComponentChildren]> {
  return [
    ['How do people buy something?', <>Put the product on sale, then share its address from the top of its page. Or connect your website under <Link href="/settings?tab=apps">Settings, Connections</Link>, and your products and cart are part of it.</>],
    ['How do I sell something personalised?', <>Add a product and choose Personalised product, then tick what buyers give you: birth details, a colour and size, a photo, a message. Change it, or write your own questions, under Personalise. Buyers fill it in before it goes in their cart.</>],
    ['Do birth places come with a time zone?', <>Yes. Buyers choose their town from a list, so you get its position and time zone too.</>],
    ['How do I send a finished report?', <>Open the order and drop the file on it. The buyer is emailed a private link straight away. A connected report maker can do this for you.</>],
    ['Who can see what buyers told me?', <>Only the people who work here. Their answers are locked in the database, each time an order is opened is noted, and they’re deleted a while after delivery. Settings, Shop, Selling says how long.</>],
    ['How do I add nutrition or terms?', <>Open the product and choose Information. Add a section: writing, a table or files. Tick “Buyers must agree” for terms.</>],
    ['How do gifts work?', <>Tick “It can be bought as a gift” on the product. The buyer gets a card to print or send with a code; whoever it’s for uses the code and gives their own details.</>],
    ['Can I try it without paying?', <>Yes. Under <Link href="/codes?tab=gifts">Codes, Gifts</Link>, make a code and tick “They’re for testing”. The order works like a real one, and isn’t counted.</>],
    ['How do I refund someone?', <>Open the order, choose Payment, and press Refund. Choose which items.</>],
    ['Why didn’t an email arrive?', hub
      ? <>Email is set up in StudioHub. Anything that failed shows on the left, under What to do next.</>
      : <>Check <Link href="/settings?tab=email">Settings, Email</Link> and send a test. Anything that failed shows on the left, under What to do next.</>],
    ['Where is my data?', <>On your server. Download a copy any time from <Link href="/settings?tab=backups">Settings, Backups</Link>. Town names and places come from <a href="https://www.geonames.org" target="_blank" rel="noopener">GeoNames</a> (CC BY 4.0).</>],
  ];
}

export function Help() {
  const hub = useHub();
  return (
    <>
      <PageHeader title="Help" intro="Quick answers. Click a question." />
      <div class="help">
        {questions(hub).map(([q, a]) => (
          <details class="card" key={q} name="help">
            <summary><strong>{q}</strong></summary>
            <p class="help-answer">{a}</p>
          </details>
        ))}
        <p class="muted small">Getting started again: <Link href="/welcome">the first steps</Link>.</p>
      </div>
    </>
  );
}
