#!/usr/bin/env python3
"""Send the product-SEO mutation documents through the Admin API, one by one, and keep the record current.

Usage (repo root; SW_ADMIN_DIR = directory holding token.json, never committed, never printed):
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py meta           # rest of meta_descriptions_xxl (shorts)
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py meta2-build    # find other adult products with S XL in the meta description
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py meta2          # send meta_descriptions_xxl_2
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py bodies-build  # adult bodies still saying S XL (descriptions_xxl_bodies plan)
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py bodies         # send descriptions_xxl_bodies
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py fix-outdated KEY   # re-register outdated en/ar translations of KEY (body_html|meta_description) against the store's digest
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py desc [N]       # job 1 descriptions from the first plan position not done (max N docs)
Stops on the first error or userError. Each translationsRegister without userErrors proves the digest
(sha256 of the Hebrew just written) matched. Touches only descriptionHtml / seo.description and their translations.
"""
import hashlib, json, os, re, subprocess, sys, time, urllib.request, urllib.error

REC = 'catalog/published/products-seo-2026-11-28.json'
PLAN = 'catalog/published/products-seo-2026-11-28-desc-plan.json'
URL = 'https://sfgzdp-1m.myshopify.com/admin/api/2025-10/graphql.json'
_tok = None


def gql(query, variables=None):
    global _tok
    if _tok is None:
        _tok = json.load(open(os.path.join(os.environ['SW_ADMIN_DIR'], 'token.json')))['access_token']
    for attempt in range(6):
        req = urllib.request.Request(URL, data=json.dumps({'query': query, 'variables': variables or {}}).encode(),
                                     headers={'Content-Type': 'application/json', 'X-Shopify-Access-Token': _tok})
        try:
            r = json.loads(urllib.request.urlopen(req, timeout=120).read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504) and attempt < 5:
                time.sleep(5 * (attempt + 1)); continue
            raise SystemExit(f'HTTP {e.code}')
        errs = r.get('errors') or []
        if any('THROTTLED' in json.dumps(e) for e in errs) and attempt < 5:
            time.sleep(8); continue
        ts = (r.get('extensions') or {}).get('cost', {}).get('throttleStatus', {})
        if ts and ts.get('currentlyAvailable', 1000) < 200:
            time.sleep(max(2, (400 - ts['currentlyAvailable']) / max(ts.get('restoreRate', 50), 1)))
        return r
    raise SystemExit('throttled too long')


def check(r, what):
    if r.get('errors'):
        raise SystemExit(f'{what}: errors {json.dumps(r["errors"], ensure_ascii=False)[:600]}')
    for k, v in (r.get('data') or {}).items():
        if isinstance(v, dict) and v.get('userErrors'):
            raise SystemExit(f'{what}: {k} userErrors {v["userErrors"]}')


def load():
    return json.load(open(REC))


def save(r):
    json.dump(r, open(REC, 'w'), ensure_ascii=False, indent=1)


def q(s):
    return json.dumps(s, ensure_ascii=False)


def digest(v):
    return hashlib.sha256(v.encode('utf-8')).hexdigest()


def meta_doc(items):
    parts = []
    for k, (gid, x) in enumerate(items):
        parts.append(f'u{k}:productUpdate(product:{{id:"{gid}",seo:{{{"title:"+q(x["seo_title"])+"," if x["seo_title"] else ""}description:{q(x["after"]["he"])}}}}}){{userErrors{{field message}}}}')
        t = ','.join(f'{{locale:"{l}",key:"meta_description",value:{q(x["after"][l])},translatableContentDigest:"{x["digest"]}"}}' for l in ('en', 'ar'))
        parts.append(f't{k}:translationsRegister(resourceId:"{gid}",translations:[{t}]){{userErrors{{field message}}}}')
    return 'mutation{' + ''.join(parts) + '}'


