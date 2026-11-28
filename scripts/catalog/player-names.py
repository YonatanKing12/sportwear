#!/usr/bin/env python3
"""Add the player's name to product titles that show only a number (owner's approval of 2026-11-28).

Steps (no secret in this file; the Admin API helper is passed on the command line):
  plan  <products.json> <decisions.json> <out_dir>
        products.json: export of the products (id, handle, title, tags, seo, player metafield, en/ar
        translations, media alts). decisions.json: {"decisions": {handle: {"player": slug, "evidence": [..]}}}.
        Writes plan.json: per product the new he title, en/ar titles, SEO title and meta_title en/ar (only
        where one is set), alt texts, and the player tags/metafield to add. Names come from
        catalog/classification.json (he/en/ar). Refuses a title another product already has.
  apply <out_dir> <gql.py> [--batch N]
        Aliased documents of N products: metafieldsSet + tagsAdd first, then productUpdate (title, seo),
        translationsRegister (en/ar title and meta_title, digest = sha256 of the new Hebrew), fileUpdate
        (alts). The productUpdate after metafieldsSet makes the storefront filters re-index the product.
        translationsRemove of en/ar meta_title left without a Hebrew SEO title. Writes applied.json.
  check <out_dir> <gql.py>
        Reads every product back and compares title, seo.title, tags, sportwear.player, en/ar translations
        (value and outdated flag) and alts with the plan.
Handles, prices, variants, status, publication and descriptions are never sent."""
import hashlib, json, os, re, subprocess, sys, tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
C = json.load(open(os.path.join(ROOT, 'catalog', 'classification.json')))


