#!/usr/bin/env python3
"""Measures the storefront search against catalog/search/queries.json.

Every query runs on / (he), /en and /ar, in two modes:
  suggest  what the header field shows (sections/predictive-search.liquid): on /en the Predictive
           Search API with the theme's parameters (tags included); on / and /ar, where that API answers 417 ("Unsupported buyer locale"), the
           storefront search rendered by sections/predictive-search.liquid, as assets/predictive-search.js does
  full     the search page, /search?q=…&type=product&options[prefix]=last (sections/main-search.liquid)

It reads only the public storefront (with a browser User-Agent) and product tags from /products/<handle>.js.
It never writes to Shopify.

Usage:
  python3 scripts/search/measure.py --out <result.json> [--base https://sportwear.co.il] [--only id,id]
  python3 scripts/search/measure.py --compare before.json after.json
"""
import argparse, concurrent.futures as cf, json, os, re, sys, time, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
LOCALES = {'he': '', 'en': '/en', 'ar': '/ar'}
MODES = ('suggest', 'full')
PRODUCT_RE = re.compile(r'href="(?:/(?:en|ar))?/products/([^"?#/]+)')
CATEGORY_RE = re.compile(r'href="(?:/(?:en|ar))?/collections/([^"?#/]+)[^"]*"[^>]*data-search-category')
COLLECTION_RE = re.compile(r'class="chip predictive-search__option predictive-search__chip" href="(?:/(?:en|ar))?/collections/([^"?#/]+)')


def get(url, accept='text/html', tries=6):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': accept, 'Accept-Language': 'he,en;q=0.8'})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt < tries - 1:
                time.sleep(3 + attempt * 5)
                continue
            return e.code, e.read().decode('utf-8', 'replace')
        except Exception:  # network hiccup
            if attempt == tries - 1:
                raise
            time.sleep(3)


def ordered_unique(items):
    seen, out = set(), []
    for i in items:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def run_one(base, locale, mode, q):
    prefix = LOCALES[locale]
    enc = urllib.parse.quote(q)
    if mode == 'suggest' and locale == 'en':
        params = {
            'q': q,
            'resources[type]': 'product,collection,query',
            'resources[limit]': '6',
            'resources[limit_scope]': 'each',
            'resources[options][fields]': 'title,product_type,variants.title,vendor,tag',
            'resources[options][prefix]': 'last',
            'resources[options][unavailable_products]': 'last',
            'section_id': 'predictive-search',
        }
        url = f'{base}{prefix}/search/suggest?{urllib.parse.urlencode(params)}'
    elif mode == 'suggest':
        url = f'{base}{prefix}/search?q={enc}&type=product&options%5Bprefix%5D=last&options%5Bunavailable_products%5D=last&section_id=predictive-search'
    else:
        url = f'{base}{prefix}/search?q={enc}&type=product&options%5Bprefix%5D=last&section_id=main-search'
    status, body = get(url)
    if status != 200:
        return {'status': status, 'products': [], 'collections': [], 'count': None}
    products = ordered_unique(PRODUCT_RE.findall(body))
    collections = ordered_unique(COLLECTION_RE.findall(body) if mode == 'suggest' else CATEGORY_RE.findall(body))
    count = None
    if mode == 'full':
        m = re.search(r'class="search-header__count"[^>]*>([^<]*)<', body)
        digits = re.findall(r'\d+', m.group(1)) if m else []
        count = int(digits[0]) if digits else len(products)
    else:
        count = len(products)
    return {
        'status': status,
        'inexact': 'data-search-inexact' in body,
        'products': products[:12],
        'collections': collections,
        'count': count,
    }


class Tags:
    """Product tags and type from the storefront's /products.json (every product on the Online Store),
    with /products/<handle>.js for anything missing."""

    def __init__(self, base):
        self.base, self.cache = base, {}
        page = 1
        while True:
            status, body = get(f'{base}/products.json?limit=250&page={page}', 'application/json')
            items = json.loads(body).get('products', []) if status == 200 else []
            for p in items:
                self.cache[p['handle']] = set(p.get('tags', [])) | {f"type:{p.get('product_type', '')}"}
            if len(items) < 250:
                break
            page += 1

    def fetch(self, handle):
        if handle in self.cache:
            return self.cache[handle]
        status, body = get(f'{self.base}/products/{handle}.js', 'application/json')
        if status == 200:
            p = json.loads(body)
            info = set(p.get('tags', [])) | {f"type:{p.get('type', '')}"}
        else:
            info = set()
        self.cache[handle] = info
        return info

    def available(self, expect):
        return sum(1 for tags in self.cache.values() if relevant(tags, expect))


def relevant(tags, expect):
    return any(all(t in tags for t in clause) for clause in expect)


def score(query, run, tags):
    expect = query['expect']
    top = run['products']
    if not expect:
        # Nothing to find: right when there are no results, or when the page says the results shown
        # are only the closest ones (snippets/search-signals.liquid).
        ok = (run['count'] or 0) == 0 or run.get('inexact', False)
        return {'hit1': ok, 'hit5': ok, 'p5': 1.0 if ok else 0.0, 'noise_first': not ok}
    rel = [relevant(tags.fetch(h), expect) for h in top[:5]]
    first = rel[0] if rel else False
    return {
        'hit1': bool(first),
        'hit5': any(rel),
        'p5': round(sum(rel) / max(1, min(5, tags.available(expect))), 2),
        'noise_first': bool(top) and not first,
    }


