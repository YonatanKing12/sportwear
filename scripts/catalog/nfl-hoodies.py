"""The 93 olive NFL hoodies (product type Hoodie, DRAFT since the owner's import of 2026-09-26): bring them up to the
standard of the live NFL jerseys, set the kids price, and activate them (owner, 2026-11-28: "להפעיל את כל 93
הקפוצ'ונים, מחיר ילדים 199").

Usage: python3 scripts/catalog/nfl-hoodies.py <command> <work_dir>

  fetch     Saves every Hoodie product as it is now (all fields this script may change) to <work>/before.json.
  plan      Writes <work>/plan.json from before.json and catalog/taxonomy.json, never writing to Shopify:
            - description in he/en/ar in the jerseys' form (a sentence, then bullets), only what every product photo
              shows (olive hoodie, team logo on the chest, drawstring hood, front pocket, long sleeves) and what the
              title and the supplier's album say (men's / women's / kids', 2025 model, sizes S to XL);
            - SEO description in he/en/ar (the SEO title stays empty, so the page title follows the title);
            - tag 'new' (every NFL jersey has it), category aa-1-1-7-2 (Hoodies), the supplier album as
              sportwear.source_url, the men's <-> kids counterpart of the same team (the same design: the kids
              product shows the men's photo), mm-google-shopping.custom_product, the category metafields (age group,
              target gender: female for the women's, unisex otherwise as google-shopping.py; colour olive);
            - variants: price ₪199 for kids (catalog/pricing.json), ₪249 stays for men and women, compare-at empty,
              the Google variant fields of google-shopping.py, 5 available per size at Tlalim where it is not;
            - the option's en/ar name (Size / المقاس) where it is missing.
  female    Creates the shopify--target-gender metaobject 'female' (taxonomy value Female) if it does not exist.
  apply     Sends plan.json product by product (idempotent; the product must still be DRAFT and unpublished).
            Writes <work>/applied.json with each product's before values.
  check     Fetches again into <work>/after.json and compares with the plan.
  activate  Owner's go-ahead only: status ACTIVE and published to the Online Store and Google & YouTube.
            Writes <work>/activated.json.
  manual    Sets the hoodie collections (nfl-hoodies, -men, -women, -kids) to sortOrder MANUAL, so
            collection-order.py can order them (catalog/collection-order.json lists them). Writes <work>/manual.json.
  reorder <moves.json>  Applies collection-order.py's moves with collectionReorderProducts, waiting for each job.
            Writes <work>/reorder.json.
  reindex   Adds, then removes the temporary tag sw-reindex on the 93, so the storefront filters see their values.

The Admin API goes through a helper that holds the token outside the repo: set SW_GQL to its path
(gql.py <file.graphql> [vars.json], prints the JSON). No secret is read or written here.
"""
import importlib.util
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOCATION = 'gid://shopify/Location/114120163632'  # Tlalim
CATEGORY = 'gid://shopify/TaxonomyCategory/aa-1-1-7-2'  # Activewear Sweatshirts & Hoodies > Hoodies
QTY = 5
SIZES = ['S', 'M', 'L', 'XL']
OPTION = {'en': 'Size', 'ar': 'المقاس'}  # as on the live jerseys
PRICES = {'adult': '249.00', 'women': '249.00', 'kids': '199.00'}  # catalog/pricing.json
FEMALE_TAXONOMY_VALUE = 'gid://shopify/TaxonomyValue/18'  # Target gender: Female
# The supplier's three albums (968-NBA on Yupoo; titles read on 2026-11-28): 2025款致敬卫衣齐全大装（S-4XL）, …女装齐全（S-2XL）,
# …童装齐全（S-XL）. The product's album: tag is <album>-<item>.
ALBUM_URL = 'https://1464316803.x.yupoo.com/albums/{}?uid=1'
PUBLICATIONS = {'Online Store': 'gid://shopify/Publication/309753676080', 'Google & YouTube': 'gid://shopify/Publication/309904376112'}
HOODIE_COLLECTIONS = ['nfl-hoodies', 'nfl-hoodies-men', 'nfl-hoodies-women', 'nfl-hoodies-kids']


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GS = load('google_shopping', os.path.join(ROOT, 'scripts', 'catalog', 'google-shopping.py'))
gql = GS.gql
TAX = json.load(open(os.path.join(ROOT, 'catalog', 'taxonomy.json'), encoding='utf-8'))