def run_meta(key, prefix, per=30):
    r = load(); m = r[key]
    todo = [g for g in m['order'] if g not in m['done']]
    n = 0
    while todo:
        chunk = todo[:per]; todo = todo[per:]
        res = gql(meta_doc([(g, m['plan'][g]) for g in chunk]))
        check(res, f'{prefix}{n}')
        r = load(); m = r[key]
        for g in chunk:
            m['done'][g] = m['plan'][g]['handle']
        n += 1
        m['documents'].append({'doc': f'{prefix}{len(m["documents"]) + 1:02d}', 'count': len(chunk), 'userErrors': 'none'})
        left = [g for g in m['order'] if g not in m['done']]
        txt = f'{len(m["done"])} of {len(m["order"])} done' + (f'. Resume at {left[0]} (position {m["order"].index(left[0])} of {key}.order).' if left else '. All done.')
        r['status']['job1_descriptions'][key] = txt
        save(r)
        print(prefix, n, txt, flush=True)


def meta2_build():
    sub = [(re.compile(r'S עד XL(?!X)'), 'S עד XXL'), (re.compile(r'S to XL(?!X)'), 'S to XXL'), (re.compile(r'S إلى XL(?!X)'), 'S إلى XXL')]
    r = load()
    skip = set(r['skipped']) | {'sw-jerseys-250037084'}
    done_ids = set(r['meta_descriptions_xxl']['order'])
    found, cur = {}, None
    while True:
        res = gql('query($c:String){products(first:100,after:$c,query:"status:active"){pageInfo{hasNextPage endCursor} nodes{id handle title tags seo{title description} '
                  ''
                  'tr:translations(locale:"en"){key value outdated} ar:translations(locale:"ar"){key value outdated}}}}', {'c': cur})
        check(res, 'meta2 query')
        d = res['data']['products']
        for p in d['nodes']:
            desc = (p['seo'] or {}).get('description') or ''
            if 'audience:adult' not in p['tags'] or p['id'] in done_ids or not re.search(r'S (עד|to|إلى) XL(?!X)', desc) or p['handle'] in skip:
                continue
            en = next((t['value'] for t in p['tr'] if t['key'] == 'meta_description'), None)
            ar = next((t['value'] for t in p['ar'] if t['key'] == 'meta_description'), None)
            def fix(s):
                for rx, to in sub: s = rx.sub(to, s)
                return s
            after = {'he': fix(desc), 'en': fix(en) if en else None, 'ar': fix(ar) if ar else None}
            found[p['id']] = {'handle': p['handle'], 'seo_title': (p['seo'] or {}).get('title'), 'before': {'he': desc, 'en': en, 'ar': ar},
                              'after': after, 'digest': digest(after['he'])}
        if not d['pageInfo']['hasNextPage']: break
        cur = d['pageInfo']['endCursor']
    bad = {g: x['handle'] for g, x in found.items() if not (x['after']['en'] and x['after']['ar']) or x['after']['he'] == x['before']['he']}
    ids = sorted(found, key=lambda g: int(g.rsplit('/', 1)[1]))
    r['meta_descriptions_xxl_2'] = {
        '_note': "Second group (2026-11-28): other adult products (tag audience:adult) whose seo.description still said S עד XL / S to XL / من S إلى XL in he/en/ar, e.g. jerseyxie football shirts. Found by the Admin API; only the size range is changed to XXL, the SEO title is passed back as it is (null = none set). translationsRegister meta_description en/ar with digest = sha256 of the new Hebrew in the same document. 'before' = values read from the store just before.",
        'plan': {g: found[g] for g in ids}, 'order': ids, 'done': {}, 'documents': [], 'without_translation_or_unchanged': bad}
    save(r)
    print(len(ids), 'to fix;', len(bad), 'problem rows', bad)


