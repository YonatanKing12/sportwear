"""Bring the NFL drafts the owner's image tool created on 2026-11-28 up to the standard of the 191 live NFL jerseys.

Usage: python3 scripts/catalog/nfl-drafts.py <command> <work_dir> [args]

  map <audit.md> <prompts.jsonl>  Parses the owner's audit report (rows NFL-001..118, product id or "חסר") and the
         prompt file (row -> handle, render file, supplier reference) into <work>/map.json.
  fetch  Saves every mapped draft as it is now (all fields this script may change) to <work>/before/<row>.json.
  plan   Writes <work>/plan.json from catalog/sources/nfl-cyq888/picks.json through nfl-build.py's own builder
         (title, texts in he/en/ar, tags, SKUs), with the sizes of today (adults S-XXL, kids S-XL), the owner's
         prices (catalog/pricing.json: ₪139 adults, ₪89 kids), 5 per size at Tlalim, the filter metafields,
         the adult <-> kids counterpart (also with the 191 live jerseys), an SEO title with the player, and the
         Google fields of scripts/catalog/google-shopping.py. Never writes to Shopify.
  apply  Sends plan.json, product by product (idempotent: each step checks the product's state first). The
         status stays DRAFT and no publication is added. Live products are never written. Writes <work>/applied.json.
  names  The player's name in the title, as scripts/catalog/player-names.py put it into the 191 live NFL jerseys
         on 2026-11-28: right after the team, before 'מספר N' / '#N' / 'رقم N' (he/en/ar titles and the stored alt
         texts). The SEO title, which only added the player, would now repeat the title: it is cleared and the
         en/ar meta_title translations removed, as on the live jerseys, so the page title follows the title.
         Updates plan.json (so check compares with the new values) and writes <work>/names.json.
  check  Fetches the drafts again into <work>/after/ and compares them with the plan; prints the differences.
  activate <excluded rows, comma-separated>  On the owner's go-ahead: status ACTIVE and published to the Online Store and
         Google & YouTube (where the 191 live jerseys are; not Point of Sale), product by product, skipping the
         excluded rows (they stay DRAFT and unpublished). Writes <work>/activated.json with before and after.
  live-links  ONLY at activation: writes the counterpart on the live side of each new pair (the live product ->
         the new one). Not run while the new products are drafts, so no live page links to a draft.

The Admin API goes through a helper that holds the token outside the repo: set SW_GQL to its path
(gql.py <file.graphql> [vars.json], prints the JSON). No secret is read or written here.
"""
import hashlib
import importlib.util
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(ROOT, 'catalog', 'sources', 'nfl-cyq888')
LOCATION = 'gid://shopify/Location/114120163632'  # Tlalim, where every product keeps its stock
CATEGORY = 'gid://shopify/TaxonomyCategory/aa-1-24-7'  # Sports Uniforms, as on every jersey
IMPORT_TAG = 'import:2026-11-28'
QTY = 5
SIZES = {'adult': ['S', 'M', 'L', 'XL', 'XXL'], 'kids': ['S', 'M', 'L', 'XL']}
OPTION = {'he': 'מידה', 'en': 'Size', 'ar': 'المقاس'}  # as on the live jerseys (translatableResource of their option)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


argv, sys.argv = sys.argv, [sys.argv[0], '/nonexistent']  # nfl-build.py reads its work dir at import
NB = load('nfl_build', os.path.join(ROOT, 'scripts', 'catalog', 'nfl-build.py'))
GS = load('google_shopping', os.path.join(ROOT, 'scripts', 'catalog', 'google-shopping.py'))
sys.argv = argv
gql = GS.gql

FULL = '''query($id: ID!) { product(id: $id) {
  id title handle status productType vendor tags descriptionHtml templateSuffix
  seo { title description } category { id }
  options { id name values }
  metafields(first: 50) { nodes { namespace key type value } }
  media(first: 10) { nodes { id alt status ... on MediaImage { image { url width height } } } }
  variants(first: 10) { nodes { id title sku price compareAtPrice inventoryPolicy taxable barcode position
    selectedOptions { name value }
    metafields(first: 20) { nodes { namespace key value } }
    inventoryItem { id tracked requiresShipping measurement { weight { unit value } }
      inventoryLevels(first: 5) { nodes { location { id } quantities(names: ["available", "on_hand"]) { name quantity } } } } } }
  resourcePublicationsV2(first: 10, onlyPublished: false) { nodes { isPublished publication { name } } }
  en: translations(locale: "en") { key value outdated }
  ar: translations(locale: "ar") { key value outdated }
} }'''


