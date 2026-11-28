#!/usr/bin/env python3
"""Send the product-SEO mutation documents through the Admin API, one by one, and keep the record current.

Usage (repo root; SW_ADMIN_DIR = directory holding token.json, never committed, never printed):
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py meta           # rest of meta_descriptions_xxl (shorts)
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py meta2-build    # find other adult products with S XL in the meta description
  SW_ADMIN_DIR=... python3 scripts/catalog/seo-send.py meta2          # send meta_descriptions_xxl_2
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


if __name__ == '__main__':
    c = sys.argv[1]
    if c == 'meta': run_meta('meta_descriptions_xxl', 'm')
    elif c == 'meta2-build': meta2_build()
    elif c == 'meta2': run_meta('meta_descriptions_xxl_2', 'n')
    elif c == 'desc': run_desc(int(sys.argv[2]) if len(sys.argv) > 2 else 10**6)
