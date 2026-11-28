"""Every size the supplier offers for a product is sold on the site at the same price (owner, 28.11: "מה שיש לספק יש גם
לנו"; for the NFL hoodies: "כן תוסיף באותו מחיר"). Adds the missing bigger sizes to ACTIVE products, only where the
supplier's own data says so for that product or its album.

Usage: python3 scripts/catalog/sizes-supplier.py <command> <work_dir>

  fetch     Saves every ACTIVE product (options, variants with SKU, price, stock, Google variant metafields, inventory
            settings; texts and their en/ar translations) to <work>/before.json.
  plan      Writes <work>/plan.json from before.json and <work>/album-titles.json (the supplier album titles, fetched
            with a browser user agent, one request per host at a time: {album: {title, host, status}}). Never writes.
            The supplier's top size per product (EVIDENCE below); sizes after the product's current top size up to it
            are added, in the store's order S, M, L, XL, XXL, 3XL, 4XL, at the price of the product's other sizes,
            SKU = the product's pattern with the new size, 5 available at Tlalim, the same inventory settings and Google
            variant metafields as its XL.
  apply     Sends plan.json (productVariantsBulkCreate, aliased, a few products per request). Idempotent: a size that
            exists is skipped. Writes <work>/applied.json.
  check     Fetches again into <work>/after.json and compares every planned product with the plan and with before.json
            (older variants unchanged). Writes <work>/check.json.
  texts-plan / texts-apply / texts-check
            The size phrase of the planned products' texts ('S עד XL' / 'S to XL' / 'S إلى XL', with the old top size)
            follows the new top size: he description and SEO description (productUpdate), then en/ar body_html and
            meta_description re-registered against the new digests. Nothing else in the texts changes.
  reindex   Adds, then removes the temporary tag sw-reindex on the planned products (the storefront filters re-read
            the product).

The Admin API goes through a helper that holds the token outside the repo: set SW_GQL to its path
(gql.py <file.graphql> [vars.json], prints the JSON). No secret is read or written here.
"""
import importlib.util
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOCATION = 'gid://shopify/Location/114120163632'  # Tlalim
QTY = 5
LADDER = ['S', 'M', 'L', 'XL', 'XXL', '3XL', '4XL']  # the store's spelling and order
OPTION = 'מידה'

# The supplier's sizes, by what is certain (checked 2026-11-28):
# - 968-NBA (Yupoo 1464316803), NFL hoodies: album titles 2025款致敬卫衣齐全大装（S-4XL） (men), …女装齐全（S-2XL） (women),
#   …童装齐全（S-XL） (kids). Its basketball jersey albums name no sizes and the store has no size chart: nothing to add.
# - jerseyxie: its "Sizes Chart" album, football-adult-fan S to 4XL (catalog/size-charts/jerseyxie.json); an album title
#   that names a range wins (none of ours does).
# - xingkong-sports: its 尺码表 album (129382535): every chart (NBA jerseys, fan shorts, shorts, tees) stops at XXL.
# - jerseyfactory37-don: the range in each album title ("… S-2XL").
# - nfl-cyq888, lingshang88: no size in album titles, categories or a size-chart album: nothing to add.
JERSEYXIE_ADULT_FAN_TOP = '4XL'
HOODIE_TOP = {'adult': '4XL', 'women': 'XXL', 'kids': 'XL'}
HOODIE_ALBUMS = {'213101663': 'adult', '213102577': 'women', '213102778': 'kids'}
XINGKONG_TOP = 'XXL'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GS = load('google_shopping', os.path.join(ROOT, 'scripts', 'catalog', 'google-shopping.py'))
gql = GS.gql

NODE = '''id handle title status productType vendor tags descriptionHtml seo { title description }
 options { id name position optionValues { id name } }
 metafields(first: 40) { nodes { namespace key value } }
 variants(first: 12) { nodes { id title sku price compareAtPrice inventoryPolicy taxable position barcode
   selectedOptions { name value }
   metafields(first: 15, namespace: "mm-google-shopping") { nodes { namespace key type value } }
   inventoryItem { id tracked requiresShipping measurement { weight { unit value } }
     inventoryLevels(first: 3) { nodes { location { id } quantities(names: ["available","on_hand"]) { name quantity } } } } } }
 en: translations(locale: "en") { key value outdated }
 ar: translations(locale: "ar") { key value outdated }'''