def P(work, *a):
    return os.path.join(work, *a)


# ---------------------------------------------------------------------------------------------------- map / fetch

def cmd_map(work, audit_md, prompts_jsonl):
    audit = {}
    for line in open(audit_md, encoding='utf-8'):
        m = re.match(r'\| (NFL-\d{3})-F, NFL-\d{3}-B \| (.+?) \| (\S+) \| (\S+) \| (\d+) \| (\S+) \|(.*)\|', line)
        if m:
            audit[m.group(1)] = {'title': m.group(2), 'product_id': m.group(3) if m.group(3).isdigit() else None,
                                 'audit_status': m.group(4), 'ready_media': int(m.group(5)), 'result': m.group(6),
                                 'audit_note': m.group(7).strip()}
    out = {}
    for line in open(prompts_jsonl, encoding='utf-8'):
        r = json.loads(line)
        if r['action'] != 'new_product_render':
            continue
        rid, side = r['row_id'][:7], r['row_id'][-1]
        e = out.setdefault(rid, {**audit[rid], 'handle': r['handle'], 'title_prompt': r['title_he']})
        e[{'F': 'front', 'B': 'back'}[side]] = {'file': r['output_filename'], 'alt_he': r['alt_he'],
                                                 'refs': r['reference_files'].split('|'),
                                                 'ref_urls': r['reference_image_urls'].split('|')}
    json.dump(out, open(P(work, 'map.json'), 'w'), ensure_ascii=False, indent=1)
    print(len(out), 'rows,', sum(1 for e in out.values() if e['product_id']), 'with a product')


def created(work):
    return {rid: e for rid, e in json.load(open(P(work, 'map.json'))).items() if e['product_id']}


def cmd_fetch(work, sub='before'):
    os.makedirs(P(work, sub), exist_ok=True)
    for rid, e in sorted(created(work).items()):
        p = gql(FULL, {'id': 'gid://shopify/Product/' + e['product_id']})['product']
        json.dump(p, open(P(work, sub, rid + '.json'), 'w'), ensure_ascii=False, indent=1)
    print('fetched', len(created(work)), 'into', sub)


# ---------------------------------------------------------------------------------------------------- plan

def seo_title(spec, lang):
    """The product title's words plus the player the title lacks (as products-seo.py does for the other jerseys)."""
    t, pl, kids = spec['team'], spec['player'], spec['audience'] == 'kids'
    retro = 'style:retro' in spec['tags']
    n = spec['number']
    c = spec['colour']
    if lang == 'he':
        s = f"חולצת פוטבול {t['he']}{' לילדים' if kids else ''} {pl['he']} {n} {c['he']}{' רטרו' if retro else ''}"
        if len(s) > 60:
            s = s.replace('חולצת פוטבול', 'חולצת NFL', 1)
    elif lang == 'en':
        s = f"{t['en']} {pl['en']} #{n}{' Kids' if kids else ''} NFL Jersey – {c['en']}{' Throwback' if retro else ''}"
        if len(s) > 60:
            s = s.replace(' NFL Jersey', ' Jersey', 1)
    else:
        s = f"قميص كرة القدم الأمريكية {t['ar']}{' للأطفال' if kids else ''} {pl['ar']} {n} {c['ar']}{' ريترو' if retro else ''}"
        if len(s) > 60:
            s = s.replace('قميص كرة القدم الأمريكية', 'قميص NFL', 1)
    return s


def xxl(text):
    """nfl-build.py writes the October range 'S to XL'; adults are S to XXL since 2026-11-28 (live texts too)."""
    for a, b in (('מידות S עד XL', 'מידות S עד XXL'), ('Sizes S to XL', 'Sizes S to XXL'), ('sizes S to XL', 'sizes S to XXL'),
                 ('المقاسات من S إلى XL', 'المقاسات من S إلى XXL')):
        text = text.replace(a, b)
    return text


