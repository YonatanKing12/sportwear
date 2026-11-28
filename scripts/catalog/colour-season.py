"""Colour and season data for the storefront filters, derived only from product text.

Usage: python3 scripts/catalog/colour-season.py <command> <work_dir>

  fetch   Saves every product (title, tags, description, status, the English title, sportwear.season,
          shopify.color-pattern) to <work>/products.json, and the colour metaobjects to <work>/colours.json.
  plan    Writes <work>/plan.json:
          - colour: products with no shopify.color-pattern whose Hebrew title (or, failing that, the English
            title's colour clause) names one or two colours. Main colour first, then a secondary one only when
            the text names it ("שחור וזהב", "אדום עם פסים לבנים"). Never from images, never guessed: a title
            with no colour word, or with "שילוב צבעים" (multicolour) and no colour, gets none.
          - season: sportwear.season from the Hebrew title or the season: tag. Values: "26/27", "25/26",
            "24/25" (football seasons), a single year as written ("2026", "2025", "2024"), "older" for 2016 to
            2023, and "retro" for products with style:retro / "רטרו" in the title or a season before 2016
            (the style rule of catalog/classification.json).
          Products already holding a value are left alone unless the value differs from the derivation (listed
          as conflicts, never overwritten).
  apply   Sends <work>/plan.json with metafieldsSet (25 per call, 8 calls per request). Writes <work>/applied.json.
  reindex Adds and removes the temporary tag sw-reindex on every ACTIVE product that was changed (with ALL=1:
          on every ACTIVE product in the store, read fresh), so the storefront filters see the new values
          (catalog/README.md, "מסננים באתר").

The Admin API goes through a helper that holds the token outside the repo: set SW_GQL to its path
(gql.py <file.graphql> [vars.json], prints the JSON). No secret is read or written here. Touches nothing but
the two metafields (and the temporary tag): no title, price, stock, status or publication.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

GQL = os.environ.get('SW_GQL')

# Hebrew colour words -> handle of the shopify--color-pattern metaobject. Two-word shades first.
HE_SHADES = [
    ('כחול כהה', 'dark-blue'), ('כחול רויאל', 'royal-blue'), ('כחול נייבי', 'navy'), ('כחול בהיר', 'light-blue'),
    ('ירוק כהה', 'green'), ('ירוק זית', 'olive'), ('ירוק בהיר', 'light-green'), ('ירוק ניאון', 'neon-green'),
    ('ירוק זוהר', 'neon-green'), ('ורוד כהה', 'dark-pink'), ('אפור כהה', 'dark-grey'),
]
HE_WORDS = {
    'לבן': 'white', 'שחור': 'black', 'אדום': 'red', 'כחול': 'blue', 'תכלת': 'light-blue', 'נייבי': 'navy',
    'ירוק': 'green', 'צהוב': 'yellow', 'זהב': 'gold', 'זהוב': 'gold', 'כתום': 'orange', 'סגול': 'purple',
    'ורוד': 'pink', 'אפור': 'grey', 'חום': 'brown', 'בורדו': 'burgundy', 'בז׳': 'beige', 'קרם': 'cream',
    'טורקיז': 'turquoise', 'שמנת': 'cream', 'כסוף': 'silver', 'כסף': 'silver', 'זית': 'olive',
}
# Inflections: masculine/feminine, singular/plural; prefixes ו (and), ב (in), ה (the), ש (that).
SUFFIXES = ('', 'ה', 'ים', 'ות')
PREFIXES = ('', 'ו', 'ב', 'ה', 'וב', 'וה')
NO_COLOUR = ('שילוב צבעים',)

EN_COLOURS = {
    'White': 'white', 'Black': 'black', 'Blue': 'blue', 'Dark Blue': 'dark-blue', 'Light Blue': 'light-blue',
    'Powder Blue': 'powder-blue', 'Royal Blue': 'royal-blue', 'Aqua': 'aqua', 'Turquoise': 'turquoise',
    'Navy': 'navy', 'Purple': 'purple', 'Red': 'red', 'Burgundy': 'burgundy', 'Green': 'green',
    'Light Green': 'light-green', 'Midnight Green': 'midnight-green', 'Neon Green': 'neon-green',
    'Dark Teal Green': 'dark-teal-green', 'Yellow': 'yellow', 'Gold': 'gold', 'Beige': 'beige', 'Cream': 'cream',
    'Orange': 'orange', 'Grey': 'grey', 'Dark Grey': 'dark-grey', 'Pink': 'pink', 'Dark Pink': 'dark-pink',
    'Brown': 'brown', 'Olive': 'olive', 'Silver': 'silver',
}


def _word_index(token):
    """The colour handle of one Hebrew token ("ושחורים" -> black), or None."""
    token = token.strip('״"\'.,:;()')
    for pre in PREFIXES:
        if not token.startswith(pre):
            continue
        stem = token[len(pre):]
        for suf in SUFFIXES:
            if not stem.endswith(suf):
                continue
            base = stem[:len(stem) - len(suf)] if suf else stem
            if base in HE_WORDS:
                return HE_WORDS[base]
    return None


def _colours_in(text):
    t = ' ' + re.sub(r'[/,–()־]', ' ', text) + ' '
    found = []
    for phrase, handle in HE_SHADES:
        for m in re.finditer(r'(?<=[\sו])' + re.escape(phrase) + r'(?=[\sוה])', t):
            found.append((m.start(), handle, m.end()))
    taken = [(s, e) for s, _, e in found]
    for m in re.finditer(r'\S+', t):
        if any(s <= m.start() < e for s, e in taken):
            continue
        h = _word_index(m.group())
        if h:
            found.append((m.start(), h, m.end()))
    out = []
    for _, h, _ in sorted(found):
        if h not in out:
            out.append(h)
    return out


# Words a title detail may start with before its colours ("| רטרו שחור", "| הדפס אדום ושחור", "| פסים צהובים
# ושחורים"). Any other first word ("| כיתוב זהוב", "| תג תחתון שחור") means the colour belongs to a detail.
LEAD_WORDS = ('רטרו', 'הדפס', 'פסים', 'פס')


def _main_colours(segment):
    """Colours of one title segment. After "עם" (with) only stripes count ("אדום עם פסים לבנים"), not trim,
    logos or lettering ("לבן עם עיטור זהוב" is white)."""
    main, _, extra = segment.partition(' עם ')
    cols = _colours_in(main)
    if not cols:
        return _colours_in(extra)  # "חולצת כדורגל עם הדפס מריה שחור": the colour of the shirt itself
    if extra and extra.split()[0] in ('פסים', 'פס'):
        cols += [c for c in _colours_in(extra) if c not in cols]
    return cols


def he_colours(title):
    """Colours named in a Hebrew title, in order of appearance (main colour first).

    The part before " | " describes the product ("שחור וזהב", "ורודה עם עיטורים שחורים"). A detail after " | "
    counts only when the part before it names no colour and the detail starts with a colour, or with one of
    LEAD_WORDS and then a colour ("| רטרו לבן", "| פסים צהובים ושחורים").
    """
    title = title.replace('שילוב צבעים', ' ')
    segments = title.split(' | ')
    cols = _main_colours(segments[0])
    if cols:
        return cols
    for seg in segments[1:]:
        words = seg.split()
        while words and words[0] in LEAD_WORDS:
            words = words[1:]
        if words and (_word_index(words[0]) or any(' '.join(words).startswith(p) for p, _ in HE_SHADES)):
            return _main_colours(' '.join(words))
    return []


DESC_RE = re.compile(r'בצבע(?:ים)?\s+((?:\S+\s*){1,4})')


def desc_colours(description_html):
    """Colours the description names with "בצבע X" / "בצבעים X וY" (the words right after it), else none."""
    text = re.sub(r'<[^>]+>', ' ', description_html or '')
    for m in DESC_RE.finditer(text):
        words, cols = m.group(1).split(), []
        i = 0
        while i < len(words):
            pair = ' '.join(words[i:i + 2]).strip('.,;:')
            shade = next((h for p, h in HE_SHADES if pair == p or pair == 'ו' + p), None)
            if shade:
                cols.append(shade)
                i += 2
                continue
            h = _word_index(words[i])
            if not h:
                break
            cols.append(h)
            i += 1
        if cols:
            return list(dict.fromkeys(cols))
    return []


def en_colours(en_title):
    """Colours in the English title's colour clause ("... – Black and Gold / Black, Retro")."""
    t = (en_title or '').split(' | ')[0]
    parts = t.split(' – ', 1)
    if len(parts) < 2:
        return []
    names = sorted(EN_COLOURS, key=len, reverse=True)
    clause = parts[1]
    out = []
    for piece in re.split(r',|/| and | with ', clause):
        piece = piece.strip()
        if piece in EN_COLOURS and EN_COLOURS[piece] not in out:
            out.append(EN_COLOURS[piece])
    return out


