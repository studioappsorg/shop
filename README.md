# Shop

Sell things from your own server: reports, downloads, goods, food, anything. Part of
[Studio Apps](https://getstudioapps.com).

- **Products** with as many pictures as you like (light and dark versions, always shown whole), a long description, and headed sections: ingredients, nutrition, what's inside, samples, terms buyers must agree to.
- **Personalised products.** Buyers choose or tell you something before it goes in the cart: a colour and size, a photo to print, a message, birth details. Towns come with their position and time zone, from a list on your server.
- **A cart and checkout** with Stripe and PayPal, discount codes and gifts. The money goes straight to you.
- **Orders** with what's waiting to be done first. Drop a finished file on an order and the buyer is emailed a private link.
- **Your website's design.** Connect [Pages](https://getstudioapps.com/pages), and your products, cart and checkout are part of the site.
- **Works with other apps:** Ledger makes the invoice, a report maker makes the report, Inbox sends the email, Members opens the course. Without them, Shop does its own part or tells you what to do.

## Install

```sh
curl -fsSL https://getstudioapps.com/shop | sudo bash
```

See [install/README.md](install/README.md). Or add it from [StudioHub](https://getstudioapps.com/hub).

## Run it from VS Code

Open this folder and press F5. The first time takes a minute or two. It runs on port 8190.

## Documentation

- [Setting it up](docs/Guide.md): your first product, Stripe, PayPal, trying it out
- [For other apps](docs/Developers.md): the API, webhooks, report makers, websites, StudioHub
- [What's been built and checked](docs/Build-Status.md)

MIT licence. Copyright (c) 2026 Gavin Melhuish. Town names, positions and time zones are from
[GeoNames](https://www.geonames.org), licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
(cut down and packed into `server/studioapps/shop/data/places.tsv.gz`).