def cmd_plan(work):
    picks = json.load(open(os.path.join(SRC, 'picks.json')))['picks']
    status = {s['handle']: s for s in json.load(open(os.path.join(SRC, 'status.json')))['picks']}
    rows = created(work)
    by_handle = {}
    for p in picks:
        b = NB.build(p, None)
        by_handle[b['handle']] = (p, b)
    new_ids = {e['handle']: 'gid://shopify/Product/' + e['product_id'] for e in rows.values()}
    # counterparts: same team, number, colour, style and detail; exactly one adult and one kids among the products
    # that exist (the 191 live ones and the new drafts), as nfl-build.py pairs them
    detail = lambda p: (NB.DETAILS.get((p['audience'], p['team'], p['number'], p['color'], p['photo'])) or [None] * 5)[4]
    key = lambda p: (p['team'], p['number'], p['color'], p.get('style_guess') == 'throwback', detail(p))
    groups = {}
    for h, (p, b) in by_handle.items():
        if status[h]['status'] == 'created':
            gid = status[h]['product_id']
        elif h in new_ids:
            gid = new_ids[h]
        else:
            continue
        groups.setdefault(key(p), {}).setdefault(p['audience'], []).append((h, gid, h in new_ids))
    counterpart = {}
    for g in groups.values():
        a, k = g.get('adult', []), g.get('kids', [])
        if len(a) == 1 and len(k) == 1:
            counterpart[a[0][0]] = {'handle': k[0][0], 'id': k[0][1], 'new': k[0][2]}
            counterpart[k[0][0]] = {'handle': a[0][0], 'id': a[0][1], 'new': a[0][2]}
    # Google category metafields: the standard metaobjects created on 2026-11-28 (google-shopping.py catmeta)
    mo = {}
    for t in GS.CATMETA_TYPES:
        for n in gql('query($t: String!) { metaobjects(type: $t, first: 100) { nodes { id handle } } }', {'t': t})['metaobjects']['nodes']:
            mo[f"{t}:{n['handle']}"] = n['id']
    plan = {}
    for rid, e in sorted(rows.items()):
        p, b = by_handle[e['handle']]
        before = json.load(open(P(work, 'before', rid + '.json')))
        aud = p['audience']
        kids = aud == 'kids'
        price = NB.PRICES[('NFL Jersey', aud)]
        he_c, en_c, ar_c = (NB.COLOR_OVERRIDES.get((p['team'], p['color'])) or NB.COLORS[p['color']])[:3]
        spec = {'team': b['team'], 'player': b['player'], 'audience': aud, 'number': p['number'],
                'colour': {'he': he_c, 'en': en_c, 'ar': ar_c}, 'tags': b['tags']}
        tags = [IMPORT_TAG if t == 'import:2026-10-04' else t for t in b['tags']]
        keep = [t for t in before['tags'] if t == 'nov28-image-prompts']  # the owner's tool marks its own uploads
        tags += [t for t in keep if t not in tags]
        tr = b['translations']
        desc_he, desc_en, desc_ar = b['description_html_he'], tr['en']['description_html'], tr['ar']['description_html']
        mdesc = {'he': b['seo']['description_he'], 'en': tr['en']['seo_description'], 'ar': tr['ar']['seo_description']}
        if not kids:
            desc_he, desc_en, desc_ar = xxl(desc_he), xxl(desc_en), xxl(desc_ar)
            mdesc = {k: xxl(v) for k, v in mdesc.items()}
        st = {lang: seo_title(spec, lang) for lang in ('he', 'en', 'ar')}
        mf = [
            {'namespace': 'sportwear', 'key': 'audience', 'type': 'single_line_text_field', 'value': aud},
            {'namespace': 'sportwear', 'key': 'team_handle', 'type': 'single_line_text_field', 'value': p['team']},
            {'namespace': 'sportwear', 'key': 'league_handle', 'type': 'single_line_text_field', 'value': 'nfl'},
            {'namespace': 'sportwear', 'key': 'player', 'type': 'list.single_line_text_field', 'value': json.dumps([b['player']['slug']])},
            {'namespace': 'sportwear', 'key': 'source_url', 'type': 'url', 'value': b['source']['url']},
            {'namespace': 'mm-google-shopping', 'key': 'custom_product', 'type': 'boolean', 'value': 'true'},
        ]
        if 'style:retro' in tags:
            mf.append({'namespace': 'sportwear', 'key': 'styles', 'type': 'list.single_line_text_field', 'value': '["retro"]'})
        if e['handle'] in counterpart:
            mf.append({'namespace': 'sportwear', 'key': 'counterpart', 'type': 'product_reference', 'value': counterpart[e['handle']]['id']})
        g = {'en_title': tr['en']['title'], 'tags': tags, 'audience': aud}
        col = GS.colour(g)
        cat = {'age-group': [mo['shopify--age-group:' + {'adult': 'adults', 'kids': 'kids'}[aud]]],
               'target-gender': [mo['shopify--target-gender:unisex']]}
        if col:
            cat['color-pattern'] = [mo['shopify--color-pattern:' + c.lower().replace(' ', '-')] for c in col.split('/')]
        for k, v in cat.items():
            mf.append({'namespace': 'shopify', 'key': k, 'type': 'list.metaobject_reference', 'value': json.dumps(v)})
        google_v = {'age_group': GS.age_group(g), 'gender': GS.gender(g), 'condition': 'new', 'custom_label_0': 'nfl',
                    'custom_label_1': 'nfl', 'custom_label_2': aud, 'custom_label_3': GS.price_band(price),
                    'custom_label_4': 'nfl-cyq888'}
        sku_base = b['variants'][0]['sku'][:-2]  # nfl-build's SKU without '-S'
        variants = []
        for v in before['variants']['nodes']:
            size = v['selectedOptions'][0]['value']
            if size not in SIZES[aud]:
                variants.append({'id': v['id'], 'size': size, 'delete': True, 'before': {'price': v['price'], 'sku': v['sku']}})
                continue
            variants.append({'id': v['id'], 'size': size, 'inventory_item': v['inventoryItem']['id'],
                             'price': f'{price}.00', 'sku': f'{sku_base}-{size}', 'quantity': QTY, 'google': google_v,
                             'before': {'price': v['price'], 'sku': v['sku'],
                                        'quantity': {q['name']: q['quantity'] for l in v['inventoryItem']['inventoryLevels']['nodes']
                                                     if l['location']['id'] == LOCATION for q in l['quantities']}}})
        missing_sizes = [s for s in SIZES[aud] if s not in {v['size'] for v in variants}]
        alts = {'front': b['title_he'], 'back': b['title_he'] + ' (גב)'}
        plan[rid] = {
            'id': before['id'], 'handle': e['handle'], 'audience': aud, 'team': p['team'], 'number': p['number'],
            'colour': p['color'], 'player': b['player']['slug'], 'retro': 'style:retro' in tags, 'album': p['album'],
            'pick_status_before': status[e['handle']]['status'],
            'product': {'id': before['id'], 'title': b['title_he'], 'productType': 'NFL Jersey', 'vendor': 'SportWear',
                        'tags': tags, 'descriptionHtml': desc_he, 'seo': {'title': st['he'], 'description': mdesc['he']},
                        'category': CATEGORY, 'metafields': mf},
            'option': {'id': before['options'][0]['id'], 'from': before['options'][0]['name'], 'to': OPTION['he']},
            'variants': variants, 'missing_sizes': missing_sizes,
            'translations': {
                'en': {'title': tr['en']['title'], 'body_html': desc_en, 'meta_title': st['en'], 'meta_description': mdesc['en']},
                'ar': {'title': tr['ar']['title'], 'body_html': desc_ar, 'meta_title': st['ar'], 'meta_description': mdesc['ar']}},
            'option_translations': {'en': OPTION['en'], 'ar': OPTION['ar']},
            'alts': alts,
            'counterpart': counterpart.get(e['handle']),
        }
        assert not missing_sizes, (rid, missing_sizes)
        assert b['title_he'] == e['title_prompt'], (rid, b['title_he'], e['title_prompt'])
    live_links = sorted({(c['handle'], h) for h, c in counterpart.items() if h in new_ids and not c['new']})
    json.dump({'products': plan, 'live_links': [{'live_handle': lh, 'live_id': [s for s in status.values() if s['handle'] == lh][0]['product_id'],
                                                 'new_handle': nh, 'new_id': new_ids[nh]} for lh, nh in live_links]},
              open(P(work, 'plan.json'), 'w'), ensure_ascii=False, indent=1)
    titles = [x['product']['seo']['title'] for x in plan.values()]
    assert len(set(titles)) == len(titles), 'two SEO titles are the same'
    print(len(plan), 'products,', sum(1 for x in plan.values() if x['counterpart']), 'with a counterpart,',
          len(live_links), 'live products to link at activation')