SEASON_RE = re.compile(r'(?<![\d#])(\d{4}/\d{2,4}|\d{2}/\d{2}|(?:19|20)\d{2})(?![\d/])')


def start_year(token):
    """The calendar year a season or year token starts in ("26/27" -> 2026, "97/98" -> 1997, "1998" -> 1998)."""
    first = token.split('/')[0]
    y = int(first)
    if len(first) == 2:
        y += 2000 if y < 50 else 1900
    return y


def season(p):
    """(value, reason) for sportwear.season, or (None, reason)."""
    title = p['title'].split(' | ')[0]
    tags = p['tags']
    retro = 'style:retro' in tags or 'רטרו' in p['title']
    tokens = SEASON_RE.findall(title)
    tag_seasons = [t[len('season:'):] for t in tags if t.startswith('season:')]
    if len(set(tokens)) > 1:
        return None, 'several seasons in the title: ' + ', '.join(tokens)
    token = tokens[0] if tokens else None
    if token is None and len(tag_seasons) == 1:
        a, b = tag_seasons[0].split('-')
        token = f'{a[2:]}/{b[-2:]}'
    if retro:
        return 'retro', 'retro style'
    if token is None:
        return None, 'no season or year in the title or tags'
    y = start_year(token)
    if y < 2016:
        return 'retro', f'season {token} is before 2016'
    if '/' in token:
        a, b = token.split('/')
        token = f'{a[-2:]}/{b[-2:]}'
        return (token if y >= 2024 else 'older'), f'season {token}'
    return (token if y >= 2024 else 'older'), f'year {token}'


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
        raise RuntimeError(out.stderr[-500:] or 'still failing after 20 tries')
    finally:
        os.unlink(q.name)
        os.unlink(v.name)