ALL = ('query($after: String, $q: String) { products(first: 20, after: $after, query: $q) {'
       ' pageInfo { hasNextPage endCursor } nodes { ' + NODE + ' } } }')


def P(work, *a):
    return os.path.join(work, *a)


def fetch(query='status:active'):
    out, after = [], None
    while True:
        d = gql(ALL, {'after': after, 'q': query})['products']
        out += d['nodes']
        if not d['pageInfo']['hasNextPage']:
            return out
        after = d['pageInfo']['endCursor']


def tag(p, prefix):
    vals = [t[len(prefix):] for t in p['tags'] if t.startswith(prefix)]
    return vals[0] if vals else None


def qty(v):
    return {q['name']: q['quantity'] for l in v['inventoryItem']['inventoryLevels']['nodes'] if l['location']['id'] == LOCATION
            for q in l['quantities']}


def title_range(title):
    """The size range an album title names: 'S-4XL', 'S-2XL', 'XS-XXL', '（S-XL）'. Returns (low, top) in the store's spelling."""
    if not title:
        return None
    m = re.search(r'(?<![A-Z0-9])(XS|S|M)\s*[-~–]\s*(\d?X{1,4}L|XL|L)(?![A-Z0-9])', title.upper())
    if not m:
        return None
    top = m.group(2)
    top = {'2XL': 'XXL', 'XXXL': '3XL', 'XXXXL': '4XL'}.get(top, top)
    return m.group(1), top


def evidence(p, titles):
    """(top size the supplier offers, why) or (None, why not)."""
    src, aud, album = tag(p, 'source:'), tag(p, 'audience:'), (tag(p, 'album:') or '').split('-')[0]
    t = titles.get(album) or {}
    rng = title_range(t.get('title'))
    if p['productType'] == 'Hoodie':
        a = HOODIE_ALBUMS.get(album)
        assert a == aud and rng and rng[1] == HOODIE_TOP[aud], (p['handle'], t)
        return rng[1], f"968-NBA album {album} '{t['title']}'"
    if rng:
        if aud == 'kids':
            return None, f"kids: album {album} '{t['title']}' (kids sizes are not extended)"
        return rng[1], f"{t.get('host')} album {album} '{t['title']}'"
    if src == 'jerseyxie' and p['productType'] == 'Football Jersey' and aud == 'adult':
        if t and t.get('title') is None:
            return None, f'jerseyxie album {album} not readable'
        return JERSEYXIE_ADULT_FAN_TOP, "jerseyxie 'Sizes Chart' album, football-adult-fan S-4XL (catalog/size-charts/jerseyxie.json); album title names no range" + (
            f" ('{t['title']}')" if t.get('title') else ' (title not fetched)')
    host = t.get('host')
    if src == 'xingkong-sports' or host == 'xingkong-sports' or tag(p, 'supplier:') == 'xingkong':
        return XINGKONG_TOP, 'xingkong-sports 尺码表 album 129382535: every chart stops at XXL'
    return None, f"no size range from the supplier ({host or src}; album title {t.get('title')!r})"