# ---------------------------------------------------------------------------------------------------- apply

def errs(r):
    return r.get('userErrors') or []


def digests(rid_):
    t = gql('query($id: ID!) { translatableResource(resourceId: $id) { translatableContent { key value digest } } }', {'id': rid_})
    return {c['key']: (c['digest'], c['value']) for c in t['translatableResource']['translatableContent']}


def sha(v):
    return hashlib.sha256(v.encode()).hexdigest()


def apply_one(x, log):
    pid = x['id']
    cur = gql(FULL, {'id': pid})['product']
    assert cur['status'] == 'DRAFT', (pid, cur['status'])
    assert not any(n['isPublished'] for n in cur['resourcePublicationsV2']['nodes']), (pid, 'published')
    done = []
    # 1. product fields, metafields (filters, Google, counterpart), category
    r = gql('''mutation($p: ProductUpdateInput!) { productUpdate(product: $p) { product { id status } userErrors { field message } } }''',
            {'p': x['product']})['productUpdate']
    if errs(r):
        raise RuntimeError(json.dumps(errs(r)))
    assert r['product']['status'] == 'DRAFT'
    done.append('product')
    # 2. option name
    opt = cur['options'][0]
    if opt['name'] != x['option']['to']:
        r = gql('''mutation($pid: ID!, $o: OptionUpdateInput!) { productOptionUpdate(productId: $pid, option: $o) {
                   userErrors { field message } } }''', {'pid': pid, 'o': {'id': opt['id'], 'name': x['option']['to']}})['productOptionUpdate']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
        done.append('option')
    # 3. kids: the XXL variant goes (kids sizes S to XL)
    have = {v['id'] for v in cur['variants']['nodes']}
    dele = [v['id'] for v in x['variants'] if v.get('delete') and v['id'] in have]
    if dele:
        r = gql('''mutation($pid: ID!, $ids: [ID!]!) { productVariantsBulkDelete(productId: $pid, variantsIds: $ids) {
                   userErrors { field message } } }''', {'pid': pid, 'ids': dele})['productVariantsBulkDelete']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
        done.append('delete ' + ','.join(v['size'] for v in x['variants'] if v.get('delete')))
    # 4. price, SKU, Google variant metafields
    keep = [v for v in x['variants'] if not v.get('delete')]
    inp = [{'id': v['id'], 'price': v['price'], 'inventoryItem': {'sku': v['sku']},
            'metafields': [{'namespace': GS.NS, 'key': k, 'type': 'single_line_text_field', 'value': val} for k, val in v['google'].items()]}
           for v in keep]
    r = gql('''mutation($pid: ID!, $v: [ProductVariantsBulkInput!]!) { productVariantsBulkUpdate(productId: $pid, variants: $v) {
               productVariants { id price sku } userErrors { field message } } }''', {'pid': pid, 'v': inp})['productVariantsBulkUpdate']
    if errs(r):
        raise RuntimeError(json.dumps(errs(r)))
    done.append('variants')
    # 5. stock: 5 per size at Tlalim, only where it is still 0 (compare-and-set)
    curq = {v['inventoryItem']['id']: {q['name']: q['quantity'] for l in v['inventoryItem']['inventoryLevels']['nodes']
                                       if l['location']['id'] == LOCATION for q in l['quantities']} for v in cur['variants']['nodes']}
    qs = [{'inventoryItemId': v['inventory_item'], 'locationId': LOCATION, 'quantity': v['quantity'],
           'changeFromQuantity': curq[v['inventory_item']].get('available', 0)}
          for v in keep if curq.get(v['inventory_item'], {}).get('available') != v['quantity']]
    if qs:
        r = gql('''mutation($i: InventorySetQuantitiesInput!) { inventorySetQuantities(input: $i) {
                   userErrors { field message code } } }''',
                {'i': {'name': 'available', 'reason': 'correction', 'referenceDocumentUri': 'sportwear://nfl-new-2026-11-28', 'quantities': qs}})['inventorySetQuantities']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
        done.append(f'stock {len(qs)}')
    # 6. translations (digests read back from the store, so they match what Shopify keeps)
    d = digests(pid)
    for k in x['translations']['en']:
        assert k in d and d[k][1], (pid, k, 'no Hebrew value')
    for loc in ('en', 'ar'):
        t = [{'locale': loc, 'key': k, 'value': v, 'translatableContentDigest': d[k][0]} for k, v in x['translations'][loc].items()]
        r = gql('''mutation($id: ID!, $t: [TranslationInput!]!) { translationsRegister(resourceId: $id, translations: $t) {
                   userErrors { field message } } }''', {'id': pid, 't': t})['translationsRegister']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
    opt_id = x['option']['id']
    od = digests(opt_id)
    for loc, val in x['option_translations'].items():
        r = gql('''mutation($id: ID!, $t: [TranslationInput!]!) { translationsRegister(resourceId: $id, translations: $t) {
                   userErrors { field message } } }''',
                {'id': opt_id, 't': [{'locale': loc, 'key': 'name', 'value': val, 'translatableContentDigest': od['name'][0]}]})['translationsRegister']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
    done.append('translations')
    # 7. alt texts: only where they differ from the store's pattern (they were already right on 2026-11-28)
    alts = []
    for i, m in enumerate(cur['media']['nodes'][:2]):
        want = x['alts']['front' if i == 0 else 'back']
        if m['alt'] != want:
            alts.append({'id': m['id'], 'alt': want})
    if alts:
        r = gql('''mutation($pid: ID!, $m: [UpdateMediaInput!]!) { productUpdateMedia(productId: $pid, media: $m) {
                   mediaUserErrors { field message } } }''', {'pid': pid, 'm': alts})['productUpdateMedia']
        if r['mediaUserErrors']:
            raise RuntimeError(json.dumps(r['mediaUserErrors']))
        done.append(f'alt {len(alts)}')
    log[x['handle']] = {'id': pid, 'steps': done, 'digests': {k: d[k][0] for k in x['translations']['en']}}