NODE = '''id title handle status productType vendor tags descriptionHtml
  seo { title description } category { id }
  options { id name values }
  metafields(first: 50) { nodes { namespace key type value } }
  media(first: 10) { nodes { id alt status ... on MediaImage { image { url } } } }
  variants(first: 10) { nodes { id title sku price compareAtPrice inventoryPolicy taxable
    selectedOptions { name value }
    metafields(first: 20) { nodes { namespace key value } }
    inventoryItem { id tracked requiresShipping
      inventoryLevels(first: 5) { nodes { location { id } quantities(names: ["available", "on_hand"]) { name quantity } } } } } }
  resourcePublicationsV2(first: 10, onlyPublished: false) { nodes { isPublished publication { name } } }
  collections(first: 30) { nodes { handle } }
  en: translations(locale: "en") { key value outdated }
  ar: translations(locale: "ar") { key value outdated }'''
FULL = ('query($after: String) { products(first: 10, after: $after, query: "product_type:Hoodie") {'
        ' pageInfo { hasNextPage endCursor } nodes { ' + NODE + ' } } }')
ONE = 'query($id: ID!) { product(id: $id) { ' + NODE + ' } }'


def P(work, *a):
    return os.path.join(work, *a)


def errs(r):
    return r.get('userErrors') or r.get('mediaUserErrors') or []


def must(r):
    if errs(r):
        raise RuntimeError(json.dumps(errs(r), ensure_ascii=False))
    return r


def fetch_all():
    out, after = [], None
    while True:
        d = gql(FULL, {'after': after})['products']
        out += d['nodes']
        if not d['pageInfo']['hasNextPage']:
            return out
        after = d['pageInfo']['endCursor']


def fetch_one(pid):
    return gql(ONE, {'id': pid})['product']


def tag(p, prefix):
    vals = [t[len(prefix):] for t in p['tags'] if t.startswith(prefix)]
    assert len(vals) == 1, (p['handle'], prefix, vals)
    return vals[0]


def qty(v):
    return {q['name']: q['quantity'] for l in v['inventoryItem']['inventoryLevels']['nodes'] if l['location']['id'] == LOCATION
            for q in l['quantities']}


# ---------------------------------------------------------------------------------------------------- texts

def texts(team, aud):
    kids = aud == 'kids'
    who_he = {'adult': 'לגברים', 'women': 'לנשים', 'kids': 'לילדים'}[aud]
    who_en = {'adult': 'men', 'women': 'women', 'kids': 'kids'}[aud]
    who_ar = {'adult': 'للرجال', 'women': 'للنساء', 'kids': 'للأطفال'}[aud]
    # Sizes follow the supplier's albums (28.11, sizes-supplier.py): men's S-4XL, women's S-XXL, kids S-XL.
    top = {'adult': '4XL', 'women': 'XXL', 'kids': 'XL'}[aud]
    sizes_he, sizes_en, sizes_ar = (('מידות ילדים S עד XL', 'Kids sizes S to XL', 'مقاسات الأطفال من S إلى XL') if kids
                                    else (f'מידות S עד {top}', f'Sizes S to {top}', f'المقاسات من S إلى {top}'))
    he = (f"<p>קפוצ׳ון של {team['he']} {who_he} בצבע ירוק זית, דגם 2025, עם סמל הקבוצה על החזה.</p>"
          f"<ul><li>ברדס עם שרוכים וכיס קדמי</li><li>שרוול ארוך</li><li>{sizes_he}</li></ul>")
    en = (f"<p>{team['en']} hoodie for {who_en} in olive green, 2025 model, with the team logo on the chest.</p>"
          f"<ul><li>Drawstring hood and front pocket</li><li>Long sleeves</li><li>{sizes_en}</li></ul>")
    ar = (f"<p>هودي لفريق {team['ar']} {who_ar} باللون الأخضر الزيتي، موديل 2025، مع شعار الفريق على الصدر.</p>"
          f"<ul><li>غطاء رأس برباط وجيب أمامي</li><li>أكمام طويلة</li><li>{sizes_ar}</li></ul>")
    seo_he = f"קפוצ׳ון של {team['he']} {who_he} בצבע ירוק זית, דגם 2025, עם סמל הקבוצה על החזה, ב{sizes_he}."
    seo_en = f"{team['en']} hoodie for {who_en} in olive green, 2025 model, team logo on the chest, {sizes_en[0].lower() + sizes_en[1:]}."
    seo_ar = f"هودي لفريق {team['ar']} {who_ar} باللون الأخضر الزيتي، موديل 2025، شعار الفريق على الصدر، {sizes_ar}."
    for s in (seo_he, seo_en, seo_ar):
        assert len(s) <= 155, s
    banned = ('מקורי', 'original', 'authentic', 'genuine', 'official', 'رسمي', 'أصلي', 'רשמי')
    assert not any(b in (he + en + ar + seo_he + seo_en + seo_ar).lower() for b in banned)
    return {'he': he, 'en': en, 'ar': ar}, {'he': seo_he, 'en': seo_en, 'ar': seo_ar}


