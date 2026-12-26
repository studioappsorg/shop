# What's been built and checked

## 0.2.0

Checked by the tests on every change: buying with a pretend Stripe and PayPal (paid once however many times they say so, refused when the amount or signature is wrong, refunds), two sets of birth details in one order, personalised products with choices and a picture, filled in from a website and back, unclear towns, answers sealed and deleted, gifts, discounts, terms kept as agreed to, links that run out, webhooks and their signatures, Inbox not answering, a connected website's cart and design, backup and restore, and running behind a real StudioHub and Caddy.

Checked in a browser: every screen, and buying from the first page to the order, on a computer and a phone.

Not checked yet:

- Real payments. Stripe and PayPal have to be tried with their own test keys.
- Ledger, Inbox and Members don't take Shop's messages yet, and there's no report maker yet. Shop's side is ready.