def cmd_apply(work):
    plan = json.load(open(P(work, 'plan.json')))['products']
    path = P(work, 'applied.json')
    log = json.load(open(path)) if os.path.exists(path) else {}
    only = os.environ.get('ONLY')
    for rid, x in sorted(plan.items()):
        if only and rid not in only.split(','):
            continue
        if x['handle'] in log and not only:
            continue
        apply_one(x, log)
        json.dump(log, open(path, 'w'), ensure_ascii=False, indent=1)
        print(rid, x['handle'], log[x['handle']]['steps'], file=sys.stderr)
    print(len(log), 'applied')


# ---------------------------------------------------------------------------------------------------- check

def cmd_check(work):
    cmd_fetch(work, 'after')
    plan = json.load(open(P(work, 'plan.json')))['products']
    problems = {}
    for rid, x in sorted(plan.items()):
        a = json.load(open(P(work, 'after', rid + '.json')))
        pr, bad = x['product'], []
        for k in ('title', 'productType', 'vendor', 'descriptionHtml'):
            # Shopify keeps the HTML with a line break between list tags: compare without line breaks
            if a[k].replace('\n', '') != pr[k].replace('\n', ''):
                bad.append(k)
        if sorted(a['tags'], key=str.lower) != sorted(set(pr['tags']), key=str.lower) and \
                {t.lower() for t in a['tags']} != {t.lower() for t in pr['tags']}:
            bad.append('tags')
        if a['seo'] != pr['seo']:
            bad.append('seo')
        if (a['category'] or {}).get('id') != pr['category']:
            bad.append('category')
        mf = {(m['namespace'], m['key']): m['value'] for m in a['metafields']['nodes']}
        for m in pr['metafields']:
            got = mf.get((m['namespace'], m['key']))
            if got != m['value'] and not (got and m['type'].startswith('list.') and json.loads(got) == json.loads(m['value'])):
                bad.append(f"metafield {m['namespace']}.{m['key']}")
        if a['status'] != 'DRAFT':
            bad.append('status')
        if any(n['isPublished'] for n in a['resourcePublicationsV2']['nodes']):
            bad.append('published')
        if a['options'][0]['name'] != x['option']['to'] or a['options'][0]['values'] != SIZES[x['audience']]:
            bad.append(f"options {a['options']}")
        want = {v['id']: v for v in x['variants'] if not v.get('delete')}
        got_v = {v['id']: v for v in a['variants']['nodes']}
        if set(got_v) != set(want):
            bad.append('variant set')
        for vid, v in got_v.items():
            w = want.get(vid)
            if not w:
                continue
            q = {qq['name']: qq['quantity'] for l in v['inventoryItem']['inventoryLevels']['nodes'] if l['location']['id'] == LOCATION
                 for qq in l['quantities']}
            vm = {m['key']: m['value'] for m in v['metafields']['nodes'] if m['namespace'] == GS.NS}
            if v['price'] != w['price'] or v['sku'] != w['sku'] or q.get('available') != QTY or q.get('on_hand') != QTY \
                    or v['inventoryPolicy'] != 'DENY' or not v['inventoryItem']['tracked'] or not v['taxable'] \
                    or not v['inventoryItem']['requiresShipping'] or v['compareAtPrice'] is not None or vm != w['google']:
                bad.append(f"variant {v['title']}")
        for loc in ('en', 'ar'):
            t = {tt['key']: tt for tt in a[loc]}
            for k, val in x['translations'][loc].items():
                if k not in t or t[k]['outdated'] or (t[k]['value'] != val and t[k]['value'].replace('\n', '') != val.replace('\n', '')):
                    bad.append(f'{loc} {k}')
            if 'meta_title' not in x['translations'][loc] and 'meta_title' in t:
                bad.append(f'{loc} meta_title left')
        media = a['media']['nodes']
        if len(media) != 2 or any(m['status'] != 'READY' for m in media) or media[0]['alt'] != x['alts']['front'] \
                or media[1]['alt'] != x['alts']['back']:
            bad.append('media')
        if bad:
            problems[rid] = bad
    json.dump(problems, open(P(work, 'check.json'), 'w'), ensure_ascii=False, indent=1)
    print(len(plan) - len(problems), 'of', len(plan), 'match the plan')
    for rid, b in problems.items():
        print(rid, plan[rid]['handle'], b)