# ---------------------------------------------------------------------------------------------------- plan

def metaobjects():
    mo = {}
    for t in GS.CATMETA_TYPES:
        for n in gql('query($t: String!) { metaobjects(type: $t, first: 100) { nodes { id handle } } }', {'t': t})['metaobjects']['nodes']:
            mo[f"{t}:{n['handle']}"] = n['id']
    return mo


def cmd_plan(work):
    products = json.load(open(P(work, 'before.json')))
    mo = metaobjects()
    female = mo.get('shopify--target-gender:female')
    assert female, 'run "female" first'
    by_team = {}
    for p in products:
        by_team.setdefault(tag(p, 'team:'), {})[tag(p, 'audience:')] = p
    plan = []
    for p in sorted(products, key=lambda x: x['handle']):
        assert p['status'] == 'DRAFT' and p['productType'] == 'Hoodie'
        aud, team_slug = tag(p, 'audience:'), tag(p, 'team:')
        team = TAX['teams']['american-football:' + team_slug]
        album = tag(p, 'album:').split('-')[0]
        desc, seo = texts(team, aud)
        tags = sorted(set(p['tags']) | {'new'}, key=str.lower)
        price = PRICES[aud]
        g = {'en_title': None, 'tags': p['tags'], 'audience': aud}
        google_v = {'age_group': GS.age_group(g), 'gender': GS.gender(g), 'condition': 'new', 'custom_label_0': GS.sport(g),
                    'custom_label_1': 'nfl', 'custom_label_2': {'adult': 'adult', 'kids': 'kids'}[GS.age_group(g)],
                    'custom_label_3': GS.price_band(price), 'custom_label_4': tag(p, 'source:')}
        assert all(google_v.values()), google_v
        mf = [
            {'namespace': 'sportwear', 'key': 'source_url', 'type': 'url', 'value': ALBUM_URL.format(album)},
            {'namespace': GS.NS, 'key': 'custom_product', 'type': 'boolean', 'value': 'true'},
            {'namespace': 'shopify', 'key': 'age-group', 'type': 'list.metaobject_reference',
             'value': json.dumps([mo['shopify--age-group:' + ('kids' if aud == 'kids' else 'adults')]])},
            {'namespace': 'shopify', 'key': 'target-gender', 'type': 'list.metaobject_reference',
             'value': json.dumps([female if aud == 'women' else mo['shopify--target-gender:unisex']])},
            {'namespace': 'shopify', 'key': 'color-pattern', 'type': 'list.metaobject_reference',
             'value': json.dumps([mo['shopify--color-pattern:olive']])},
        ]
        other = {'adult': 'kids', 'kids': 'adult'}.get(aud)
        cp = by_team[team_slug].get(other) if other else None
        if cp:
            mf.append({'namespace': 'sportwear', 'key': 'counterpart', 'type': 'product_reference', 'value': cp['id']})
        have = {(m['namespace'], m['key']): m['value'] for m in p['metafields']['nodes']}
        assert have.get(('sportwear', 'audience')) == aud and have.get(('sportwear', 'team_handle')) == team_slug
        assert have.get(('sportwear', 'league_handle')) == 'nfl' and have.get(('sportwear', 'season')) == '2025'
        assert p['options'][0]['name'] == 'מידה' and p['options'][0]['values'] == SIZES
        variants = []
        for v in p['variants']['nodes']:
            q = qty(v)
            variants.append({'id': v['id'], 'size': v['selectedOptions'][0]['value'], 'inventory_item': v['inventoryItem']['id'],
                             'price': price, 'google': google_v,
                             'before': {'price': v['price'], 'compareAtPrice': v['compareAtPrice'], 'sku': v['sku'], 'quantity': q,
                                        'google': {m['key']: m['value'] for m in v['metafields']['nodes'] if m['namespace'] == GS.NS}}})
        en = {t['key']: t['value'] for t in p['en']}
        ar = {t['key']: t['value'] for t in p['ar']}
        plan.append({
            'id': p['id'], 'handle': p['handle'], 'title': p['title'], 'audience': aud, 'team': team_slug, 'album': tag(p, 'album:'),
            'product': {'id': p['id'], 'tags': tags, 'descriptionHtml': desc['he'], 'seo': {'description': seo['he']},
                        'category': CATEGORY, 'metafields': mf},
            'translations': {'en': {'body_html': desc['en'], 'meta_description': seo['en']},
                             'ar': {'body_html': desc['ar'], 'meta_description': seo['ar']}},
            'option': {'id': p['options'][0]['id']},
            'variants': variants,
            'counterpart': cp and {'id': cp['id'], 'handle': cp['handle']},
            'before': {'tags': p['tags'], 'descriptionHtml': p['descriptionHtml'], 'seo': p['seo'], 'category': p['category'],
                       'metafields': {f"{m['namespace']}.{m['key']}": m['value'] for m in p['metafields']['nodes']},
                       'en': en, 'ar': ar, 'status': p['status'],
                       'published_on': [n['publication']['name'] for n in p['resourcePublicationsV2']['nodes'] if n['isPublished']],
                       'media': [{'id': m['id'], 'alt': m['alt']} for m in p['media']['nodes']],
                       'collections': sorted(c['handle'] for c in p['collections']['nodes'])},
        })
    json.dump(plan, open(P(work, 'plan.json'), 'w'), ensure_ascii=False, indent=1)
    n = {a: sum(1 for x in plan if x['audience'] == a) for a in ('adult', 'women', 'kids')}
    print(len(plan), 'products', n, sum(1 for x in plan if x['counterpart']), 'with a counterpart,',
          sum(1 for x in plan for v in x['variants'] if v['price'] != v['before']['price']), 'variant prices to change')


