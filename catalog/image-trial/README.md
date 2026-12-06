# Image API trial, 2026-12-06

The owner asked what 4,000 product photos would cost through the OpenAI image API at high quality, at the lowest
price, with no time pressure. This trial measures it on 30 winter products before any larger run.

## Input

`trial-30.json`: 30 DRAFT winter products (tag `import:winter-2026-12-05`) that have only supplier photos. Each row:
`product_id`, `handle`, `title` (Hebrew), `product_type`, `audience` (adult / kids), `supplier_photos` (public Shopify
CDN URLs of the supplier's photos of the real garment).

## What to make, per product (3 photos)

The store's photo set and fidelity rules (from the owner's GPT brief):

1. `<handle>__model-studio.jpg`: the model (a man for `adult`, a child of about 10 to 12 for `kids`), full length,
   front, standing relaxed, arms down, wearing the garment. Seamless light blue-grey studio (about #A9B4CA at the
   edges, lighter towards the floor), soft even light. Plain dark trousers and white sneakers, unless the product is a
   Tracksuit or a set: then it is worn as the full set.
2. `<handle>__model-front.jpg`: the same model, mid-thigh to just above the head, garment filling most of the frame,
   front view, dark slate-grey studio (#5A6577).
3. `<handle>__flat-front.jpg`: the garment alone, flat, front-on, no model, hanger, shadow or props, on #F4F4F4,
   centered, about 95% of the height. A set shows the top with its pants.

Fidelity: exactly the supplier's garment. Same colours and their placement, the same club crest, brand logo, sponsor
text and positions, stripes, piping, panels, zip type, hood, collar, cuffs, pockets. Copy text and logos; never invent
or improve them. No player name, number or patch the supplier photo does not show. Models are AI people who do not
resemble any real person. If a supplier photo shows several colourways, use the one matching the title.

## How

- Model `gpt-image-2.5-sunburst`, quality `high`, size `1024x1024`, `output_format` `jpeg`.
- Through the **Batch API** (`/v1/batches` with endpoint `/v1/images/edits`), half price. Read the current docs for
  how image inputs go into a batch request (file ids or URLs) before building the JSONL.
- References: up to 4 supplier photos per request, the ones that show the garment best (front first). Download them
  from the CDN if the API needs uploads.
- 30 products × 3 photos = 90 requests. Do NOT retry failed renders in this trial: the point is the cost and the pass
  rate.
- The key: the owner pastes an OpenAI API key into this session. Keep it in an environment variable or a `chmod 600`
  file outside the repo. Never print it, never commit it.

## Output

- Push the images to the branch `image-trial-2026-12-06` under `catalog/image-trial/out/` (JPEG, about 1024 px), and
  `catalog/image-trial/usage.json`: per request the custom id, status, and the `usage` the API returned (input text
  tokens, input image tokens, output tokens), plus the totals and the dollar cost at the Batch rates
  (image input $4, image output $15, text input $2.50 per 1M tokens), and the cost per image.
- Do not write anything to Shopify. The main session checks every image against the supplier photos and uploads only
  what passes.
- Report to the owner in Hebrew: images made, total cost, cost per image, the estimate for 4,000 images.