def cmd_names(work):
    PN = load('player_names', os.path.join(ROOT, 'scripts', 'catalog', 'player-names.py'))
    path = P(work, 'plan.json')
    full = json.load(open(path))
    picks = {NB.build(p, None)['handle']: p for p in json.load(open(os.path.join(SRC, 'picks.json')))['picks']}
    log = json.load(open(P(work, 'names.json'))) if os.path.exists(P(work, 'names.json')) else {}
    for rid, x in sorted(full['products'].items()):
        if x['handle'] in log:
            continue
        pick = picks[x['handle']]
        pl = NB.TAX['players'][x['player']]
        num, kids = x['number'], x['audience'] == 'kids'
        cur = gql(FULL, {'id': x['id']})['product']
        assert cur['status'] == 'DRAFT' and not any(n['isPublished'] for n in cur['resourcePublicationsV2']['nodes'])
        en = {t['key']: t['value'] for t in cur['en']}
        ar = {t['key']: t['value'] for t in cur['ar']}
        new = {'he': PN.insert(cur['title'], pl['he'], num, 'מספר', 'לילדים'),
               'en': PN.insert(en['title'], pl['en'], num, '#', None),
               'ar': PN.insert(ar['title'], pl['ar'], num, 'رقم', 'للأطفال')}
        assert all(new.values()), (rid, new)
        alts = []
        for m in cur['media']['nodes']:
            na = PN.insert(m['alt'], pl['he'], num, 'מספר', 'לילדים')
            assert na, (rid, m['alt'])
            if na != m['alt']:
                alts.append({'id': m['id'], 'before': m['alt'], 'after': na})
        dig = hashlib.sha256(new['he'].encode()).hexdigest()
        r = gql('''mutation($p: ProductUpdateInput!) { productUpdate(product: $p) { product { status } userErrors { field message } } }''',
                {'p': {'id': x['id'], 'title': new['he'], 'seo': {'title': '', 'description': cur['seo']['description']}}})['productUpdate']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
        assert r['product']['status'] == 'DRAFT'
        r = gql('''mutation($id: ID!, $t: [TranslationInput!]!) { translationsRegister(resourceId: $id, translations: $t) {
                   userErrors { field message } } }''', {'id': x['id'], 't': [
            {'locale': loc, 'key': 'title', 'value': new[loc], 'translatableContentDigest': dig} for loc in ('en', 'ar')]})['translationsRegister']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
        removed = {loc: v['meta_title'] for loc, v in (('en', en), ('ar', ar)) if v.get('meta_title')}
        if removed:
            r = gql('''mutation($id: ID!, $l: [String!]!) { translationsRemove(resourceId: $id, translationKeys: ["meta_title"], locales: $l) {
                       userErrors { field message } } }''', {'id': x['id'], 'l': sorted(removed)})['translationsRemove']
            if errs(r):
                raise RuntimeError(json.dumps(errs(r)))
        if alts:
            r = gql('''mutation($f: [FileUpdateInput!]!) { fileUpdate(files: $f) { userErrors { field message } } }''',
                    {'f': [{'id': a['id'], 'alt': a['after']} for a in alts]})['fileUpdate']
            if errs(r):
                raise RuntimeError(json.dumps(errs(r)))
        log[x['handle']] = {'row': rid, 'id': x['id'], 'player': x['player'],
                            'evidence': f"supplier photo review read \"{pick['name_on_back']} {num}\" on the back (picks.json, review.json); the render's back shows the same name",
                            'title': {'he': {'before': cur['title'], 'after': new['he']}, 'en': {'before': en['title'], 'after': new['en']},
                                      'ar': {'before': ar['title'], 'after': new['ar']}},
                            'seo_title': {'before': cur['seo']['title'], 'after': None}, 'meta_title_removed': removed, 'alts': alts}
        x['product']['title'] = new['he']
        x['product']['seo'] = {'title': None, 'description': cur['seo']['description']}
        for loc in ('en', 'ar'):
            x['translations'][loc]['title'] = new[loc]
            x['translations'][loc].pop('meta_title', None)
        x['alts'] = {'front': new['he'], 'back': new['he'] + ' (גב)'}
        json.dump(log, open(P(work, 'names.json'), 'w'), ensure_ascii=False, indent=1)
        json.dump(full, open(path, 'w'), ensure_ascii=False, indent=1)
        print(rid, new['he'], file=sys.stderr)
    print(len(log), 'titles with the player')


