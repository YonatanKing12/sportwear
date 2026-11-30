# Legal texts

The store's legal texts, kept exactly as they are (or will be) in Shopify. Prettier skips this folder so the files stay
byte-for-byte comparable with the store.

## What is where (2026-11-28)

| Text | Where it lives | State |
| --- | --- | --- |
| Shipping & returns page (`/pages/shipping-returns`) | `pages/shipping-returns.{he,en,ar}.html` | **Live.** Hebrew body set with `pageUpdate` (page `gid://shopify/Page/162272149808`); English and Arabic title and body registered with `translationsRegister`. Return terms updated 2026-11-28 (`catalog/published/returns-terms-2026-11-28.json`) |
| Accessibility statement (`/pages/accessibility`) | `pages/accessibility.{he,en,ar}.html` | **Live**, same way (page `gid://shopify/Page/162272182576`). Accessibility requests go through the contact page until the owner gives a contact name, phone and email |
| Refund policy, terms of service, shipping policy, contact information | the bodies in `catalog/published/policies-2026-11-28.json` (`after`) | **Live since 2026-11-28 (~07:52 UTC)**, on the owner's approval ("כן כן תדאג להדביק ולטפל בהכל"): Hebrew written with `shopPolicyUpdate` through the store's own Admin API app (the connector still lacks `write_legal_policies`), English and Arabic registered with `translationsRegister` (`outdated: false`). Shipping and contact information are new policies |
| Copyright clause for the terms, takedown notices, image monitoring plan (2026-11-30) | `drafts/terms-copyright-clause.{he,en,ar}.html`, `drafts/takedown-notices.{he,en}.md`, `drafts/image-monitoring-plan.he.md` | **Drafts, not published.** For the owner and a lawyer: the clause goes into the terms of service once approved; open questions (copyright in AI-generated images, the supplier's close-ups) are in the Hebrew clause's comment. Record: `catalog/published/image-protection-2026-11-30.json` |
| Privacy policy | live body in the store | **Not changed.** Shopify's template in Hebrew, updated in the store on 2026-11-25, with en/ar translations. `policies/privacy-policy.he.html` is our own draft, not pasted |

Until 2026-11-28 the refund policy and terms of service were the owner's own (Shopify's refund template in Hebrew with 30 days and
"[INSERT RETURN ADDRESS]"; terms starting with a pasted chat preamble), and there was no shipping or contact information policy.
Their before-values are in the same record.

**What was pasted on 2026-11-28.** The base is `scripts/legal/policies.js` (revision 2 of the return terms) run with the business
details from the theme settings, plus the owner-confirmed facts the builder lacks or gets wrong, taken from the policies deliverable:
paid personal printing (and that a printed item is not returnable unless faulty or not as ordered; the builder still says there is no
printing), shipping directly from the supplier abroad with no warehouse in Israel, import charges on us, the business details block.
Every choice is listed in the record (`sources`). So `policies/*.he.html` and the builder no longer match the store: update the builder
from the record before the next rebuild, or a rebuild will bring back "no printing".

## The paste page

The owner pastes the policies from https://claude.ai/code/artifact/9e4da37c-1a78-4630-9b76-3cb5c20d8455. The page has:

- a form for the business details (name, ID number, address, phone, WhatsApp, email, hours, VAT-exempt): every detail
  filled in goes into the texts, and an empty one is left out, so every version pastes without placeholders. The
  details stay in the owner's browser (`localStorage`);
