"""Google Shopping data for the ACTIVE products: audit, plan, apply, check.

Usage: python3 scripts/catalog/google-shopping.py <command> <work_dir>

  fetch  Saves every ACTIVE product (category, options, tags, sportwear metafields, the English title, the Google
         & YouTube app's mm-google-shopping metafields on the product and its variants, whether it is on the
         Google & YouTube channel) to <work>/products.json.
  audit  Counts what Google receives today from <work>/products.json and prints the gaps.
  plan   Writes <work>/plan.json: per product the category and the metafields to set, from data the store already
         has (product type, sportwear.audience, tags, league_handle, current price, source tag, colour words in
         the English title). It never writes to Shopify and never sets a value it can't derive.
  apply  Sends <work>/plan.json: productUpdate (category only) and metafieldsSet in batches of 25 owners.
         Writes <work>/applied.json. Touches nothing else: no title, price, stock, status or publication.
  catmeta  Sets the category metafields Google & YouTube maps from (product level, list.metaobject_reference to
         the standard metaobjects): shopify.age-group (Adults/Kids), shopify.target-gender (Unisex) and
         shopify.color-pattern (only with a certain colour). Reads <work>/products.json, skips values already set,
         writes <work>/catmeta.json. The metaobject entries (handles adults, kids, unisex, and the colour handles
         from COLOUR_BASE) must exist; see catalog/published/google-shopping-2026-11-28.json.
  check  Fetches again into <work>/after.json and compares it with the plan.

The Admin API goes through a helper that holds the token outside the repo: set SW_GQL to its path
(gql.py <file.graphql> [vars.json], prints the JSON). No secret is read or written here.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

GQL = os.environ.get('SW_GQL')
GOOGLE_PUB = 'gid://shopify/Publication/309904376112'  # Google & YouTube
NS = 'mm-google-shopping'

# Shopify standard taxonomy, per product type (looked up with taxonomy.categories on 2026-11-28)
CATEGORY = {
    'Football Jersey': 'aa-1-24-7',    # Apparel & Accessories > Clothing > Uniforms & Workwear > Sports Uniforms
    'Football Kit': 'aa-1-24-7',       # kids sets, shirt + shorts: same
    'Basketball Jersey': 'aa-1-24-7',
    'NFL Jersey': 'aa-1-24-7',
    'Basketball Shorts': 'aa-1-1-1-3',  # ... > Activewear > Activewear Pants > Shorts
    'Hoodie': 'aa-1-1-7-2',            # ... > Activewear > Activewear Sweatshirts & Hoodies > Hoodies
    # winter (2026-12-05): the categories scripts/catalog/winter-drafts.py gives them at creation
    'Jacket': 'aa-1-1-8',              # ... > Activewear > Activewear Vests & Jackets
    'Tracksuit': 'aa-1-1',             # ... > Clothing > Activewear (the taxonomy has no tracksuit category)
    'Training Top': 'aa-1-1-2',        # ... > Activewear > Activewear Tops
    'Winter Coat': 'aa-1-10-2',        # ... > Clothing > Outerwear > Coats & Jackets
    'Hockey Jersey': 'aa-1-24-7',
    'Long Sleeve Jersey': 'aa-1-24-7',
}

# Colour: only from the English title's colour clause ("Team #N Basketball Jersey – Dark Blue, Retro | detail"), and
# only when that clause is one or two plain colours ("Black and Gold"), optionally followed by "with ..." or
# "Throwback". Prints, gradients, multicolour and kits without a colour clause get none. Each colour maps to its
# Shopify taxonomy base colour (attribute Color) for the category metafield shopify.color-pattern.
COLOUR_BASE = {
    'White': 'White', 'Black': 'Black', 'Blue': 'Blue', 'Dark Blue': 'Blue', 'Light Blue': 'Blue',
    'Powder Blue': 'Blue', 'Royal Blue': 'Blue', 'Aqua': 'Blue', 'Turquoise': 'Blue', 'Navy': 'Navy',
    'Purple': 'Purple', 'Red': 'Red', 'Burgundy': 'Red', 'Green': 'Green', 'Light Green': 'Green',
    'Midnight Green': 'Green', 'Neon Green': 'Green', 'Dark Teal Green': 'Green', 'Yellow': 'Yellow',
    'Gold': 'Gold', 'Beige': 'Beige', 'Cream': 'Beige', 'Orange': 'Orange', 'Grey': 'Gray', 'Dark Grey': 'Gray',
    'Pink': 'Pink', 'Dark Pink': 'Pink', 'Brown': 'Brown',
}
_C = '|'.join(sorted((re.escape(c) for c in COLOUR_BASE), key=len, reverse=True))
COLOUR_RE = re.compile(rf'^({_C})(?: and ({_C}))?(?: with .*| Throwback)?$', re.I)


def gql(query, variables=None):
    if not GQL:
        sys.exit('set SW_GQL to the Admin API helper (gql.py)')
    with tempfile.NamedTemporaryFile('w', suffix='.graphql', delete=False) as q:
        q.write(query)
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as v:
        json.dump(variables or {}, v)
    try:
        for attempt in range(20):
            out = subprocess.run([sys.executable, GQL, q.name, v.name], capture_output=True, text=True)
            if out.returncode == 0:
                data = json.loads(out.stdout)
                errs = data.get('errors')
                if errs and any((e.get('extensions') or {}).get('code') == 'THROTTLED' for e in errs):
                    time.sleep(min(30, 4 * (attempt + 1)))
                    continue
                if errs:
                    raise RuntimeError(json.dumps(errs)[:800])
                avail = (data.get('extensions') or {}).get('cost', {}).get('throttleStatus', {}).get('currentlyAvailable')
                if avail is not None and avail < 400:
                    time.sleep(4)
                return data['data']
            if '401' in out.stderr:
                sys.exit('the Admin API token was refused (expired?): stop and renew it outside this script')
            time.sleep(3 * (attempt + 1))
        raise RuntimeError(out.stderr[-500:] or 'still throttled after 20 tries')
    finally:
        os.unlink(q.name)
        os.unlink(v.name)


FETCH = '''query($after: String) {
  products(first: 40, after: $after, query: "status:active") {
    pageInfo { hasNextPage endCursor }
    nodes {
      id handle title productType vendor tags
      category { id fullName }
      options { name values linkedMetafield { namespace key } }
      audience: metafield(namespace: "sportwear", key: "audience") { value }
      league: metafield(namespace: "sportwear", key: "league_handle") { value }
      team: metafield(namespace: "sportwear", key: "team_handle") { value }
      kit: metafield(namespace: "sportwear", key: "kit") { value }
      custom: metafield(namespace: "mm-google-shopping", key: "custom_product") { value }
      shopify: metafields(first: 20, namespace: "shopify") { nodes { key value } }
      google: publishedOnPublication(publicationId: "%s")
      en: translations(locale: "en") { key value }
      variants(first: 12) { nodes {
        id title price barcode sku
        selectedOptions { name value }
        mm: metafields(first: 20, namespace: "mm-google-shopping") { nodes { key value } }
      } }
    }
  }
}''' % GOOGLE_PUB


def fetch(path):
    out, after = [], None
    while True:
        d = gql(FETCH, {'after': after})['products']
        for n in d['nodes']:
            n['en_title'] = next((t['value'] for t in n.pop('en') if t['key'] == 'title'), None)
            n['shopify'] = {m['key']: m['value'] for m in n['shopify']['nodes']}
            for k in ('audience', 'league', 'team', 'kit', 'custom'):
                n[k] = (n[k] or {}).get('value')
            vs = []
            for v in n.pop('variants')['nodes']:
                v['mm'] = {m['key']: m['value'] for m in v['mm']['nodes']}
                vs.append(v)
            n['variants'] = vs
            out.append(n)
        print(f'{len(out)} products', file=sys.stderr)
        if not d['pageInfo']['hasNextPage']:
            break
        after = d['pageInfo']['endCursor']
    json.dump(out, open(path, 'w'), ensure_ascii=False, indent=1)
    return out


def tag_value(tags, prefix):
    vals = [t[len(prefix):] for t in tags if t.startswith(prefix)]
    return vals[0] if len(vals) == 1 else (vals or [None])[0]


def sport(p):
    s = tag_value(p['tags'], 'sport:')
    return {'american-football': 'nfl'}.get(s, s)


def audience(p):
    a = p['audience'] or tag_value(p['tags'], 'audience:')
    return a


def age_group(p):
    a = audience(p)
    return {'kids': 'kids', 'adult': 'adult', 'women': 'adult', 'men': 'adult'}.get(a)


def gender(p):
    a = audience(p)
    if a == 'women' or 'audience:women' in p['tags']:
        return 'female'
    return 'unisex' if a else None


def price_band(price):
    p = float(price)
    if p < 100:
        return 'under-100'
    if p < 140:
        return '100-139'
    if p < 200:
        return '140-199'
    return '200-plus'


def colour(p):
    """'Dark Blue' or 'Black/Gold' from the English title's colour clause, or None when not certain."""
    t = (p.get('en_title') or '').split(' | ')[0]
    parts = t.split(' – ')
    if len(parts) < 2:
        return None
    m = COLOUR_RE.match(parts[1].split(',')[0].strip())
    if not m:
        return None
    norm = {c.lower(): c for c in COLOUR_BASE}
    return '/'.join(norm[g.lower()] for g in m.groups() if g)