PUBLICATIONS = {'Online Store': 'gid://shopify/Publication/309753676080', 'Google & YouTube': 'gid://shopify/Publication/309904376112'}


def cmd_activate(work, excluded):
    plan = json.load(open(P(work, 'plan.json')))['products']
    path = P(work, 'activated.json')
    log = json.load(open(path)) if os.path.exists(path) else {}
    for rid, x in sorted(plan.items()):
        if rid in excluded or x['handle'] in log:
            continue
        cur = gql(FULL, {'id': x['id']})['product']
        before = {'status': cur['status'], 'published_on': [n['publication']['name'] for n in cur['resourcePublicationsV2']['nodes'] if n['isPublished']]}
        assert cur['title'] == x['product']['title'] and cur['handle'] == x['handle'], (rid, 'changed since the plan')
        r = gql('''mutation($p: ProductUpdateInput!) { productUpdate(product: $p) { product { status } userErrors { field message } } }''',
                {'p': {'id': x['id'], 'status': 'ACTIVE'}})['productUpdate']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
        r = gql('''mutation($id: ID!, $i: [PublicationInput!]!) { publishablePublish(id: $id, input: $i) { userErrors { field message } } }''',
                {'id': x['id'], 'i': [{'publicationId': v} for v in PUBLICATIONS.values()]})['publishablePublish']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
        cur = gql(FULL, {'id': x['id']})['product']
        after = {'status': cur['status'], 'published_on': sorted(n['publication']['name'] for n in cur['resourcePublicationsV2']['nodes'] if n['isPublished'])}
        assert after['status'] == 'ACTIVE' and after['published_on'] == sorted(PUBLICATIONS), (rid, after)
        log[x['handle']] = {'row': rid, 'id': x['id'], 'before': before, 'after': after}
        json.dump(log, open(path, 'w'), ensure_ascii=False, indent=1)
        print(rid, x['handle'], after, file=sys.stderr)
    print(len(log), 'active')