# ---------------------------------------------------------------------------------------------------- female

def cmd_female(work):
    mo = metaobjects()
    if 'shopify--target-gender:female' in mo:
        print('exists', mo['shopify--target-gender:female'])
        return
    r = must(gql('''mutation($m: MetaobjectCreateInput!) { metaobjectCreate(metaobject: $m) { metaobject { id handle } userErrors { field message code } } }''',
                 {'m': {'type': 'shopify--target-gender', 'handle': 'female',
                        'fields': [{'key': 'label', 'value': 'Female'}, {'key': 'taxonomy_reference', 'value': FEMALE_TAXONOMY_VALUE}]}})['metaobjectCreate'])
    json.dump(r['metaobject'], open(P(work, 'female.json'), 'w'), indent=1)
    print('created', r['metaobject'])


# ---------------------------------------------------------------------------------------------------- apply

def digests(rid):
    t = gql('query($id: ID!) { translatableResource(resourceId: $id) { translatableContent { key value digest } } }', {'id': rid})
    return {c['key']: (c['digest'], c['value']) for c in t['translatableResource']['translatableContent']}


def register(rid, loc, values, d):
    t = [{'locale': loc, 'key': k, 'value': v, 'translatableContentDigest': d[k][0]} for k, v in values.items()]
    must(gql('''mutation($id: ID!, $t: [TranslationInput!]!) { translationsRegister(resourceId: $id, translations: $t) {
               userErrors { field message } } }''', {'id': rid, 't': t})['translationsRegister'])


