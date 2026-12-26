# For other apps

The API is at `/api/v1/`, documented at `/api/docs`. Make a key in **Settings > Webhooks and keys** and send it as `Authorization: Bearer <key>`.

## What happens when something is sold

1. Stripe or PayPal says it's paid. Shop records the order and emails a receipt.
2. At the same time, Shop tells:
   - **Ledger** `sale.paid`, to make the invoice
   - **the report maker** `item.ordered`, for each item that has to be made
   - **Members** `sale.paid`, to open what it opens
3. The report maker sends the finished file back. Shop keeps it and makes the buyer a private link.
4. Shop gives **Inbox** the email to send (`item.ready`). If Inbox hasn't taken it in 15 minutes, Shop sends it.

Any of them can be missing. Shop then does the step itself, or puts it in **Orders > To do**.

## Webhooks

**Settings > Connections** for those apps, **Webhooks and keys** for anything else. Each is a POST:

```json
{"id": "evt_…", "type": "sale.paid", "account": "acme", "occurred_at": "2026-12-25T13:43:00.000Z",
 "actor": {"type": "customer", "email": "…", "name": "…"}, "data": {…}}
```

| Event | When | `data` |
|---|---|---|
| `sale.paid` | An order is paid | `order`, `person`, `items` |
| `sale.refunded` | Money goes back | the same, and `amount` |
| `item.ordered` | An item has to be made | `order`, `person`, `item`, `deliver_to`, `status_to`; and `answers`, if the webhook is set to have them |
| `item.ready` | An item is ready | `order`, `person`, `item`. For Inbox also `to`, `subject`, `message` and the buyer's link |
| `item.delivered` | The buyer has been told | `order`, `person`, `item` |
| `product.changed`, `product.removed` | A product on sale is changed, or isn't on sale any more | `product` |

- **Signature:** `X-Studio-Signature: t=<unix time>,v1=<hex>`, where `v1` is the HMAC-SHA256 of `<t>.<body>` with the webhook's secret.
- **Repeats:** a message that isn't answered with a 2xx is tried again with growing gaps for about three days, with the same `id`. Ignore one you've had.
- **Invoices:** answer `sale.paid` with `{"invoice_url": "https://…"}` and the buyer sees it with their order. Or later: `PUT /api/v1/orders/<id>/invoice`.
- Amounts are strings, with tax included: `"79.00"`.

## Making a report

`item.ordered` with answers:

```json
{"order": {"id": "ord_…", "number": 1042}, "person": {"email": "…", "name": "…"},
 "item": {"id": "itm_…", "product": {"id": "prd_…", "slug": "natal-report", "name": "Natal Report"}, "quantity": 1, …},
 "answers": {
   "name": "Sam Lee", "birth_date": "1985-03-14",
   "birth_time": {"known": true, "time": "06:42"},
   "birth_place": {"label": "Fremantle WA, AU", "latitude": -32.0569, "longitude": 115.7439, "time_zone": "Australia/Perth", …}
 },
 "deliver_to": "https://shop.example.com/api/v1/items/itm_…/files",
 "status_to": "https://shop.example.com/api/v1/items/itm_…/status"}
```

Dates and times are local to the place, just as the buyer gave them: never converted. `{"known": false, "time": null}` means they don't know the time. A picture they sent is `{"name", "type", "width", "height", "size", "url"}`: fetch the `url` with your API key.

```sh
curl "$DELIVER_TO" -H "Authorization: Bearer $KEY" -F file=@natal.pdf              # it's done
curl "$STATUS_TO"  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
     -d '{"status": "failed", "reason": "The date is in the future"}'               # or it can't be
```

Sending the file again replaces it, and doesn't email the buyer twice. Up to 50 MB.

## Websites

Pages does all of this by itself.

- `PUT /api/v1/sites` `{"url", "name", "look", "hook_url"}` connects a website, and brings it up to date each time it's published. `look` is `{"css", "before", "after", "attrs", "icon"}`: its styles, and the HTML before and after the main part of a page. The answer has the `secret` its `product.changed` messages are signed with.
- `GET /api/v1/catalogue` is everything on sale, as a website may show it.

**The cart** is for a connected website's own script. No key; only connected websites may use it from a browser.

| | |
|---|---|
| `POST /store/api/carts` | `{"items": [{"product": "natal-report", "quantity": 1}]}` makes a cart. Keep its `id` |
| `GET /store/api/carts/<id>` | What's in it, the total, and `checkout`: where to send the buyer. Add `?mode=dark` for dark |
| `POST /store/api/carts/<id>/items` | Adds some more |
| `PUT /store/api/carts/<id>/items` | Sets how many. 0 takes it out. For a personalised thing, name its `line` too |
| `GET /store/api/products?ids=a,b` | Today's prices, and whether each can be bought |

Add `?lines=true` to any of these, and each personalised thing is a line of its own: `line`, `about` (a few words to tell which is which), `counted` (whether how many means anything) and `change` (the page to change it).

**Something personalised** (`"personal": true` in the catalogue) is filled in on Shop's page before it goes in the cart. Send the visitor to `/store/p/<product>?site=<your origin>&cart=<id>&back=<your page>#<a word of your own>`. They come back to `<your page>#<your word>.<cart id>`. The cart is only used if the browser says your website sent them, so let it send the referrer's origin.

Without a script, link to `/store/p/<product>`.

## StudioHub

Contract 2: sign-in, people, business settings, email, needs attention, search, figures, the events above, and these actions for automations:

| Action | Input |
|---|---|
| `shop.item_done` | `item_id` |
| `shop.link_invoice` | `order_id`, `invoice_url` |

The shop's pages, `/shop/store/`, are public.

## Hosting

| Variable | For |
|---|---|
| `SHOP_STRIPE_PLATFORM_KEY` | Stripe Connect: your platform's secret key. Businesses then connect their own Stripe accounts and paste no keys |
| `SHOP_STRIPE_CONNECT_SECRET` | The signing secret of a Connect webhook at `https://<any account>/shop/store/stripe/connect`, with the events in `billing.HEARS` plus `account.updated` |
| `SHOP_S3_ENDPOINT`, `_BUCKET`, `_REGION`, `_ACCESS_KEY`, `_SECRET_KEY` | File storage for accounts without their own, each under its account id |