def summarize(results, queries):
    out = {}
    for locale in LOCALES:
        for mode in MODES:
            rows = [r for r in results if r['locale'] == locale and r['mode'] == mode]
            stocked = [r for r in rows if queries[r['id']]['expect']]
            empty = [r for r in rows if not queries[r['id']]['expect']]
            n = len(stocked) or 1
            out[f'{locale}/{mode}'] = {
                'queries': len(rows),
                'hit@1': round(sum(r['score']['hit1'] for r in stocked) / n, 3),
                'hit@5': round(sum(r['score']['hit5'] for r in stocked) / n, 3),
                'p@5': round(sum(r['score']['p5'] for r in stocked) / n, 3),
                'zero_results': sum(1 for r in stocked if not r['products']),
                'not_stocked_clean': f"{sum(r['score']['hit1'] for r in empty)}/{len(empty)}",
                'errors': sum(1 for r in rows if r['status'] != 200),
                'collection_first': sum(
                    1
                    for r in stocked
                    if queries[r['id']].get('collection') and r['collections'][:1] == [queries[r['id']]['collection']]
                ),
                'collection_expected': sum(1 for r in stocked if queries[r['id']].get('collection')),
            }
    return out


def consistency(results, queries):
    """Per concept, over every spelling and language of the full search: how many runs put a relevant
    product first, and the Jaccard overlap of their top 5 with the reference run (the concept's first
    query on /). Big concepts (LeBron: 50 jerseys) can be all relevant and still overlap little."""
    by_concept = {}
    for r in results:
        if r['mode'] != 'full':
            continue
        by_concept.setdefault(queries[r['id']]['concept'], []).append(r)
    out = {}
    for concept, rows in by_concept.items():
        if not queries[rows[0]['id']]['expect']:
            continue
        ref = next((r for r in rows if r['locale'] == 'he'), rows[0])
        a = set(ref['products'][:5])
        vals = []
        for r in rows:
            if r is ref:
                continue
            b = set(r['products'][:5])
            vals.append(len(a & b) / len(a | b) if a | b else 1.0)
        out[concept] = {
            'same_top5_jaccard': round(sum(vals) / len(vals), 2) if vals else 1.0,
            'relevant_first': f"{sum(r['score']['hit1'] for r in rows)}/{len(rows)}",
        }
    return out


def measure(base, only):
    doc = json.load(open(os.path.join(ROOT, 'catalog/search/queries.json'), encoding='utf-8'))
    queries = {q['id']: q for q in doc['queries'] if not only or q['id'] in only}
    jobs = [(qid, loc, mode) for qid in queries for loc in LOCALES for mode in MODES]
    results = []
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(run_one, base, loc, mode, queries[qid]['q']): (qid, loc, mode) for qid, loc, mode in jobs}
        for f in cf.as_completed(futs):
            qid, loc, mode = futs[f]
            results.append({'id': qid, 'q': queries[qid]['q'], 'locale': loc, 'mode': mode, **f.result()})
    tags = Tags(base)
    handles = {h for r in results for h in r['products'][:5]}
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(tags.fetch, handles))
    order = {qid: i for i, qid in enumerate(queries)}
    results.sort(key=lambda r: (order[r['id']], list(LOCALES).index(r['locale']), r['mode']))
    for r in results:
        r['score'] = score(queries[r['id']], r, tags)
    return {
        'measured_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'base': base,
        'queries': len(queries),
        'summary': summarize(results, queries),
        'consistency': consistency(results, queries),
        'results': results,
    }, queries


def misses(result, queries, limit=40):
    rows = []
    for r in result['results']:
        if r['mode'] != 'suggest':
            continue
        s = r['score']
        if not s['hit1']:
            rows.append((r['id'], r['locale'], r['q'], r['count'], r['products'][:3]))
    return rows[:limit]


def compare(before, after):
    print(f"{'locale/mode':14} {'hit@1':>15} {'hit@5':>15} {'p@5':>15} {'zero':>9} {'not stocked':>13}")
    for k in after['summary']:
        b, a = before['summary'][k], after['summary'][k]
        print(
            f"{k:14} {b['hit@1']:>6.2f} → {a['hit@1']:<6.2f} {b['hit@5']:>6.2f} → {a['hit@5']:<6.2f} {b['p@5']:>6.2f} → {a['p@5']:<6.2f}"
            f" {b['zero_results']:>3} → {a['zero_results']:<3} {b['not_stocked_clean']:>5} → {a['not_stocked_clean']:<5}"
        )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default='https://sportwear.co.il')
    ap.add_argument('--out')
    ap.add_argument('--only')
    ap.add_argument('--compare', nargs=2)
    args = ap.parse_args()
    if args.compare:
        compare(*(json.load(open(p, encoding='utf-8')) for p in args.compare))
        return
    result, queries = measure(args.base.rstrip('/'), set(args.only.split(',')) if args.only else None)
    if args.out:
        json.dump(result, open(args.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    for k, v in result['summary'].items():
        print(k, json.dumps(v, ensure_ascii=False))
    print('consistency', json.dumps(result['consistency'], ensure_ascii=False))
    for row in misses(result, queries):
        print('MISS', *row)


if __name__ == '__main__':
    sys.exit(main())