def cmd_plan(work):
    products = json.load(open(P(work, 'before.json')))
    titles = json.load(open(P(work, 'album-titles.json')))
    plan, skipped = [], []
    for p in sorted(products, key=lambda x: x['handle']):
        vs = p['variants']['nodes']
        sizes = [v['selectedOptions'][0]['value'] for v in vs]
        aud = tag(p, 'audience:')
        top, why = evidence(p, titles)
        base = {'id': p['id'], 'handle': p['handle'], 'type': p['productType'], 'audience': aud, 'source': tag(p, 'source:'),
                'supplier': tag(p, 'supplier:'), 'album': tag(p, 'album:'), 'sizes': sizes}
        if not top:
            skipped.append(dict(base, reason=why))
            continue
        if len(p['options']) != 1 or p['options'][0]['name'] != OPTION or sizes != LADDER[:len(sizes)]:
            skipped.append(dict(base, reason=f'sizes not on the ladder S..: {sizes}', supplier_top=top))
            continue
        if aud == 'kids' and LADDER.index(top) > LADDER.index('XL'):
            skipped.append(dict(base, reason='kids: never past the kids range', supplier_top=top))
            continue
        add = LADDER[len(sizes):LADDER.index(top) + 1]
        if not add:
            continue
        prices = {v['price'] for v in vs}
        caps = {v['compareAtPrice'] for v in vs}
        ref = next(v for v in vs if v['selectedOptions'][0]['value'] == 'XL')
        if len(prices) != 1 or len(caps) != 1:
            skipped.append(dict(base, reason=f'prices differ between sizes: {sorted(prices)} / {sorted(map(str, caps))}'))
            continue
        assert ref['sku'] and ref['sku'].endswith('-XL'), (p['handle'], ref['sku'])
        stem = ref['sku'][:-len('XL')]
        q = qty(ref)
        plan.append(dict(base, evidence=why, supplier_top=top, add=add, price=ref['price'], compareAtPrice=ref['compareAtPrice'],
                         sku_pattern=stem + '{SIZE}', skus=[stem + s for s in add], ref_variant=ref['id'],
                         ref={'inventoryPolicy': ref['inventoryPolicy'], 'taxable': ref['taxable'], 'tracked': ref['inventoryItem']['tracked'],
                              'requiresShipping': ref['inventoryItem']['requiresShipping'], 'weight': ref['inventoryItem']['measurement']['weight'],
                              'available': q.get('available'), 'on_hand': q.get('on_hand'),
                              'google': [{'namespace': m['namespace'], 'key': m['key'], 'type': m['type'], 'value': m['value']}
                                         for m in ref['metafields']['nodes']]}))
    counts, sk = {}, {}
    for x in plan:
        k = f"{x['source']}{'/' + x['supplier'] if x['supplier'] else ''} | {x['type']} | {x['audience']} | +{','.join(x['add'])}"
        counts[k] = counts.get(k, 0) + 1
    for x in skipped:
        k = f"{x['source']}{'/' + x['supplier'] if x['supplier'] else ''} | {x['type']} | {x['audience']} | {re.sub(r';? ?(album|\().*', '', x['reason'])[:90]}"
        sk[k] = sk.get(k, 0) + 1
    out = {'products': plan, 'skipped': skipped,
           'counts': {'products': len(plan), 'variants': sum(len(x['add']) for x in plan), 'by_group': counts},
           'skipped_by_group': sk}
    json.dump(out, open(P(work, 'plan.json'), 'w'), ensure_ascii=False, indent=1)
    print(json.dumps(out['counts'], ensure_ascii=False, indent=1))
    print(json.dumps(sk, ensure_ascii=False, indent=1))


def variant_input(x, size):
    r = x['ref']
    w = r['weight'] or {'unit': 'KILOGRAMS', 'value': 0}
    return {'optionValues': [{'optionName': OPTION, 'name': size}], 'price': x['price'], 'compareAtPrice': x['compareAtPrice'],
            'taxable': r['taxable'], 'inventoryPolicy': r['inventoryPolicy'],
            'inventoryItem': {'sku': x['sku_pattern'].replace('{SIZE}', size), 'tracked': r['tracked'], 'requiresShipping': r['requiresShipping'],
                              'measurement': {'weight': {'unit': w['unit'], 'value': w['value']}}},
            'inventoryQuantities': [{'locationId': LOCATION, 'availableQuantity': QTY}],
            'metafields': r['google']}


CUR = 'query($ids: [ID!]!) { nodes(ids: $ids) { ... on Product { id handle variants(first: 12) { nodes { title sku } } } } }'