FETCH = '''query($after: String) { products(first: 50, after: $after) { pageInfo { hasNextPage endCursor } nodes {
  id handle title status productType tags descriptionHtml
  season: metafield(namespace: "sportwear", key: "season") { value }
  styles: metafield(namespace: "sportwear", key: "styles") { value }
  color: metafield(namespace: "shopify", key: "color-pattern") { value }
  en: translations(locale: "en") { key value }
} } }'''

COLOURS = '''{ metaobjects(type: "shopify--color-pattern", first: 100) { nodes { id handle displayName
  fields { key value } } } }'''


def fetch(work):
    out, after = [], None
    while True:
        d = gql(FETCH, {'after': after})['products']
        for n in d['nodes']:
            for k in ('season', 'styles', 'color'):
                n[k] = (n[k] or {}).get('value')
            n['en_title'] = next((t['value'] for t in n.pop('en') if t['key'] == 'title'), None)
            out.append(n)
        if not d['pageInfo']['hasNextPage']:
            break
        after = d['pageInfo']['endCursor']
    json.dump(out, open(os.path.join(work, 'products.json'), 'w'), ensure_ascii=False)
    json.dump(gql(COLOURS)['metaobjects']['nodes'], open(os.path.join(work, 'colours.json'), 'w'), ensure_ascii=False)
    print(f'{len(out)} products', file=sys.stderr)


def plan(work):
    products = json.load(open(os.path.join(work, 'products.json')))
    colours = {n['handle']: n['id'] for n in json.load(open(os.path.join(work, 'colours.json')))}
    out = {'colour': [], 'season': [], 'no_colour': [], 'no_season': [], 'season_conflicts': [],
           'colour_missing_entry': []}
    for p in products:
        if p['status'] not in ('ACTIVE', 'DRAFT') or p['handle'].startswith('demo') or 'sw-personalization' in p['tags']:
            continue
        if p['productType'] not in ('Football Jersey', 'Football Kit', 'Basketball Jersey', 'Basketball Shorts',
                                    'NFL Jersey', 'Hoodie'):
            continue
        row = {'id': p['id'], 'handle': p['handle'], 'status': p['status'], 'title': p['title']}
        if not p['color']:
            cols, src = he_colours(p['title']), 'he_title'
            if not cols:
                cols, src = desc_colours(p['descriptionHtml']), 'he_description'
            if not cols:
                cols, src = en_colours(p['en_title']), 'en_title'
            cols = cols[:2]
            if cols and all(c in colours for c in cols):
                out['colour'].append({**row, 'colours': cols, 'source': src,
                                      'value': [colours[c] for c in cols]})
            elif cols:
                out['colour_missing_entry'].append({**row, 'colours': cols})
            else:
                out['no_colour'].append(row)
        value, why = season(p)
        if value is None:
            out['no_season'].append({**row, 'why': why})
        elif p['season'] and p['season'] != value:
            if p['season'] in ('26/27', '2026') and value == p['season']:
                pass
            out['season_conflicts'].append({**row, 'current': p['season'], 'derived': value, 'why': why})
        elif p['season'] != value:
            out['season'].append({**row, 'value': value, 'why': why})
    json.dump(out, open(os.path.join(work, 'plan.json'), 'w'), ensure_ascii=False, indent=1)
    print({k: len(v) for k, v in out.items()})