def apply_one(x, log):
    pid = x['id']
    cur = fetch_one(pid)
    assert cur['status'] == 'DRAFT', (pid, cur['status'])
    assert not any(n['isPublished'] for n in cur['resourcePublicationsV2']['nodes']), (pid, 'published')
    done = []
    r = must(gql('''mutation($p: ProductUpdateInput!) { productUpdate(product: $p) { product { id status } userErrors { field message } } }''',
                 {'p': x['product']})['productUpdate'])
    assert r['product']['status'] == 'DRAFT'
    done.append('product')
    inp = [{'id': v['id'], 'price': v['price'], 'compareAtPrice': None,
            'metafields': [{'namespace': GS.NS, 'key': k, 'type': 'single_line_text_field', 'value': val} for k, val in v['google'].items()]}
           for v in x['variants']]
    must(gql('''mutation($pid: ID!, $v: [ProductVariantsBulkInput!]!) { productVariantsBulkUpdate(productId: $pid, variants: $v) {
               productVariants { id price } userErrors { field message } } }''', {'pid': pid, 'v': inp})['productVariantsBulkUpdate'])
    done.append('variants')
    curq = {v['inventoryItem']['id']: qty(v) for v in cur['variants']['nodes']}
    qs = [{'inventoryItemId': v['inventory_item'], 'locationId': LOCATION, 'quantity': QTY,
           'changeFromQuantity': curq[v['inventory_item']].get('available', 0)}
          for v in x['variants'] if curq.get(v['inventory_item'], {}).get('available') != QTY]
    if qs:
        must(gql('''mutation($i: InventorySetQuantitiesInput!) { inventorySetQuantities(input: $i) { userErrors { field message code } } }''',
                 {'i': {'name': 'available', 'reason': 'correction', 'referenceDocumentUri': 'sportwear://nfl-hoodies-2026-11-28',
                        'quantities': qs}})['inventorySetQuantities'])
        done.append(f'stock {len(qs)}')
    d = digests(pid)
    for loc in ('en', 'ar'):
        register(pid, loc, x['translations'][loc], d)
    od = digests(x['option']['id'])
    have = {loc: {t['key']: t['value'] for t in gql('query($id: ID!, $l: String!) { translatableResource(resourceId: $id) { translations(locale: $l) { key value } } }',
                                                     {'id': x['option']['id'], 'l': loc})['translatableResource']['translations']} for loc in OPTION}
    for loc, val in OPTION.items():
        if have[loc].get('name') != val:
            register(x['option']['id'], loc, {'name': val}, od)
            done.append(f'option {loc}')
    done.append('translations')
    log[x['handle']] = {'id': pid, 'steps': done, 'digests': {k: d[k][0] for k in ('body_html', 'meta_description')}}


def cmd_apply(work):
    plan = json.load(open(P(work, 'plan.json')))
    path = P(work, 'applied.json')
    log = json.load(open(path)) if os.path.exists(path) else {}
    for x in plan:
        if x['handle'] in log:
            continue
        apply_one(x, log)
        json.dump(log, open(path, 'w'), ensure_ascii=False, indent=1)
        print(x['handle'], log[x['handle']]['steps'], file=sys.stderr)
    print(len(log), 'applied')


# ---------------------------------------------------------------------------------------------------- check