- a copy button per policy (rich text for Shopify's editor, or the HTML code for its HTML view);
- the Shopify return rules to set (45 days, customer pays return shipping, a 5% restocking fee for the cancellation fee, since 28.11);
- what to do about each Google Merchant Center notice of 2026-09-27.

`scripts/legal/policies.js` builds the texts. The page runs it, and `scripts/legal/build-policies.mjs` runs the same
code to write `policies/*.he.html`, so the page and these files cannot drift apart:

```bash
node scripts/legal/build-policies.mjs --date 2026-09-27                   # legal/policies/*.he.html
node scripts/legal/build-policies.mjs --date 2026-09-27 --page out.html   # plus the page, to republish at the URL above
```

The page source is `paste-page.src.html`; its `/*POLICIES_JS*/` slot receives the builder.

## Decisions in the texts

Taken on the owner's behalf on 2026-09-27 ("תטפל כבר בכל המעטפת המשפטית"), all following our earlier
recommendations. The owner can change any of them.

- Returns or exchanges within 45 days of delivery. The item comes back the way it was received: not worn, not washed
  and not damaged, with its tags and in its original packaging; packaging opened to check the item is never a reason to
  refuse (owner, 28.11, second decision after reading the law: "מאשר הכל תן בראש"). The first decision that day was
  "sealed in its original packaging", and before that "unworn (trying it on is fine), unwashed, tags on".
- A cancellation fee of 5% of the transaction price or ₪100, whichever is lower (owner, 28.11). It includes shipping
  and packaging costs: nothing is charged beyond it. In an ordinary cancellation the customer sends the item back at
  their own cost; a faulty item is collected by us. No fee for a faulty, wrong or not-as-described item, an order not
  delivered or delivered late, or any other breach on our side. Until 28.11 the texts said there is no cancellation fee.
- Refund to the original payment method within 7 business days of receiving the cancellation notice (was 14 days).
- An exchange for a size that turns out to be out of stock becomes a full refund with no cancellation fee.
- The return address is not published: it goes to the customer by email once the return request is approved. Cancelling
  is explained on `/pages/cancel` ("ביטול עסקה", made by another agent), linked from the texts.
- **For the lawyer (28.11):**
  1. *Decided per the law:* packaging. Consumer Protection Law s. 4ג(ב): "פתיחת האריזה כשלעצמה לא תיחשב כהרעה במצב
     הטובין"; the cancellation regulations, reg. 2, treat the original packaging as evidence that the item wasn't used,
     not as a condition. The texts no longer require sealed packaging, in the 45-day window or the statutory period.
  2. Check that the fee wording matches the regulations (5% or ₪100, the lower, shipping and packaging included).
  3. Check that the texts keep the store's 45-day window and the statutory 14-day (and 4-month) right clear enough
     apart.
  4. *Decided per the law:* refund timing. Cancellation regulations, reg. 4(א): the refund is made "לא מאוחר משבעה ימי
     עסקים"; the texts now say 7 business days from the cancellation notice. The out-of-stock exchange is decided too:
     full refund, no fee.
- The customer pays return shipping, except for a faulty item or the wrong item, which the store collects.
- Refund to the original payment method within 14 days of the return or cancellation notice.
- A damaged or incomplete package is reported with a photo within 7 days of delivery.
- Business days for the 10-day delivery promise: Sunday to Thursday, without Saturdays and holidays.
- Prices include VAT, as the site already says. A checkbox on the page switches the terms to a VAT-exempt business.
- The legal cancellation rights are stated as the law gives them: 14 days, and 4 months for senior citizens, people with
  disabilities and new immigrants when the order involved a conversation.

None of it has been reviewed by a lawyer yet. The points for the lawyer are on the legal drafts page:
https://claude.ai/code/artifact/81442e94-2e3a-49a1-accb-4e113a95fd39 (and the full terms draft with its notes:
https://claude.ai/code/artifact/dce0b2bd-e3ab-491d-881e-74eebf55ea14).

## After a paste

Done on 2026-11-28 for the refund, terms, shipping and contact information policies (see the record). For the next change:

1. Read the pasted bodies back (`shop { shopPolicies { type body } }`) and update `policies/*.he.html` if the owner
   filled in details.
2. Write English and Arabic versions and register them on each `ShopPolicy` with `translationsRegister` (the digests
   come from `translatableResourcesByIds`).
3. Check `/policies/*` in he/en/ar, the product page's shipping and returns accordion and the checkout footer links.

## Updating a page

Edit `pages/<page>.he.html`, push it with `pageUpdate` (body), then fetch the new digest with
`translatableResourcesByIds` and register the English and Arabic bodies again: a changed Hebrew body marks the old
translations outdated.