def cmd_apply(work, per_request=10):
    plan = json.load(open(P(work, 'plan.json')))['products']
    path = P(work, 'applied.json')
    log = json.load(open(path)) if os.path.exists(path) else {}
    todo = [x for x in plan if x['handle'] not in log]
    for i in range(0, len(todo), per_request):
        chunk = todo[i:i + per_request]
        cur = {n['id']: n for n in gql(CUR, {'ids': [x['id'] for x in chunk]})['nodes']}
        calls = []
        for x in chunk:
            have = {v['title'] for v in cur[x['id']]['variants']['nodes']}
            sizes = [s for s in x['add'] if s not in have]
            if sizes:
                calls.append((x, sizes))
            else:
                log[x['handle']] = {'id': x['id'], 'created': [], 'note': 'already there'}
        if calls:
            head = ', '.join(f'$p{j}: ID!, $v{j}: [ProductVariantsBulkInput!]!' for j in range(len(calls)))
            body = '\n'.join(f'm{j}: productVariantsBulkCreate(productId: $p{j}, variants: $v{j}) {{ productVariants {{ id title sku price }}'
                             f' userErrors {{ field message code }} }}' for j in range(len(calls)))
            var = {}
            for j, (x, sizes) in enumerate(calls):
                var[f'p{j}'] = x['id']
                var[f'v{j}'] = [variant_input(x, s) for s in sizes]
            try:
                d = gql(f'mutation({head}) {{\n{body}\n}}', var)
            except RuntimeError as e:
                print('request failed, re-reading:', str(e)[:300], file=sys.stderr)
                time.sleep(10)
                d = None
            for j, (x, sizes) in enumerate(calls):
                r = d and d.get(f'm{j}')
                if r and r['userErrors']:
                    raise RuntimeError(f"{x['handle']}: {r['userErrors']}")
                if r:
                    log[x['handle']] = {'id': x['id'], 'created': r['productVariants']}
        json.dump(log, open(path, 'w'), ensure_ascii=False, indent=1)
        print(f'{len(log)} / {len(plan)}', file=sys.stderr, flush=True)
    print(len(log), 'applied')


def cmd_check(work):
    plan = json.load(open(P(work, 'plan.json')))['products']
    before = {p['id']: p for p in json.load(open(P(work, 'before.json')))}
    ids = {x['id'] for x in plan}
    after = {}
    for i in range(0, len(plan), 50):
        q = ' OR '.join('id:' + x['id'].rsplit('/', 1)[1] for x in plan[i:i + 50])
        for p in fetch(q):
            after[p['id']] = p
    json.dump(list(after.values()), open(P(work, 'after.json'), 'w'), ensure_ascii=False)
    problems = {}
    for x in plan:
        a, b, bad = after.get(x['id']), before[x['id']], []
        if not a:
            problems[x['handle']] = ['not found']
            continue
        sizes = [v['selectedOptions'][0]['value'] for v in a['variants']['nodes']]
        if sizes != x['sizes'] + x['add']:
            bad.append(f'sizes {sizes}')
        old = {v['id']: v for v in b['variants']['nodes']}
        for v in a['variants']['nodes']:
            s = v['selectedOptions'][0]['value']
            if v['id'] in old:
                o = old[v['id']]
                if (v['price'], v['compareAtPrice'], v['sku'], qty(v)) != (o['price'], o['compareAtPrice'], o['sku'], qty(o)):
                    bad.append(f'old {s} changed')
                continue
            r = x['ref']
            gm = sorted((m['key'], m['value']) for m in v['metafields']['nodes'])
            if (v['price'] != x['price'] or v['compareAtPrice'] != x['compareAtPrice'] or v['sku'] != x['sku_pattern'].replace('{SIZE}', s)
                    or v['inventoryPolicy'] != r['inventoryPolicy'] or v['taxable'] != r['taxable']
                    or v['inventoryItem']['tracked'] != r['tracked'] or v['inventoryItem']['requiresShipping'] != r['requiresShipping']
                    or qty(v) != {'available': QTY, 'on_hand': QTY} or gm != sorted((m['key'], m['value']) for m in r['google'])):
                bad.append(f'new {s}')
        for k in ('title', 'handle', 'status', 'descriptionHtml', 'productType'):
            if a[k] != b[k] and k != 'descriptionHtml':
                bad.append(k)
        if bad:
            problems[x['handle']] = bad
    json.dump(problems, open(P(work, 'check.json'), 'w'), ensure_ascii=False, indent=1)
    print(len(plan) - len(problems), 'of', len(plan), 'match the plan')
    for h, b in list(problems.items())[:30]:
        print(h, b)