def run_desc(maxdocs=10**6, per=30):
    r = load(); D = r['descriptions_2']
    plan = json.load(open(PLAN)); P = plan['products']
    skip = set(r['skipped']) | {'sw-jerseys-250037084'}
    n = 0
    while n < maxdocs:
        todo = [h for h in plan['order'] if h not in D['done'] and h not in skip][:per]
        if not todo: print('descriptions: all done'); return
        parts = []
        for k, h in enumerate(todo):
            x = P[h]; gid = x['id']
            parts.append(f'u{k}:productUpdate(product:{{id:"{gid}",descriptionHtml:{q(x["body"]["he"])}}}){{userErrors{{field message}}}}')
            t = ','.join(f'{{locale:"{l}",key:"body_html",value:{q(x["body"][l])},translatableContentDigest:"{x["digest"]}"}}' for l in ('en', 'ar'))
            parts.append(f't{k}:translationsRegister(resourceId:"{gid}",translations:[{t}]){{userErrors{{field message}}}}')
        doc = 'mutation{' + ''.join(parts) + '}'
        if len(doc) > 60000:
            per = max(1, per - 5); continue
        res = gql(doc); check(res, f'desc doc {len(D["documents"]) + 1}')
        r = load(); D = r['descriptions_2']
        for h in todo:
            x = P[h]
            D['done'][h] = {'id': x['id'], 'handle': x['current_handle'], 'before': x['before'], 'after': x['body'], 'digest': x['digest']}
        D['documents'].append({'doc': f'd{len(D["documents"]) + 1:03d}', 'count': len(todo), 'userErrors': 'none'})
        left = [h for h in plan['order'] if h not in D['done'] and h not in skip]
        pos = plan['order'].index(left[0]) if left else None
        r['status']['job1_descriptions']['second_run'] = f'{len(D["done"])} of {len(plan["order"])} written (descriptions_2). ' + (f'Resume at plan order position {pos}: {left[0]} ({P[left[0]]["id"]}).' if left else 'All written.')
        save(r); n += 1
        print('desc doc', n, len(D['done']), 'done; next', left[0] if left else None, len(doc), flush=True)


SUBS = {'he': (re.compile(r'S עד XL(?!X)'), 'S עד XXL'), 'en': (re.compile(r'S to XL(?!X)'), 'S to XXL'), 'ar': (re.compile(r'S إلى XL(?!X)'), 'S إلى XXL')}


def bodies_build():
    r = load()
    skip = set(r['skipped']) | {'sw-jerseys-250037084'}
    found, cur = {}, None
    while True:
        res = gql('query($c:String){products(first:50,after:$c,query:"status:active"){pageInfo{hasNextPage endCursor} nodes{id handle tags descriptionHtml '
                  'en:translations(locale:"en"){key value} ar:translations(locale:"ar"){key value}}}}', {'c': cur})
        check(res, 'bodies query')
        d = res['data']['products']
        for p in d['nodes']:
            if 'audience:adult' not in p['tags'] or p['handle'] in skip or not SUBS['he'][0].search(p['descriptionHtml']):
                continue
            before = {'he': p['descriptionHtml']}
            for l in ('en', 'ar'):
                before[l] = next((t['value'] for t in p[l] if t['key'] == 'body_html'), None)
            if not before['en'] or not before['ar']:
                raise SystemExit('missing translation ' + p['handle'])
            after = {l: SUBS[l][0].sub(SUBS[l][1], before[l]) for l in before}
            assert all(after[l] != before[l] for l in after), p['handle']
            assert all(before[l].replace('XL', 'XXL') == after[l] for l in before), p['handle']
            found[p['id']] = {'handle': p['handle'], 'before': before, 'after': after, 'digest': digest(after['he'])}
        if not d['pageInfo']['hasNextPage']: break
        cur = d['pageInfo']['endCursor']
    ids = sorted(found, key=lambda g: int(g.rsplit('/', 1)[1]))
    r['descriptions_xxl_bodies'] = {
        '_note': "2026-11-28: active adult products (tag audience:adult, source:jerseyxie and source:nfl-cyq888) whose description body still said 'מידות S עד XL' / 'Sizes S to XL' / 'المقاسات من S إلى XL'. Only that size phrase changes to XXL in descriptionHtml and the en/ar body_html translations (checked: after == before with XL replaced by XXL, nothing else). productUpdate descriptionHtml + translationsRegister body_html en/ar with digest = sha256 of the new Hebrew, in the same document. 'before' = values read from the store just before.",
        'plan': {g: found[g] for g in ids}, 'order': ids, 'done': {}, 'documents': []}
    save(r)
    print(len(ids), 'to fix')