def audit(products):
    n = len(products)
    c = {
        'products_active': n,
        'on_google_channel': sum(1 for p in products if p['google']),
        'no_category': sum(1 for p in products if not p['category']),
        'no_custom_product': sum(1 for p in products if p['custom'] != 'true'),
        'variants': sum(len(p['variants']) for p in products),
        'variants_with_barcode': sum(1 for p in products for v in p['variants'] if v['barcode']),
        'variants_with_mpn': sum(1 for p in products for v in p['variants'] if v['mm'].get('mpn')),
    }
    for k in ('age_group', 'gender', 'condition', 'custom_label_0', 'custom_label_1', 'custom_label_2',
              'custom_label_3', 'custom_label_4'):
        c[f'variants_without_{k}'] = sum(1 for p in products for v in p['variants'] if not v['mm'].get(k))
    c['product_types'] = {}
    for p in products:
        c['product_types'][p['productType']] = c['product_types'].get(p['productType'], 0) + 1
    c['option_names'] = {}
    for p in products:
        key = ' / '.join(o['name'] for o in p['options'])
        c['option_names'][key] = c['option_names'].get(key, 0) + 1
    c['options_linked_to_metafield'] = sum(1 for p in products for o in p['options'] if o['linkedMetafield'])
    c['category_metafields'] = sorted({k for p in products for k in p['shopify']})
    c['no_audience'] = sum(1 for p in products if not audience(p))
    c['no_league'] = sum(1 for p in products if not (p['league'] or tag_value(p['tags'], 'league:')))
    c['no_sport'] = sum(1 for p in products if not sport(p))
    c['no_en_title'] = sum(1 for p in products if not p['en_title'])
    c['colour_from_en_title'] = sum(1 for p in products if colour(p))
    return c