def sha(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def insert(text, name, num, marker, kids):
    """Put `name` right after the team: before '<kids> <marker> N' or '<marker> N'."""
    if not text or name in text:
        return text
    num_re = re.escape(num)
    pats = []
    if kids:
        pats.append(r'%s %s ?%s(?!\d)' % (re.escape(kids), re.escape(marker), num_re))
    pats.append(r'%s ?%s(?!\d)' % (re.escape(marker), num_re))
    for p in pats:
        m = re.search(p, text)
        if m:
            return text[:m.start()] + name + ' ' + text[m.start():]
    return None


def insert_bare(text, name, num, kids):
    """SEO titles write the number without 'מספר'/'رقم': '<team> [kids] N <colour>'."""
    if not text or name in text:
        return text
    for p in ([r'%s %s(?![\d/])' % (re.escape(kids), re.escape(num))] if kids else []) + [r'(?<=\s)%s(?![\d/])' % re.escape(num)]:
        m = re.search(p, text)
        if m:
            return text[:m.start()] + name + ' ' + text[m.start():]
    return None


def plan(products_path, decisions_path, out_dir):
    P = json.load(open(products_path))
    by = {p['handle']: p for p in P}
    D = json.load(open(decisions_path))['decisions']
    titles = {p['title']: p['handle'] for p in P}
    out, problems = {}, []
    for h, d in D.items():
        p = by[h]
        pl = C['players'][d['player']]
        m = re.search(r'מספר (\d+)', p['title'])
        if not m:
            problems.append((h, 'no "מספר N" in title')); continue
        num = m.group(1)
        en = {t['key']: t['value'] for t in p['en']}
        ar = {t['key']: t['value'] for t in p['ar']}
        new = {'he': insert(p['title'], pl['he'], num, 'מספר', 'לילדים')}
        if en.get('title'): new['en'] = insert(en['title'], pl['en'], num, '#', None)
        if ar.get('title'): new['ar'] = insert(ar['title'], pl['ar'], num, 'رقم', 'للأطفال')
        seo = {}
        if p['seo']['title']:
            v = p['seo']['title']
            seo['he'] = insert(v, pl['he'], num, 'מספר', 'לילדים') if 'מספר' in v else insert_bare(v, pl['he'], num, 'לילדים')
        # meta_title en/ar only where the Hebrew SEO title is set: with an empty source they are orphans
        if en.get('meta_title') and p['seo']['title']:
            seo['en'] = insert(en['meta_title'], pl['en'], num, '#', None)
        if ar.get('meta_title') and p['seo']['title']:
            v = ar['meta_title']
            seo['ar'] = insert(v, pl['ar'], num, 'رقم', 'للأطفال') if 'رقم' in v else insert_bare(v, pl['ar'], num, 'للأطفال')
        bad = [k for k, v in list(new.items()) + [('seo_' + k, v) for k, v in seo.items()] if v is None]
        if bad:
            problems.append((h, 'could not place the name in ' + ','.join(bad))); continue
        if new['he'] in titles and titles[new['he']] != h:
            problems.append((h, 'title would equal ' + titles[new['he']])); continue
        titles[new['he']] = h
        alts = []
        for md in p['media']['nodes']:
            a = md.get('alt') or ''
            if pl['he'] in a or not re.search(r'מספר %s(?!\d)' % re.escape(num), a):
                continue
            na = insert(a, pl['he'], num, 'מספר', 'לילדים')
            if na and na != a:
                alts.append({'id': md['id'], 'before': a, 'after': na})
        # Shopify keeps no SEO title equal to the product title (it reads back empty), and the storefront
        # then still shows an en/ar meta_title translation left without a source. Those are removed, so
        # /en and /ar fall back to the translated title, as the Hebrew page does.
        he_seo_after = seo.get('he', p['seo']['title'])
        seo_empty_after = not he_seo_after or he_seo_after == new['he']
        meta_remove = {}
        if seo_empty_after:
            for loc, tr in (('en', en), ('ar', ar)):
                seo.pop(loc, None)
                if tr.get('meta_title'): meta_remove[loc] = tr['meta_title']
        tagp = [t for t in p['tags'] if t.startswith('player:')]
        mf = json.loads(p['player']['value']) if p.get('player') else None
        out[h] = {
            'id': p['id'], 'player': d['player'], 'evidence': d['evidence'],
            'title': {'he': {'before': p['title'], 'after': new['he']},
                      'en': {'before': en.get('title'), 'after': new.get('en')},
                      'ar': {'before': ar.get('title'), 'after': new.get('ar')}},
            'seo_title': {k: {'before': {'he': p['seo']['title'], 'en': en.get('meta_title'), 'ar': ar.get('meta_title')}[k], 'after': v}
                          for k, v in seo.items() if v != {'he': p['seo']['title'], 'en': en.get('meta_title'), 'ar': ar.get('meta_title')}[k]},
            'seo_title_he_current': p['seo']['title'],
            'seo_description': p['seo']['description'],
            'tags_before_player': tagp, 'player_metafield_before': mf,
            'meta_title_remove': meta_remove,
            'tags_add': [] if tagp else ['player:' + d['player'], pl['he']] + [k for k in pl.get('keywords', []) if k not in p['tags']],
            'metafield_set': None if mf == [d['player']] else [d['player']],
            'alts': alts,
        }
    os.makedirs(out_dir, exist_ok=True)
    json.dump({'products': out, 'problems': problems}, open(os.path.join(out_dir, 'plan.json'), 'w'), ensure_ascii=False, indent=1)
    print(len(out), 'planned;', len(problems), 'problems')
    for x in problems: print('  ', x)


def gql(helper, query, variables=None):
    with tempfile.NamedTemporaryFile('w', suffix='.graphql', delete=False) as f:
        f.write(query); qf = f.name
    vf = None
    if variables is not None:
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as f:
            json.dump(variables, f); vf = f.name
    r = subprocess.run([sys.executable, helper, qf] + ([vf] if vf else []), capture_output=True, text=True)
    os.unlink(qf)
    if vf: os.unlink(vf)
    if r.returncode: raise SystemExit('helper failed: ' + r.stderr[-500:])
    return json.loads(r.stdout)


def doc_for(items):
    """One aliased mutation document for a few products; variables carry all values."""
    parts, var_defs, vars_ = [], [], {}
    for i, (h, x) in enumerate(items):
        pid = x['id'] if x['id'].startswith('gid://') else 'gid://shopify/Product/' + x['id']
        if x['metafield_set']:
            var_defs.append('$mf%d: [MetafieldsSetInput!]!' % i)
            vars_['mf%d' % i] = [{'ownerId': pid, 'namespace': 'sportwear', 'key': 'player', 'type': 'list.single_line_text_field', 'value': json.dumps(x['metafield_set'])}]
            parts.append('m%d: metafieldsSet(metafields: $mf%d) { userErrors { field message } }' % (i, i))
        if x['tags_add']:
            var_defs.append('$tg%d: [String!]!' % i); vars_['tg%d' % i] = x['tags_add']
            parts.append('t%d: tagsAdd(id: "%s", tags: $tg%d) { userErrors { field message } }' % (i, pid, i))
        pin = {'id': pid, 'title': x['title']['he']['after']}
        if 'he' in x['seo_title']:
            pin['seo'] = {'title': x['seo_title']['he']['after'], 'description': x['seo_description']}
        var_defs.append('$p%d: ProductUpdateInput!' % i); vars_['p%d' % i] = pin
        parts.append('u%d: productUpdate(product: $p%d) { product { id title } userErrors { field message } }' % (i, i))
        tr = []
        dig_t = sha(x['title']['he']['after'])
        for loc in ('en', 'ar'):
            if x['title'][loc]['after']:
                tr.append({'locale': loc, 'key': 'title', 'value': x['title'][loc]['after'], 'translatableContentDigest': dig_t})
            if loc in x['seo_title']:
                he_seo = x['seo_title']['he']['after'] if 'he' in x['seo_title'] else x['seo_title_he_current']
                tr.append({'locale': loc, 'key': 'meta_title', 'value': x['seo_title'][loc]['after'], 'translatableContentDigest': sha(he_seo)})
        if tr:
            var_defs.append('$tr%d: [TranslationInput!]!' % i); vars_['tr%d' % i] = tr
            parts.append('r%d: translationsRegister(resourceId: "%s", translations: $tr%d) { userErrors { field message } }' % (i, pid, i))
        if x.get('meta_title_remove'):
            var_defs.append('$rl%d: [String!]!' % i); vars_['rl%d' % i] = sorted(x['meta_title_remove'])
            parts.append('x%d: translationsRemove(resourceId: "%s", translationKeys: ["meta_title"], locales: $rl%d) { userErrors { field message } }' % (i, pid, i))
        if x['alts']:
            var_defs.append('$f%d: [FileUpdateInput!]!' % i)
            vars_['f%d' % i] = [{'id': a['id'], 'alt': a['after']} for a in x['alts']]
            parts.append('f%d: fileUpdate(files: $f%d) { userErrors { field message } }' % (i, i))
    q = 'mutation(%s) {\n  %s\n}' % (', '.join(var_defs), '\n  '.join(parts))
    return q, vars_


def apply(out_dir, helper, batch=8):
    plan_ = json.load(open(os.path.join(out_dir, 'plan.json')))['products']
    path = os.path.join(out_dir, 'applied.json')
    done = json.load(open(path)) if os.path.exists(path) else {}
    todo = [(h, x) for h, x in plan_.items() if h not in done]
    for k in range(0, len(todo), batch):
        items = todo[k:k + batch]
        q, v = doc_for(items)
        r = gql(helper, q, v)
        if 'errors' in r:
            print('errors', json.dumps(r['errors'])[:800]); json.dump(done, open(path, 'w'), indent=1); raise SystemExit(1)
        data = r['data']
        for i, (h, x) in enumerate(items):
            errs = {a: data[a]['userErrors'] for a in data if re.fullmatch(r'[a-z]+%d' % i, a) and data[a]['userErrors']}
            done[h] = {'ok': not errs, 'errors': errs}
            if errs: print(h, errs)
        json.dump(done, open(path, 'w'), indent=1)
        print(len(done), '/', len(plan_), r.get('extensions', {}).get('cost', {}).get('throttleStatus', {}).get('currentlyAvailable'), flush=True)


READ = '''query($ids: [ID!]!) { nodes(ids: $ids) { ... on Product { id handle title tags status
  seo { title description }
  player: metafield(namespace: "sportwear", key: "player") { value }
  translatableResource: id
  media(first: 20) { nodes { id alt } } } } }'''
TR = '''query($ids: [ID!]!) { translatableResourcesByIds(resourceIds: $ids, first: 50) { nodes { resourceId
  en: translations(locale: "en") { key value outdated } ar: translations(locale: "ar") { key value outdated } } } }'''


def check(out_dir, helper):
    plan_ = json.load(open(os.path.join(out_dir, 'plan.json')))['products']
    items = list(plan_.items()); bad = []
    gid = lambda x: x['id'] if x['id'].startswith('gid://') else 'gid://shopify/Product/' + x['id']
    for k in range(0, len(items), 40):
        chunk = items[k:k + 40]; ids = [gid(x) for _, x in chunk]
        nodes = {n['id']: n for n in gql(helper, READ, {'ids': ids})['data']['nodes']}
        trs = {n['resourceId']: n for n in gql(helper, TR, {'ids': ids})['data']['translatableResourcesByIds']['nodes']}
        for h, x in chunk:
            n = nodes[gid(x)]; t = trs[gid(x)]
            en = {a['key']: a for a in t['en']}; ar = {a['key']: a for a in t['ar']}
            e = []
            if n['title'] != x['title']['he']['after']: e.append('title')
            if n['handle'] != h: e.append('handle')
            if 'he' in x['seo_title'] and n['seo']['title'] != x['seo_title']['he']['after']: e.append('seo')
            if n['seo']['description'] != x['seo_description']: e.append('seo_description')
            if 'player:' + x['player'] not in n['tags']: e.append('tag')
            if not n['player'] or json.loads(n['player']['value']) != [x['player']]: e.append('metafield')
            for loc, d in (('en', en), ('ar', ar)):
                if x['title'][loc]['after'] and (d.get('title', {}).get('value') != x['title'][loc]['after'] or d['title']['outdated']): e.append(loc + '_title')
                if loc in x['seo_title'] and (d.get('meta_title', {}).get('value') != x['seo_title'][loc]['after'] or d['meta_title']['outdated']): e.append(loc + '_meta_title')
            for loc in x.get('meta_title_remove', {}):
                if loc == 'en' and 'meta_title' in en or loc == 'ar' and 'meta_title' in ar: e.append(loc + '_meta_title_left')
            if x['seo_title'].get('he') and x['seo_title']['he']['after'] == n['title'] and n['seo']['title'] is None: e = [y for y in e if y != 'seo']
            alts = {m['id']: m['alt'] for m in n['media']['nodes']}
            if any(alts.get(a['id']) != a['after'] for a in x['alts']): e.append('alts')
            if n['status'] != 'ACTIVE': e.append('status')
            if e: bad.append((h, e))
    print(len(items), 'checked;', len(bad), 'differ')
    for b in bad: print('  ', b)
    return bad


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[0] == 'plan': plan(a[1], a[2], a[3])
    elif a[0] == 'apply': apply(a[1], a[2], int(a[a.index('--batch') + 1]) if '--batch' in a else 8)
    elif a[0] == 'check': check(a[1], a[2])
    else: print(__doc__)