def aliased(groups, per_request=8):
    done, errors = 0, []
    for i in range(0, len(groups), per_request):
        chunk = groups[i:i + per_request]
        head = ', '.join(f'$m{j}: [MetafieldsSetInput!]!' for j in range(len(chunk)))
        body = '\n'.join(f'm{j}: metafieldsSet(metafields: $m{j}) {{ metafields {{ id }} userErrors {{ field message code }} }}'
                         for j in range(len(chunk)))
        data = gql(f'mutation({head}) {{\n{body}\n}}', {f'm{j}': x for j, x in enumerate(chunk)})
        for j in range(len(chunk)):
            r = data[f'm{j}']
            if r['userErrors']:
                errors.append({'owner': chunk[j][0]['ownerId'], 'errors': r['userErrors'][:3]})
            else:
                done += len(r['metafields'] or [])
        print(f'metafields: {min(i + per_request, len(groups))}/{len(groups)}', file=sys.stderr)
    return done, errors


def apply(work):
    pl = json.load(open(os.path.join(work, 'plan.json')))
    mfs = [{'ownerId': r['id'], 'namespace': 'shopify', 'key': 'color-pattern', 'type': 'list.metaobject_reference',
            'value': json.dumps(r['value'])} for r in pl['colour']]
    mfs += [{'ownerId': r['id'], 'namespace': 'sportwear', 'key': 'season', 'type': 'single_line_text_field',
             'value': r['value']} for r in pl['season']]
    groups = [mfs[i:i + 25] for i in range(0, len(mfs), 25)]
    done, errors = aliased(groups)
    log = {'metafields_set': done, 'errors': errors}
    json.dump(log, open(os.path.join(work, 'applied.json'), 'w'), ensure_ascii=False, indent=1)
    print(log)


def reindex(work):
    if os.environ.get('ALL') == '1':
        ids, after = [], None
        while True:
            d = gql('query($after: String) { products(first: 250, after: $after, query: "status:active") '
                    '{ pageInfo { hasNextPage endCursor } nodes { id } } }', {'after': after})['products']
            ids += [n['id'] for n in d['nodes']]
            if not d['pageInfo']['hasNextPage']:
                break
            after = d['pageInfo']['endCursor']
    else:
        pl = json.load(open(os.path.join(work, 'plan.json')))
        ids = sorted({r['id'] for k in ('colour', 'season') for r in pl[k] if r['status'] == 'ACTIVE'})
    print(f'{len(ids)} products', file=sys.stderr)
    for verb in ('tagsAdd', 'tagsRemove'):
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            body = '\n'.join(f'm{j}: {verb}(id: "{x}", tags: ["sw-reindex"]) {{ userErrors {{ message }} }}'
                             for j, x in enumerate(chunk))
            data = gql(f'mutation {{\n{body}\n}}')
            bad = [v for v in data.values() if v['userErrors']]
            print(f'{verb}: {min(i + 50, len(ids))}/{len(ids)}, errors {len(bad)}', file=sys.stderr)
    print(gql('{ productsCount(query: "tag:sw-reindex") { count } }'))


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    cmd, work = sys.argv[1], sys.argv[2]
    os.makedirs(work, exist_ok=True)
    {'fetch': fetch, 'plan': plan, 'apply': apply, 'reindex': reindex}.get(cmd, lambda w: sys.exit(__doc__))(work)


if __name__ == '__main__':
    main()