# ---------------------------------------------------------------------------------------------------- texts

PHRASE = {'he': 'S עד {}', 'en': 'S to {}', 'ar': 'S إلى {}'}
FIELDS = {'he': ('descriptionHtml', 'seo'), 'en': ('body_html', 'meta_description'), 'ar': ('body_html', 'meta_description')}


def swap(text, loc, old, new):
    """Replace the size phrase 'S to <old>' by 'S to <new>' (the old top size as a whole word). Returns (text, count)."""
    if not text:
        return text, 0
    pat = re.compile(re.escape(PHRASE[loc].format(old)) + r'(?![0-9A-Za-z])')
    return pat.subn(PHRASE[loc].format(new), text)


def cmd_texts_plan(work):
    """Product texts: the size phrase follows the product's new top size, in he (description, SEO description) and en/ar
    (body_html, meta_description). Only that phrase changes."""
    plan = json.load(open(P(work, 'plan.json')))['products']
    before = {p['id']: p for p in json.load(open(P(work, 'before.json')))}
    out, untouched = [], []
    for x in plan:
        p = before[x['id']]
        old, new = x['sizes'][-1], x['add'][-1]
        he_body, n1 = swap(p['descriptionHtml'], 'he', old, new)
        he_seo, n2 = swap((p['seo'] or {}).get('description'), 'he', old, new)
        tr = {}
        for loc in ('en', 'ar'):
            cur = {t['key']: t for t in p[loc]}
            for k in FIELDS[loc]:
                if k in cur:
                    v, n = swap(cur[k]['value'], loc, old, new)
                    if n:
                        assert n == 1 and not cur[k]['outdated'], (x['handle'], loc, k, n)
                        tr.setdefault(loc, {})[k] = {'before': cur[k]['value'], 'after': v}
        assert n1 <= 1 and n2 <= 1, (x['handle'], n1, n2)
        if not (n1 or n2 or tr):
            untouched.append(x['handle'])
            continue
        if n2:
            assert len(he_seo) <= 160, (x['handle'], len(he_seo))
        out.append({'id': x['id'], 'handle': x['handle'], 'old': old, 'new': new,
                    'he': {'descriptionHtml': {'before': p['descriptionHtml'], 'after': he_body} if n1 else None,
                           'seo_description': {'before': p['seo']['description'], 'after': he_seo} if n2 else None},
                    'translations': tr})
    json.dump({'products': out, 'no_size_phrase': untouched}, open(P(work, 'texts-plan.json'), 'w'), ensure_ascii=False, indent=1)
    print(len(out), 'products with a size phrase,', len(untouched), 'without')


TDIG = 'query($id: ID!) { translatableResource(resourceId: $id) { translatableContent { key digest } } }'


def cmd_texts_apply(work):
    plan = json.load(open(P(work, 'texts-plan.json')))['products']
    path = P(work, 'texts-applied.json')
    log = json.load(open(path)) if os.path.exists(path) else {}
    for x in plan:
        if x['handle'] in log:
            continue
        inp = {'id': x['id']}
        if x['he']['descriptionHtml']:
            inp['descriptionHtml'] = x['he']['descriptionHtml']['after']
        if x['he']['seo_description']:
            inp['seo'] = {'description': x['he']['seo_description']['after']}
        if len(inp) > 1:
            r = gql('mutation($p: ProductUpdateInput!) { productUpdate(product: $p) { product { id } userErrors { field message } } }', {'p': inp})
            assert not r['productUpdate']['userErrors'], r
        d = {c['key']: c['digest'] for c in gql(TDIG, {'id': x['id']})['translatableResource']['translatableContent']}
        for loc, vals in x['translations'].items():
            t = [{'locale': loc, 'key': k, 'value': v['after'], 'translatableContentDigest': d[k]} for k, v in vals.items()]
            r = gql('mutation($id: ID!, $t: [TranslationInput!]!) { translationsRegister(resourceId: $id, translations: $t) { userErrors { field message } } }',
                    {'id': x['id'], 't': t})
            assert not r['translationsRegister']['userErrors'], r
        log[x['handle']] = {'id': x['id'], 'digests': {k: d[k] for k in ('body_html', 'meta_description') if k in d}}
        json.dump(log, open(path, 'w'), ensure_ascii=False, indent=1)
    print(len(log), 'texts applied')


