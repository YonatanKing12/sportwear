#!/usr/bin/env python3
"""Plans and adds the search-keyword tags (catalog/search/aliases.json on top of catalog/classification.json).

For every ACTIVE product it collects the plain keyword tags its team:, player:, league:, audience: and
style: tags and its product type call for, plus the star names of its team (football only), and adds
the ones that bring a word its tags and Hebrew title don't already have. It compares tags the way Shopify does (same handle = same tag) and only
ever adds: no tag is removed, and titles, prices, stock and status are not touched.

Usage:
  python3 scripts/search/keyword-tags.py --gql <gql.py> --plan plan.json            # export + plan, no writes
  python3 scripts/search/keyword-tags.py --gql <gql.py> --plan plan.json --apply    # then tagsAdd, 25 per request

<gql.py> posts a GraphQL file to the Admin API (token outside the repo) and prints the JSON answer.
"""
import argparse, json, os, re, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHOP = 'sfgzdp-1m.myshopify.com'


def tag_key(tag):
    t = re.sub(r"['\"’`]", '', tag.lower())
    t = re.sub(r'[^\w]+', '-', t, flags=re.UNICODE).replace('_', '-')
    return t.strip('-')


def tokens(text):
    return re.findall(r'\w+', text.lower(), flags=re.UNICODE)


def gql(helper, query, variables=None):
    with tempfile.TemporaryDirectory() as tmp:
        qf, vf = os.path.join(tmp, 'q.graphql'), os.path.join(tmp, 'v.json')
        open(qf, 'w').write(query)
        json.dump(variables or {}, open(vf, 'w'))
        out = json.loads(subprocess.check_output(['python3', helper, qf, vf]))
    if out.get('errors'):
        raise SystemExit(f"GraphQL errors: {json.dumps(out['errors'])[:500]}")
    return out['data']


def export(helper):
    q = '''query($c:String){ products(first:250, after:$c, query:"status:active"){ pageInfo{hasNextPage endCursor}
      nodes{ id handle title productType status tags } } }'''
    out, cursor = [], None
    while True:
        page = gql(helper, q, {'c': cursor})['products']
        out += page['nodes']
        if not page['pageInfo']['hasNextPage']:
            return out
        cursor = page['pageInfo']['endCursor']


def values(tags, prefix):
    return [t[len(prefix) + 1:] for t in tags if t.startswith(prefix + ':')]


def wanted(product, C, A):
    tags = product['tags']
    want = []
    for slug in values(tags, 'team'):
        want += C['teams'].get(slug, {}).get('keywords', []) + A['teams'].get(slug, [])
        if 'sport:football' in tags:
            for star in A['star_teams'].values():
                if slug in star['teams']:
                    want += star['keywords']
    for slug in values(tags, 'player'):
        entry = C['players'].get(slug, {})
        want += entry.get('keywords', []) + ([entry['he']] if entry.get('he') else []) + A['players'].get(slug, [])
    for slug in values(tags, 'league'):
        want += C['leagues'].get(slug, {}).get('keywords', [])
    for a in values(tags, 'audience'):
        want += C['audiences'].get(a, {}).get('keywords', []) + A['audiences'].get(a, [])
    for s in values(tags, 'style'):
        want += C['styles'].get(s, {}).get('keywords', [])
    want += C['product_types'].get(product['productType'], {}).get('keywords', [])
    want += A['product_types'].get(product['productType'], [])
    # Add a keyword only when it brings a word the product's tags and Hebrew title don't have yet:
    # search matches single words, so "deni" adds nothing next to the tag "deni avdija".
    have = {tag_key(t) for t in tags}
    words = set(tokens(product['title'])).union(*(tokens(t) for t in tags if ':' not in t))
    add = []
    for w in want:
        k, ws = tag_key(w), tokens(w)
        if k and k not in have and not set(ws) <= words:
            have.add(k)
            words |= set(ws)
            add.append(w)
    return add


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--gql', required=True)
    ap.add_argument('--plan', required=True)
    ap.add_argument('--apply', action='store_true')
    args = ap.parse_args()

    shop = gql(args.gql, '{ shop { myshopifyDomain } }')['shop']['myshopifyDomain']
    if shop != SHOP:
        raise SystemExit(f'Wrong store: {shop}')
    C = json.load(open(os.path.join(ROOT, 'catalog/classification.json'), encoding='utf-8'))
    A = json.load(open(os.path.join(ROOT, 'catalog/search/aliases.json'), encoding='utf-8'))
    products = export(args.gql)
    changes = [{'id': p['id'], 'handle': p['handle'], 'add': a} for p in products if (a := wanted(p, C, A))]
    plan = {
        'products': len(products),
        'to_change': len(changes),
        'tags_to_add': sum(len(c['add']) for c in changes),
        'changes': changes,
    }
    json.dump(plan, open(args.plan, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"{plan['products']} active products, {plan['to_change']} to change, +{plan['tags_to_add']} tags")
    if not args.apply:
        return

    errors = []
    for i in range(0, len(changes), 25):
        batch = changes[i:i + 25]
        fields = ' '.join(
            f'p{j}: tagsAdd(id: {json.dumps(c["id"])}, tags: {json.dumps(c["add"], ensure_ascii=False)}) {{ userErrors {{ field message }} }}'
            for j, c in enumerate(batch)
        )
        data = gql(args.gql, f'mutation {{ {fields} }}')
        for j, c in enumerate(batch):
            errs = data[f'p{j}']['userErrors']
            if errs:
                errors.append({'handle': c['handle'], 'errors': errs})
        print(f'  {min(i + 25, len(changes))}/{len(changes)}', file=sys.stderr)
    print(f'user errors: {len(errors)}')
    if errors:
        print(json.dumps(errors, ensure_ascii=False)[:2000])


if __name__ == '__main__':
    main()