def cmd_live_links(work):
    links = json.load(open(P(work, 'plan.json')))['live_links']
    log = []
    for ln in links:
        cur = gql('query($id: ID!) { product(id: $id) { status m: metafield(namespace: "sportwear", key: "counterpart") { value } } }',
                  {'id': ln['new_id']})['product']
        if cur['status'] != 'ACTIVE':
            print('skip, not active yet:', ln['new_handle'])
            continue
        r = gql('''mutation($m: [MetafieldsSetInput!]!) { metafieldsSet(metafields: $m) { metafields { id } userErrors { field message } } }''',
                {'m': [{'ownerId': ln['live_id'], 'namespace': 'sportwear', 'key': 'counterpart', 'type': 'product_reference',
                        'value': ln['new_id']}]})['metafieldsSet']
        if errs(r):
            raise RuntimeError(json.dumps(errs(r)))
        log.append(ln)
    json.dump(log, open(P(work, 'live-links.json'), 'w'), ensure_ascii=False, indent=1)
    print(len(log), 'live products linked')


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd, work = sys.argv[1], os.path.abspath(sys.argv[2])
    os.makedirs(work, exist_ok=True)
    {'map': lambda: cmd_map(work, sys.argv[3], sys.argv[4]), 'fetch': lambda: cmd_fetch(work), 'plan': lambda: cmd_plan(work),
     'apply': lambda: cmd_apply(work), 'names': lambda: cmd_names(work),
     'activate': lambda: cmd_activate(work, set(sys.argv[3].split(',')) if len(sys.argv) > 3 else set()), 'check': lambda: cmd_check(work), 'live-links': lambda: cmd_live_links(work)}.get(
        cmd, lambda: sys.exit(__doc__))()


if __name__ == '__main__':
    main()
