# Setting up Shop

The first time you open Shop it takes you through the first steps. You can go back to them from Help.

## A product

1. **Products > Add a product.** Say what kind it is. For a **Personalised product**, tick what buyers give you: birth details, a date of birth, a colour and size, their own picture, a name and message. Tick more than one if you need to.
2. Go through its tabs from left to right:
   - **Pictures.** The first is the main one. Add a dark version if a picture looks wrong in dark mode.
   - **Description.** As long as you like.
   - **Information.** Headed sections under the description. Empty ones aren't shown.
   - **Personalise.** What buyers fill in before it goes in their cart, once for each one they buy. Change the colours and sizes to yours, or write your own questions. Leave it empty for an ordinary product.
   - **Delivery.** A download, made to order, access in Members, or arranged by you.
3. Press **Put it on sale**. Its address is at the top.

## Personalised products

| To sell | Tick | How they get it |
|---|---|---|
| An astrology report | Birth details | A file you make |
| A numerology reading | Date of birth only | A file you make |
| A T-shirt with your design | Colour and size | You post it |
| A T-shirt with their photo | Colour and size, Their own picture | You post it |
| An engraved gift | Name and message to add | You post it |

Use a set again for other products with **Save these as a set**. Every choice costs the same: for a size that costs more, make a second product.

## Payments

**Settings > Payments.** Set up either, or both.

- **Stripe** (cards): paste a secret key from Developers > API keys. Shop adds its own webhook. Start with a test key.
- **PayPal**: paste a Client ID and Secret from [developer.paypal.com](https://developer.paypal.com/dashboard/applications). Start with a sandbox one.

## Try it

- **Without paying:** **Codes > Gifts > Make codes**, and tick *They're for testing*. Use the code at the address shown. The order works like a real one and isn't counted.
- **With a payment:** connect a Stripe test key and pay with card `4242 4242 4242 4242`, any later date and any code.

## Orders

**Orders** opens on what needs doing, oldest first.

| It says | Do this |
|---|---|
| To make | Drop the finished file on it. The buyer is emailed a link |
| To do | Send it or arrange it, then press **Mark as done** |
| Waiting for Members | Members opens it by itself if it's connected. If not, open it there and press **I've given them access** |
| Place to check | The buyer's town wasn't in the list. **Answers > Put right** |

## Your website

In Pages: **Settings > Studio Apps > Shop.** Your products go on the site, with a cart, and the checkout wears the site's design. Without Pages, the shop at `/store/` works by itself.

## Buyers' details

What buyers tell you is encrypted in the database. It's deleted 90 days after delivery (**Settings > Shop > Selling** changes that). The key is a file beside the database, `shop.key`, and is in every backup: keep backups somewhere safe. **Payment > Delete the buyer's details** deletes one person's at any time and keeps the amounts for your books.