def cmd_check(work, status='DRAFT'):
    after = {p['id']: p for p in fetch_all()}
    json.dump(list(after.values()), open(P(work, 'after.json'), 'w'), ensure_ascii=False, indent=1)
    plan = json.load(open(P(work, 'plan.json')))
    problems = {}
    for x in plan:
        a, pr, bad = after[x['id']], x['product'], []
        if a['descriptionHtml'].replace('\n', '') != pr['descriptionHtml']:
            bad.append('description')
        if {t.lower() for t in a['tags']} != {t.lower() for t in pr['tags']}:
            bad.append('tags')
        if a['seo']['description'] != pr['seo']['description'] or a['seo']['title']:
            bad.append('seo')
        if (a['category'] or {}).get('id') != pr['category']:
            bad.append('category')
        mf = {(m['namespace'], m['key']): m['value'] for m in a['metafields']['nodes']}
        for m in pr['metafields']:
            got = mf.get((m['namespace'], m['key']))
            if got != m['value'] and not (got and m['type'].startswith('list.') and json.loads(got) == json.loads(m['value'])):
                bad.append(f"metafield {m['namespace']}.{m['key']}")
        for k, v in x['before']['metafields'].items():  # nothing that was there may be lost
            if mf.get(tuple(k.split('.', 1))) is None:
                bad.append(f'lost {k}')
        if a['title'] != x['title'] or a['handle'] != x['handle']:
            bad.append('title/handle')
        if a['status'] != status:
            bad.append('status')
        pubs = sorted(n['publication']['name'] for n in a['resourcePublicationsV2']['nodes'] if n['isPublished'])
        if pubs != (sorted(PUBLICATIONS) if status == 'ACTIVE' else []):
            bad.append(f'published {pubs}')
        if a['options'][0]['name'] != 'מידה' or a['options'][0]['values'] != SIZES:
            bad.append('options')
        want = {v['id']: v for v in x['variants']}
        for v in a['variants']['nodes']:
            w = want.get(v['id'])
            q = qty(v)
            vm = {m['key']: m['value'] for m in v['metafields']['nodes'] if m['namespace'] == GS.NS}
            if not w or v['price'] != w['price'] or v['compareAtPrice'] is not None or q.get('available') != QTY \
                    or v['inventoryPolicy'] != 'DENY' or not v['inventoryItem']['tracked'] or not v['taxable'] \
                    or not v['inventoryItem']['requiresShipping'] or vm != w['google'] or v['sku'] != w['before']['sku']:
                bad.append(f"variant {v['title']}")
        if len(a['variants']['nodes']) != len(want):
            bad.append('variant count')
        for loc in ('en', 'ar'):
            t = {tt['key']: tt for tt in a[loc]}
            for k, val in x['translations'][loc].items():
                if k not in t or t[k]['outdated'] or t[k]['value'].replace('\n', '') != val:
                    bad.append(f'{loc} {k}')
            if t.get('title', {}).get('value') != x['before'][loc]['title'] or t['title']['outdated']:
                bad.append(f'{loc} title')
        if [m['id'] for m in a['media']['nodes']] != [m['id'] for m in x['before']['media']] or any(m['status'] != 'READY' for m in a['media']['nodes']):
            bad.append('media')
        if bad:
            problems[x['handle']] = bad
    json.dump(problems, open(P(work, 'check.json'), 'w'), ensure_ascii=False, indent=1)
    print(len(plan) - len(problems), 'of', len(plan), 'match the plan')
    for h, b in problems.items():
        print(h, b)


# ---------------------------------------------------------------------------------------------------- activate

def cmd_activate(work):
    plan = json.load(open(P(work, 'plan.json')))
    path = P(work, 'activated.json')
    log = json.load(open(path)) if os.path.exists(path) else {}
    for x in plan:
        if x['handle'] in log:
            continue
        cur = fetch_one(x['id'])
        before = {'status': cur['status'], 'published_on': [n['publication']['name'] for n in cur['resourcePublicationsV2']['nodes'] if n['isPublished']]}
        assert cur['handle'] == x['handle'] and cur['title'] == x['title']
        must(gql('''mutation($p: ProductUpdateInput!) { productUpdate(product: $p) { product { status } userErrors { field message } } }''',
                 {'p': {'id': x['id'], 'status': 'ACTIVE'}})['productUpdate'])
        must(gql('''mutation($id: ID!, $i: [PublicationInput!]!) { publishablePublish(id: $id, input: $i) { userErrors { field message } } }''',
                 {'id': x['id'], 'i': [{'publicationId': v} for v in PUBLICATIONS.values()]})['publishablePublish'])
        cur = fetch_one(x['id'])
        after = {'status': cur['status'], 'published_on': sorted(n['publication']['name'] for n in cur['resourcePublicationsV2']['nodes'] if n['isPublished'])}
        assert after['status'] == 'ACTIVE' and after['published_on'] == sorted(PUBLICATIONS), (x['handle'], after)
        log[x['handle']] = {'id': x['id'], 'before': before, 'after': after}
        json.dump(log, open(path, 'w'), ensure_ascii=False, indent=1)
        print(x['handle'], after, file=sys.stderr)
    print(len(log), 'active')


