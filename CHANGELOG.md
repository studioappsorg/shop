# Changelog

## 0.2.0 — 26 December 2026

- **Personalised products.** Astrology report was one kind of product; now anything can ask buyers to
  choose or tell you something: a T-shirt's colour and size, a photo to print, a birth date for a
  numerology reading, full birth details. Add a product, choose Personalised product, and tick what
  buyers give you. Change any of it, or write your own questions, under Personalise.
- **Filled in before it goes in the cart,** not at the checkout, so nobody has to remember what each
  thing was. The cart says which is which ("Navy · XL", or a name), with Change beside each.
- **A picture they send:** a new kind of question. JPEG, PNG or WebP up to 20 MB, kept just as it was
  sent, locked like every other answer, and deleted with them.
- Choices are buttons rather than a list, with ten or fewer. Things you post have a How many box.
- What's typed is kept for a week if it isn't paid for (it was a day). After that the checkout asks
  again.
- From a Pages website (0.48), the page to fill in wears the site's design and light or dark, then goes
  back to where they were with the cart open.

## 0.1.0 — 25 December 2026

The first version: a shop that works on its own, behind StudioHub, or as part of a Pages website.

- **Products** with up to 12 pictures (light and dark versions, always shown whole), a long description
  with headings, lists, tables and pictures, and headed information sections: writing, tables such as
  nutrition, files such as a sample, and terms buyers must agree to. Sections can be shared between
  products, and there are starting sets for food, reports and goods.
- **Questions** asked at the checkout, once for each one bought: words, choices, dates, times that can
  be unknown, and towns with their position and time zone. Birth details are a ready-made set. Answers
  are kept locked, each look at them is noted, and they're deleted a while after delivery.
- **A cart and checkout** with Stripe and PayPal, discount codes, and gifts with a card to print. A
  payment counts only when Stripe or PayPal says so.
- **Orders**: what's waiting, oldest first. Drop a finished file on an order and the buyer is emailed a
  private link. Refund items or the whole order.
- **Other apps**: signed webhooks for Ledger, a report maker, Inbox and Members, with each message
  tried again for three days. Shop does the step itself when one isn't connected.
- **Websites**: a connected website shows the products and a cart, and the checkout wears its design.
- **StudioHub**: sign-in, business settings, email, what needs attention, search, figures, events and
  actions for automations, and a name of the shop's own.