def plan(products):
    out, skipped = [], []
    for p in products:
        cat = CATEGORY.get(p['productType'])
        labels = {
            'custom_label_0': sport(p),
            'custom_label_1': p['league'] or tag_value(p['tags'], 'league:'),
            'custom_label_2': {'adult': 'adult', 'kids': 'kids'}.get(age_group(p)),
            'custom_label_4': tag_value(p['tags'], 'source:'),
        }
        common = {'age_group': age_group(p), 'gender': gender(p), 'condition': 'new', **labels}
        missing = [k for k, v in common.items() if not v]
        if not cat:
            missing.append('category')
        if missing:
            skipped.append({'handle': p['handle'], 'missing': missing})
        variants = []
        for v in p['variants']:
            want = {k: val for k, val in common.items() if val}
            want['custom_label_3'] = price_band(v['price'])
            change = {k: val for k, val in want.items() if v['mm'].get(k) != val}
            if change:
                variants.append({'id': v['id'], 'set': change, 'before': {k: v['mm'].get(k) for k in change}})
        entry = {'id': p['id'], 'handle': p['handle'], 'productType': p['productType']}
        if cat and (not p['category'] or p['category']['id'].split('/')[-1] != cat):
            entry['category'] = {'before': (p['category'] or {}).get('id'), 'after': f'gid://shopify/TaxonomyCategory/{cat}'}
        if p['custom'] != 'true':
            entry['custom_product'] = {'before': p['custom'], 'after': 'true'}
        if variants:
            entry['variants'] = variants
        if len(entry) > 3:  # colour goes through catmeta (shopify.color-pattern), not here
            out.append(entry)
    return out, skipped


def aliased(kind, items, per_request):
    """Sends several productUpdate or metafieldsSet calls in one request (aliases m0, m1, ...)."""
    errors, done = [], 0
    for i in range(0, len(items), per_request):
        chunk = items[i:i + per_request]
        if kind == 'category':
            head = ', '.join(f'$p{j}: ProductUpdateInput!' for j in range(len(chunk)))
            body = '\n'.join(f'm{j}: productUpdate(product: $p{j}) {{ product {{ id }} userErrors {{ field message }} }}'
                             for j in range(len(chunk)))
            variables = {f'p{j}': x for j, x in enumerate(chunk)}
        else:
            head = ', '.join(f'$m{j}: [MetafieldsSetInput!]!' for j in range(len(chunk)))
            body = '\n'.join(f'm{j}: metafieldsSet(metafields: $m{j}) {{ metafields {{ id }} userErrors {{ field message code }} }}'
                             for j in range(len(chunk)))
            variables = {f'm{j}': x for j, x in enumerate(chunk)}
        data = gql(f'mutation({head}) {{\n{body}\n}}', variables)
        for j in range(len(chunk)):
            r = data[f'm{j}']
            if r['userErrors']:
                errors.append({'input': chunk[j] if kind == 'category' else chunk[j][0]['ownerId'], 'errors': r['userErrors'][:3]})
            else:
                done += 1 if kind == 'category' else len(r['metafields'] or [])
        print(f'{kind}: {min(i + per_request, len(items))}/{len(items)}', file=sys.stderr)
    return done, errors