TCHECK = '''query($id: ID!) { product(id: $id) { descriptionHtml seo { description }
  en: translations(locale: "en") { key value outdated } ar: translations(locale: "ar") { key value outdated } } }'''


def cmd_texts_check(work):
    plan = json.load(open(P(work, 'texts-plan.json')))['products']
    bad = {}
    for x in plan:
        p = gql(TCHECK, {'id': x['id']})['product']
        b = []
        if x['he']['descriptionHtml'] and p['descriptionHtml'].replace('\n', '') != x['he']['descriptionHtml']['after'].replace('\n', ''):
            b.append('he body')
        if x['he']['seo_description'] and p['seo']['description'] != x['he']['seo_description']['after']:
            b.append('he seo')
        for loc in ('en', 'ar'):
            t = {tt['key']: tt for tt in p[loc]}
            for k in ('body_html', 'meta_description'):
                if k in t and t[k]['outdated']:
                    b.append(f'{loc} {k} outdated')
            for k, v in x['translations'].get(loc, {}).items():
                if t.get(k, {}).get('value') != v['after']:
                    b.append(f'{loc} {k}')
        if b:
            bad[x['handle']] = b
    json.dump(bad, open(P(work, 'texts-check.json'), 'w'), ensure_ascii=False, indent=1)
    print(len(plan) - len(bad), 'of', len(plan), 'texts match;', bad if bad else '')


def cmd_reindex(work):
    ids = [x['id'] for x in json.load(open(P(work, 'plan.json')))['products']]
    for kind in ('tagsAdd', 'tagsRemove'):
        for i in range(0, len(ids), 25):
            chunk = ids[i:i + 25]
            head = ', '.join(f'$id{j}: ID!' for j in range(len(chunk)))
            body = '\n'.join(f'm{j}: {kind}(id: $id{j}, tags: ["sw-reindex"]) {{ userErrors {{ field message }} }}' for j in range(len(chunk)))
            d = gql(f'mutation({head}) {{\n{body}\n}}', {f'id{j}': pid for j, pid in enumerate(chunk)})
            for j in range(len(chunk)):
                assert not d[f'm{j}']['userErrors'], d[f'm{j}']
        print(kind, len(ids), file=sys.stderr)
        time.sleep(5)
    left = gql('{ productsCount(query: "tag:sw-reindex") { count } }')['productsCount']['count']
    json.dump({'products': len(ids), 'left_with_tag': left}, open(P(work, 'reindex.json'), 'w'))
    print('reindexed', len(ids), 'left with the tag:', left)


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd, work = sys.argv[1], os.path.abspath(sys.argv[2])
    os.makedirs(work, exist_ok=True)
    if cmd == 'fetch':
        json.dump(fetch(), open(P(work, 'before.json'), 'w'), ensure_ascii=False)
        print('fetched')
    else:
        {'plan': lambda: cmd_plan(work), 'apply': lambda: cmd_apply(work), 'check': lambda: cmd_check(work),
         'reindex': lambda: cmd_reindex(work), 'texts-plan': lambda: cmd_texts_plan(work),
         'texts-apply': lambda: cmd_texts_apply(work), 'texts-check': lambda: cmd_texts_check(work)}.get(cmd, lambda: sys.exit(__doc__))()


if __name__ == '__main__':
    main()