# ---------------------------------------------------------------------------------------------------- collections

def cmd_manual(work):
    log = {}
    for h in HOODIE_COLLECTIONS:
        c = gql('query($h: String!) { collectionByHandle(handle: $h) { id sortOrder } }', {'h': h})['collectionByHandle']
        log[h] = {'id': c['id'], 'before': c['sortOrder']}
        if c['sortOrder'] != 'MANUAL':
            r = must(gql('''mutation($c: CollectionInput!) { collectionUpdate(input: $c) { collection { sortOrder } userErrors { field message } } }''',
                         {'c': {'id': c['id'], 'sortOrder': 'MANUAL'}})['collectionUpdate'])
            log[h]['after'] = r['collection']['sortOrder']
    json.dump(log, open(P(work, 'manual.json'), 'w'), indent=1)
    print(json.dumps(log, indent=1))


def cmd_reorder(work, moves_path):
    plans = json.load(open(moves_path))
    log = {}
    for h, x in plans.items():
        jobs = []
        for moves in x['calls']:
            r = must(gql('''mutation($id: ID!, $moves: [MoveInput!]!) { collectionReorderProducts(id: $id, moves: $moves) {
                           job { id done } userErrors { field message } } }''', {'id': x['id'], 'moves': moves})['collectionReorderProducts'])
            job = r['job']
            while job and not job['done']:
                time.sleep(2)
                job = gql('query($id: ID!) { job(id: $id) { id done } }', {'id': job['id']})['job']
            jobs.append(r['job']['id'] if r['job'] else None)
        log[h] = {'id': x['id'], 'moves': sum(len(m) for m in x['calls']), 'jobs': jobs}
        print(h, log[h]['moves'], file=sys.stderr)
    json.dump(log, open(P(work, 'reorder.json'), 'w'), indent=1)
    print(len(log), 'collections reordered')


def cmd_reindex(work):
    ids = [x['id'] for x in json.load(open(P(work, 'plan.json')))]
    for kind in ('tagsAdd', 'tagsRemove'):
        for i in range(0, len(ids), 25):
            chunk = ids[i:i + 25]
            head = ', '.join(f'$id{j}: ID!' for j in range(len(chunk)))
            body = '\n'.join(f'm{j}: {kind}(id: $id{j}, tags: ["sw-reindex"]) {{ userErrors {{ field message }} }}' for j in range(len(chunk)))
            d = gql(f'mutation({head}) {{\n{body}\n}}', {f'id{j}': pid for j, pid in enumerate(chunk)})
            for j in range(len(chunk)):
                must(d[f'm{j}'])
        print(kind, len(ids), file=sys.stderr)
        time.sleep(5)
    left = gql('{ productsCount(query: "product_type:Hoodie AND tag:sw-reindex") { count } }')['productsCount']['count']
    json.dump({'products': len(ids), 'left_with_tag': left}, open(P(work, 'reindex.json'), 'w'))
    print('reindexed', len(ids), 'left with the tag:', left)


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd, work = sys.argv[1], os.path.abspath(sys.argv[2])
    os.makedirs(work, exist_ok=True)
    if cmd == 'fetch':
        json.dump(fetch_all(), open(P(work, 'before.json'), 'w'), ensure_ascii=False, indent=1)
        print('fetched')
    else:
        {'plan': lambda: cmd_plan(work), 'female': lambda: cmd_female(work), 'apply': lambda: cmd_apply(work),
         'check': lambda: cmd_check(work, os.environ.get('STATUS', 'DRAFT')), 'activate': lambda: cmd_activate(work),
         'manual': lambda: cmd_manual(work), 'reorder': lambda: cmd_reorder(work, sys.argv[3]),
         'reindex': lambda: cmd_reindex(work)}.get(cmd, lambda: sys.exit(__doc__))()


if __name__ == '__main__':
    main()