def apply(entries, path):
    cats = [{'id': e['id'], 'category': e['category']['after']} for e in entries if 'category' in e]
    mfs = []
    for e in entries:
        if 'custom_product' in e:
            mfs.append({'ownerId': e['id'], 'namespace': NS, 'key': 'custom_product', 'type': 'boolean', 'value': 'true'})
        for v in e.get('variants', []):
            for k, val in v['set'].items():
                mfs.append({'ownerId': v['id'], 'namespace': NS, 'key': k, 'type': 'single_line_text_field', 'value': val})
    groups = [mfs[i:i + 25] for i in range(0, len(mfs), 25)]  # metafieldsSet takes at most 25
    # Optional: ONLY=category|metafields and SHARD=i/n split the work over parallel runs (idempotent).
    only = os.environ.get('ONLY')
    i, n = map(int, os.environ.get('SHARD', '0/1').split('/'))
    cats, groups = cats[i::n], groups[i::n]
    log = {}
    if only in (None, 'category'):
        log['category_set'], log['category_errors'] = aliased('category', cats, 10)
    if only in (None, 'metafields'):
        log['metafields_set'], log['metafield_errors'] = aliased('metafields', groups, 8)
    json.dump(log, open(path, 'w'), ensure_ascii=False, indent=1)
    return log


CATMETA_TYPES = ('shopify--age-group', 'shopify--target-gender', 'shopify--color-pattern')


def catmeta(products, path):
    ids = {}
    for t in CATMETA_TYPES:
        nodes = gql('query($t: String!) { metaobjects(type: $t, first: 100) { nodes { id handle } } }', {'t': t})
        ids.update({f"{t}:{n['handle']}": n['id'] for n in nodes['metaobjects']['nodes']})
    mfs, missing = [], []
    for p in products:
        want = {}
        ag = age_group(p)
        if ag:
            want['age-group'] = [ids['shopify--age-group:' + {'adult': 'adults', 'kids': 'kids'}[ag]]]
        if gender(p) == 'unisex':
            want['target-gender'] = [ids['shopify--target-gender:unisex']]
        col = colour(p)
        if col:
            want['color-pattern'] = [ids['shopify--color-pattern:' + c.lower().replace(' ', '-')] for c in col.split('/')]
        for k, v in want.items():
            if json.loads(p['shopify'].get(k) or 'null') != v:
                mfs.append({'ownerId': p['id'], 'namespace': 'shopify', 'key': k, 'type': 'list.metaobject_reference',
                            'value': json.dumps(v)})
        if not col:
            missing.append(p['handle'])
    groups = [mfs[i:i + 25] for i in range(0, len(mfs), 25)]
    done, errors = aliased('metafields', groups, 8)
    log = {'metafields_set': done, 'errors': errors, 'no_colour': len(missing)}
    json.dump(log, open(path, 'w'), ensure_ascii=False, indent=1)
    return log


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    cmd, work = sys.argv[1], sys.argv[2]
    os.makedirs(work, exist_ok=True)
    P = lambda name: os.path.join(work, name)
    if cmd == 'fetch':
        fetch(P('products.json'))
    elif cmd == 'audit':
        print(json.dumps(audit(json.load(open(P('products.json')))), ensure_ascii=False, indent=1))
    elif cmd == 'plan':
        entries, skipped = plan(json.load(open(P('products.json'))))
        json.dump({'entries': entries, 'skipped': skipped}, open(P('plan.json'), 'w'), ensure_ascii=False, indent=1)
        print(f"{len(entries)} products to change, {sum(len(e.get('variants', [])) for e in entries)} variants, "
              f"{sum(1 for e in entries if 'category' in e)} categories, {len(skipped)} with missing data")
    elif cmd == 'apply':
        tag = (os.environ.get('ONLY') or 'all') + '-' + os.environ.get('SHARD', '0/1').replace('/', 'of')
        print(json.dumps(apply(json.load(open(P('plan.json')))['entries'], P(f'applied-{tag}.json')), indent=1))
    elif cmd == 'catmeta':
        print(json.dumps(catmeta(json.load(open(P('products.json'))), P('catmeta.json')), indent=1))
    elif cmd == 'check':
        after = fetch(P('after.json'))
        entries, skipped = plan(after)
        print(json.dumps(audit(after), ensure_ascii=False, indent=1))
        print(f'still to change: {len(entries)} products; with missing data: {len(skipped)}')
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