def run_bodies(per=30):
    r = load(); m = r['descriptions_xxl_bodies']
    n = 0
    while True:
        todo = [g for g in m['order'] if g not in m['done']][:per]
        if not todo: print('bodies: all done'); return
        parts = []
        for k, g in enumerate(todo):
            x = m['plan'][g]
            parts.append(f'u{k}:productUpdate(product:{{id:"{g}",descriptionHtml:{q(x["after"]["he"])}}}){{userErrors{{field message}}}}')
            t = ','.join(f'{{locale:"{l}",key:"body_html",value:{q(x["after"][l])},translatableContentDigest:"{x["digest"]}"}}' for l in ('en', 'ar'))
            parts.append(f't{k}:translationsRegister(resourceId:"{g}",translations:[{t}]){{userErrors{{field message}}}}')
        res = gql('mutation{' + ''.join(parts) + '}'); check(res, f'bodies doc {len(m["documents"]) + 1}')
        r = load(); m = r['descriptions_xxl_bodies']
        for g in todo: m['done'][g] = m['plan'][g]['handle']
        m['documents'].append({'doc': f'x{len(m["documents"]) + 1:02d}', 'count': len(todo), 'userErrors': 'none'})
        left = [g for g in m['order'] if g not in m['done']]
        r['status']['job1_descriptions']['descriptions_xxl_bodies'] = f'{len(m["done"])} of {len(m["order"])} done' + (f'. Resume at {left[0]}.' if left else '. All done.')
        save(r); n += 1
        print('bodies doc', n, len(m['done']), flush=True)


def fix_outdated(key):
    """Re-register outdated en/ar translations of KEY for every product the record wrote, against the store's digest,
    after checking the stored Hebrew equals the planned Hebrew."""
    r = load()
    exp = {}
    if key == 'body_html':
        for x in r['descriptions_2']['done'].values(): exp[x['id']] = x['after']
        for g, x in r['descriptions_xxl_bodies']['plan'].items(): exp[g] = x['after']
    else:
        for k in ('meta_descriptions_xxl', 'meta_descriptions_xxl_2'):
            for g, x in r[k]['plan'].items(): exp[g] = x['after']
    ids, bad = list(exp), []
    for i in range(0, len(ids), 50):
        res = gql('query($i:[ID!]!){nodes(ids:$i){... on Product{id handle en:translations(locale:"en"){key outdated} ar:translations(locale:"ar"){key outdated}}}}', {'i': ids[i:i + 50]})
        check(res, 'outdated scan')
        for n in res['data']['nodes']:
            for l in ('en', 'ar'):
                t = next((x for x in n[l] if x['key'] == key), None)
                if not t or t['outdated']: bad.append((n['id'], n['handle'], l))
    print(len(bad), 'outdated or missing')
    for i in range(0, len(bad), 20):
        parts = []
        for k, (gid, h, l) in enumerate(bad[i:i + 20]):
            res = gql('query($i:ID!){translatableResource(resourceId:$i){translatableContent{key value digest}}}', {'i': gid})['data']['translatableResource']['translatableContent']
            c = next(x for x in res if x['key'] == key)
            if c['value'].strip() != exp[gid]['he'].strip(): raise SystemExit('Hebrew differs from plan: ' + h)
            parts.append(f't{k}:translationsRegister(resourceId:"{gid}",translations:[{{locale:"{l}",key:"{key}",value:{q(exp[gid][l])},translatableContentDigest:"{c["digest"]}"}}]){{userErrors{{field message}}}}')
        check(gql('mutation{' + ''.join(parts) + '}'), 'fix')
    return len(bad)


if __name__ == '__main__':
    c = sys.argv[1]
    if c == 'meta': run_meta('meta_descriptions_xxl', 'm')
    elif c == 'meta2-build': meta2_build()
    elif c == 'meta2': run_meta('meta_descriptions_xxl_2', 'n')
    elif c == 'bodies-build': bodies_build()
    elif c == 'bodies': run_bodies()
    elif c == 'fix-outdated': fix_outdated(sys.argv[2])
    elif c == 'desc': run_desc(int(sys.argv[2]) if len(sys.argv) > 2 else 10**6)
