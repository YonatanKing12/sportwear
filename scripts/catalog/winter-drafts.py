"""Winter products (hoodies, jackets, training tops, tracksuits, coats, hockey jerseys) from the suppliers' Yupoo
catalogs, created in the store as DRAFTS (owner, 2026-12-05: "אני מאשר ליצור את המוצרים, אחרכך אדאג שצאט גיפיטי
ייצור את כל התמונות", "תתחיל ליצור את הטיוטות").

Usage: python3 scripts/catalog/winter-drafts.py <command> <work_dir> [args]

  merge <store_products.json> <scout.json>...   (run again with every scout when one is added: ids already given stay)
         Joins the scouts' item lists into <work>/designs.json: one entry per design (design_key), the albums that show
         it (best first: reviewed, studio photos, most photos), generic templates and non-winter items left out, and
         every album already in the store (sportwear.source_url or an album tag) marked. Writes <work>/groups.json:
         the designs by team, Real Madrid and Barcelona first, NHL last. Never writes to Shopify.
  sheet <design_id> [album_url]
         Reads the design's album (or the album given) and writes a numbered contact sheet of its photos to
         <work>/sheets/<design>-<album>.jpg, plus the album's title, text and photo list to <work>/albums/<album>.json.
         Prints the sheet path, the title and the text (sizes are usually there).
  create <record.json>
         Creates one DRAFT product from a reviewed record (format below): the texts in he/en/ar from fixed
         vocabularies, the price from catalog/pricing.json, one variant per size (5 units at Tlalim, no overselling),
         the chosen supplier photos, the sportwear filter metafields, tags, category, and the en/ar translations.
         Refuses when the album is already in the store or was taken by another record (lock files in <work>/locks).
         Writes <work>/created/<record id>.json. Never activates and never publishes to a channel.
  list <team_slug> [types]  The team's designs, one line each (types: comma-separated, e.g. half-zip,tracksuit).
  covers <team_slug> [page] [types]  A sheet of the covers of the team's designs (60 a page), to spot one design posted twice.
  preview <record.json>     Prints the title, handle, price, sizes and tags a record would get. Writes nothing.
  status  Counts designs, records and created products.

Record (one product; an album with adults and kids is two records):
  {"id": "W0001-A", "design": "W0001", "album_url": "https://<shop>.x.yupoo.com/albums/<n>?uid=1",
   "photos": [3, 1, 5],            # numbers on the contact sheet, first = main photo; no size charts, no other products
   "team_slug": "real-madrid",      # a team of catalog/classification.json, or a new slug with "team" below
   "team": {"sport": "football", "league": "mls", "he": "...", "en": "...", "ar": "...", "code": "MIA"},  # new teams only
   "garment": "hoodie", "colour": "navy", "colour2": null, "season": "2025-26", "retro": false,
   "kit": null,                     # long-sleeve match shirts: home|away|third|fourth|special|goalkeeper (colour then optional)
   "audience": "adult", "sizes": "S-2XL", "sizes_source": "album", "vendor": "adidas",
   "detail": {"he": "...", "en": "...", "ar": "..."},   # optional, tells look-alikes of one team apart
   "part": 2,                       # optional: only when one album holds several designs, one record per design
   "note": "..."}

The Admin API token is read from $SW_APP/token.json (refreshed with the app's client credentials when it expires) and is
never printed. Supplier photos are uploaded as they are: the store's watermark is for our own photos
(CLAUDE.md, "Watermark on product photos"), and these are placeholders until the owner's new images replace them.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.environ.get('SW_APP', '')
SHOP = 'sfgzdp-1m.myshopify.com'
API = f'https://{SHOP}/admin/api/2025-10/graphql.json'
LOCATION = 'gid://shopify/Location/114120163632'  # Tlalim, where every product keeps its stock
QTY = 5
IMPORT_TAG = 'import:winter-2026-12-05'
UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'
MAX_PHOTOS = 10

C = json.load(open(os.path.join(ROOT, 'catalog/classification.json')))
T = json.load(open(os.path.join(ROOT, 'catalog/taxonomy.json')))
P = json.load(open(os.path.join(ROOT, 'catalog/pricing.json')))

# garment -> product type and words. g = grammatical gender of the Hebrew / Arabic noun (m/f), for the colour.
GARMENTS = {
    'hoodie':         {'type': 'Hoodie', 'code': 'HD', 'he': "קפוצ'ון", 'he_g': 'm', 'en': 'Hoodie', 'ar': 'هودي', 'ar_g': 'm',
                       'pieces': {'he': "קפוצ'ון עם כובע ושרוולים ארוכים", 'en': 'A hooded top with long sleeves', 'ar': 'هودي بقبعة وأكمام طويلة'}},
    'hoodie-zip':     {'type': 'Hoodie', 'code': 'HD', 'he': "קפוצ'ון רוכסן", 'he_g': 'm', 'en': 'Zip Hoodie', 'ar': 'هودي بسحاب', 'ar_g': 'm',
                       'pieces': {'he': "קפוצ'ון עם רוכסן מלא, כובע ושרוולים ארוכים", 'en': 'A full-zip hooded top with long sleeves', 'ar': 'هودي بسحاب كامل وقبعة وأكمام طويلة'}},
    'hoodie-set':     {'type': 'Tracksuit', 'code': 'TS', 'he': "חליפת קפוצ'ון", 'he_g': 'f', 'en': 'Hoodie Tracksuit', 'ar': 'بدلة هودي', 'ar_g': 'f',
                       'pieces': {'he': "סט של קפוצ'ון ומכנס ארוך", 'en': 'A set of a hoodie and long pants', 'ar': 'طقم من هودي وبنطال طويل'}},
    'jacket':         {'type': 'Jacket', 'code': 'JK', 'he': "ג'קט", 'he_g': 'm', 'en': 'Jacket', 'ar': 'جاكيت', 'ar_g': 'm',
                       'pieces': {'he': "ג'קט עם רוכסן מלא ושרוולים ארוכים", 'en': 'A full-zip jacket with long sleeves', 'ar': 'جاكيت بسحاب كامل وأكمام طويلة'}},
    'windbreaker':    {'type': 'Jacket', 'code': 'JK', 'he': 'מעיל רוח', 'he_g': 'm', 'en': 'Windbreaker', 'ar': 'جاكيت واقٍ من الرياح', 'ar_g': 'm',
                       'pieces': {'he': 'מעיל רוח קל עם רוכסן ושרוולים ארוכים', 'en': 'A light zip windbreaker with long sleeves', 'ar': 'جاكيت خفيف واقٍ من الرياح بسحاب وأكمام طويلة'}},
    'anthem-jacket':  {'type': 'Jacket', 'code': 'JK', 'he': "ג'קט המנון", 'he_g': 'm', 'en': 'Anthem Jacket', 'ar': 'جاكيت النشيد', 'ar_g': 'm',
                       'pieces': {'he': "ג'קט עם רוכסן מלא ושרוולים ארוכים, בסגנון שהשחקנים לובשים לפני המשחק", 'en': 'A full-zip jacket with long sleeves, in the style players wear before kick-off', 'ar': 'جاكيت بسحاب كامل وأكمام طويلة، بأسلوب ما يرتديه اللاعبون قبل المباراة'}},
    'tracksuit':      {'type': 'Tracksuit', 'code': 'TS', 'he': 'חליפת אימון', 'he_g': 'f', 'en': 'Tracksuit', 'ar': 'بدلة رياضية', 'ar_g': 'f',
                       'pieces': {'he': "סט של ג'קט עם רוכסן מלא ומכנס ארוך", 'en': 'A set of a full-zip jacket and long pants', 'ar': 'طقم من جاكيت بسحاب كامل وبنطال طويل'}},
    'half-zip-set':   {'type': 'Tracksuit', 'code': 'TS', 'he': 'חליפת אימון חצי רוכסן', 'he_g': 'f', 'en': 'Half-Zip Tracksuit', 'ar': 'بدلة تدريب بنصف سحاب', 'ar_g': 'f',
                       'pieces': {'he': 'סט של עליונית עם חצי רוכסן ומכנס ארוך', 'en': 'A set of a half-zip top and long pants', 'ar': 'طقم من توب بنصف سحاب وبنطال طويل'}},
    'half-zip':       {'type': 'Training Top', 'code': 'TT', 'he': 'עליונית אימון חצי רוכסן', 'he_g': 'f', 'en': 'Half-Zip Training Top', 'ar': 'توب تدريب بنصف سحاب', 'ar_g': 'm',
                       'pieces': {'he': 'עליונית עם חצי רוכסן ושרוולים ארוכים', 'en': 'A half-zip top with long sleeves', 'ar': 'توب بنصف سحاب وأكمام طويلة'}},
    'training-top':   {'type': 'Training Top', 'code': 'TT', 'he': 'עליונית אימון', 'he_g': 'f', 'en': 'Training Top', 'ar': 'توب تدريب', 'ar_g': 'm',
                       'pieces': {'he': 'עליונית עם שרוולים ארוכים', 'en': 'A top with long sleeves', 'ar': 'توب بأكمام طويلة'}},
    'coat':           {'type': 'Winter Coat', 'code': 'WC', 'he': 'מעיל חורף', 'he_g': 'm', 'en': 'Winter Coat', 'ar': 'معطف شتوي', 'ar_g': 'm',
                       'pieces': {'he': 'מעיל חורף מרופד עם רוכסן', 'en': 'A padded winter coat with a zip', 'ar': 'معطف شتوي مبطّن بسحاب'}},
    'long-sleeve-jersey': {'type': 'Long Sleeve Jersey', 'code': 'LS', 'kit_based': True, 'set': False,
                       'he': 'חולצה שרוול ארוך', 'he_g': 'f', 'en': 'Long Sleeve Jersey', 'ar': 'قميص بأكمام طويلة', 'ar_g': 'm',
                       'pieces': {'he': 'חולצה עם שרוולים ארוכים', 'en': 'A jersey with long sleeves', 'ar': 'قميص بأكمام طويلة'}},
    'long-sleeve-kit': {'type': 'Long Sleeve Jersey', 'code': 'LK', 'kit_based': True, 'set': True,
                       'he': 'חולצה שרוול ארוך ומכנס', 'he_g': 'f', 'en': 'Long Sleeve Kit', 'ar': 'طقم بأكمام طويلة', 'ar_g': 'm',
                       'pieces': {'he': 'סט של חולצה עם שרוולים ארוכים ומכנס קצר', 'en': 'A set of a long-sleeve jersey and shorts', 'ar': 'طقم من قميص بأكمام طويلة وشورت'}},
    'hockey-jersey':  {'type': 'Hockey Jersey', 'code': 'HJ', 'he': 'חולצת הוקי', 'he_g': 'f', 'en': 'Hockey Jersey', 'ar': 'قميص هوكي', 'ar_g': 'm',
                       'pieces': {'he': 'חולצת הוקי עם שרוולים ארוכים', 'en': 'A hockey jersey with long sleeves', 'ar': 'قميص هوكي بأكمام طويلة'}},
}
CATEGORY = {  # Shopify standard taxonomy, read from the Admin API on 2026-12-05
    'Hoodie': 'aa-1-1-7-2',        # Activewear Sweatshirts & Hoodies > Hoodies
    'Jacket': 'aa-1-1-8',          # Activewear Vests & Jackets
    'Training Top': 'aa-1-1-2',    # Activewear Tops
    'Tracksuit': 'aa-1-1',         # Activewear
    'Winter Coat': 'aa-1-10-2',    # Outerwear > Coats & Jackets
    'Hockey Jersey': 'aa-1-24-7',  # Sports Uniforms, as every jersey
    'Long Sleeve Jersey': 'aa-1-24-7',
}
TYPE_TAG = {'Hoodie': 'hoodie', 'Jacket': 'jacket', 'Training Top': 'training-top', 'Tracksuit': 'tracksuit',
            'Winter Coat': 'winter-coat', 'Hockey Jersey': 'hockey-jersey', 'Long Sleeve Jersey': 'long-sleeve-jersey'}
SEARCH_WORDS = {  # plain tags so the storefront search finds the product in the three languages
    'Hoodie': ['hoodie', 'קפוצון', "קפוצ'ון", 'סווטשירט', 'هودي'],
    'Jacket': ['jacket', "ג'קט", 'גקט', 'מעיל', 'جاكيت'],
    'Training Top': ['training top', 'עליונית', 'עליונית אימון', 'توب تدريب'],
    'Tracksuit': ['tracksuit', 'חליפה', 'חליפת אימון', 'טרנינג', 'بدلة رياضية'],
    'Winter Coat': ['coat', 'winter coat', 'מעיל', 'מעיל חורף', 'معطف'],
    'Hockey Jersey': ['hockey', 'hockey jersey', 'הוקי', 'חולצת הוקי', 'هوكي'],
    'Long Sleeve Jersey': ['long sleeve', 'long sleeve jersey', 'שרוול ארוך', 'חולצה ארוכה', 'أكمام طويلة'],
}
KITS = dict(T['kits'], goalkeeper={'code': 'GK', 'he': 'שוער', 'he_football': 'חולצת שוער', 'en': 'Goalkeeper', 'ar': 'حارس المرمى'})
COLOURS = {  # he masculine / feminine, en, ar masculine / feminine
    'black': ('שחור', 'שחורה', 'Black', 'أسود', 'سوداء'),
    'white': ('לבן', 'לבנה', 'White', 'أبيض', 'بيضاء'),
    'navy': ('כחול כהה', 'כחולה כהה', 'Navy', 'كحلي', 'كحلية'),
    'blue': ('כחול', 'כחולה', 'Blue', 'أزرق', 'زرقاء'),
    'light-blue': ('תכלת', 'תכלת', 'Light Blue', 'سماوي', 'سماوية'),
    'mint': ('מנטה', 'מנטה', 'Mint', 'نعناعي', 'نعناعية'),
    'red': ('אדום', 'אדומה', 'Red', 'أحمر', 'حمراء'),
    'burgundy': ('בורדו', 'בורדו', 'Burgundy', 'عنابي', 'عنابية'),
    'green': ('ירוק', 'ירוקה', 'Green', 'أخضر', 'خضراء'),
    'dark-green': ('ירוק כהה', 'ירוקה כהה', 'Dark Green', 'أخضر داكن', 'خضراء داكنة'),
    'olive': ('ירוק זית', 'ירוקה זית', 'Olive', 'زيتي', 'زيتية'),
    'grey': ('אפור', 'אפורה', 'Grey', 'رمادي', 'رمادية'),
    'beige': ('בז׳', 'בז׳', 'Beige', 'بيج', 'بيج'),
    'cream': ('שמנת', 'שמנת', 'Cream', 'كريمي', 'كريمية'),
    'yellow': ('צהוב', 'צהובה', 'Yellow', 'أصفر', 'صفراء'),
    'orange': ('כתום', 'כתומה', 'Orange', 'برتقالي', 'برتقالية'),
    'pink': ('ורוד', 'ורודה', 'Pink', 'وردي', 'وردية'),
    'purple': ('סגול', 'סגולה', 'Purple', 'بنفسجي', 'بنفسجية'),
    'gold': ('זהב', 'זהב', 'Gold', 'ذهبي', 'ذهبية'),
    'brown': ('חום', 'חומה', 'Brown', 'بني', 'بنية'),
    'camo': ('הסוואה', 'הסוואה', 'Camo', 'مموّه', 'مموّهة'),
}
SIZE_ORDER = ['XXS', 'XS', 'S', 'M', 'L', 'XL', 'XXL', '3XL', '4XL', '5XL']


def P_(work, *a):
    return os.path.join(work, *a)


def dump(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w') as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- Admin API

def _token(refresh=False):
    path = os.path.join(APP, 'token.json')
    if not refresh:
        t = json.load(open(path))
        if t.get('obtained', 0) + t.get('expires_in', 0) - 600 > time.time():
            return t['access_token']
    cid = open(os.path.join(APP, 'client_id')).read().strip()
    sec = open(os.path.join(APP, 'client_secret')).read().strip()
    body = urllib.parse.urlencode({'grant_type': 'client_credentials', 'client_id': cid, 'client_secret': sec}).encode()
    r = json.loads(urllib.request.urlopen(urllib.request.Request(f'https://{SHOP}/admin/oauth/access_token', data=body), timeout=60).read())
    r['obtained'] = int(time.time())
    tmp = path + f'.{os.getpid()}.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # owner-only: it holds the access token
    with os.fdopen(fd, 'w') as fh:
        json.dump(r, fh)
    os.replace(tmp, path)
    return r['access_token']


def gql(query, variables=None):
    for attempt in range(8):
        req = urllib.request.Request(API, data=json.dumps({'query': query, 'variables': variables or {}}).encode(),
                                     headers={'Content-Type': 'application/json', 'X-Shopify-Access-Token': _token(attempt > 0 and last == 401)})
        last = None
        try:
            r = json.loads(urllib.request.urlopen(req, timeout=180).read())
        except urllib.error.HTTPError as e:
            last = e.code
            if e.code in (401, 429, 500, 502, 503, 504):
                time.sleep(2 + 3 * attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(3 + 3 * attempt)
            continue
        if r.get('errors'):
            if any((e.get('extensions') or {}).get('code') == 'THROTTLED' for e in r['errors']):
                time.sleep(4 + 2 * attempt)
                continue
            raise RuntimeError(json.dumps(r['errors'], ensure_ascii=False)[:800])
        return r['data']
    raise RuntimeError('Admin API: gave up after retries')


# ---------------------------------------------------------------- merge

def album_id(url):
    m = re.search(r'//([^./]+)\.x\.yupoo\.com/albums/(\d+)', url or '')
    return f'{m.group(1)}-{m.group(2)}' if m else None


def cmd_merge(work, store_json, *scouts):
    store = json.load(open(store_json))
    in_store = {}
    for p in store:
        for t in p['tags']:
            if t.startswith('album:'):
                in_store[t[6:]] = p['handle']
        src = (p.get('metafield') or {}).get('value')
        if album_id(src):
            in_store[album_id(src)] = p['handle']
    names = {}
    for slug, t in C['teams'].items():
        for n in [t.get('en'), slug.replace('-', ' ')] + list(t.get('keywords') or []):
            if n:
                names[re.sub(r'[^a-z0-9]', '', n.lower())] = slug
    names.update({'psg': 'paris-saint-germain', 'inter': 'inter-milan', 'fcbarcelona': 'barcelona', 'manutd': 'manchester-united'})

    def resolve(name, slug):
        if slug in C['teams']:
            return slug
        ascii_name = unicodedata.normalize('NFKD', re.sub(r'\(.*?\)', '', name)).encode('ascii', 'ignore').decode().lower()
        k = re.sub(r'[^a-z0-9]', '', ascii_name)
        return names.get(k) or re.sub(r'[^a-z0-9]+', '-', (slug or ascii_name).lower()).strip('-')
    designs, order = {}, []
    dropped = {'generic': 0, 'not winter': 0, 'no team': 0}
    for path in scouts:
        for it in json.load(open(path))['items']:
            if it.get('distinct') == 'generic':
                dropped['generic'] += 1
                continue
            # long-sleeve match shirts are in since the owner priced them (5.12: 169, kids 119)
            if not it.get('team'):
                dropped['no team'] += 1
                continue
            it['team_slug'] = resolve(it['team'], it.get('team_slug'))
            key = it.get('design_key') or f"{it['team_slug']}|{it['type']}|{album_id(it['album_url'])}"
            key = it['team_slug'] + '|' + key.split('|', 1)[1] if '|' in key else key
            aud = it.get('audience') or 'adult'
            if not key.endswith('|' + aud) and aud in ('adult', 'kids', 'both'):
                key = f'{key}|{aud}'
            alb = {'url': it['album_url'], 'id': album_id(it['album_url']), 'catalog': it.get('catalog'),
                   'title': it.get('supplier_title'), 'photos': it.get('photos'), 'cover': it.get('cover_url'), 'quality': it.get('photo_quality'),
                   'reviewed': bool(it.get('reviewed') or it.get('visually_checked')), 'sizes': it.get('sizes'),
                   'why': it.get('why'), 'in_store': in_store.get(album_id(it['album_url'])),
                   'album_title_team': it.get('album_title_team')}
            if key not in designs:
                designs[key] = {'key': key, 'team': it['team'], 'team_slug': it['team_slug'], 'sport': it.get('sport'),
                                'type': it['type'], 'season': it.get('season'), 'audience': aud,
                                'colour': it.get('main_colour'), 'retro': it.get('retro'), 'albums': []}
                order.append(key)
            designs[key]['albums'].append(alb)
    for d in designs.values():
        d['albums'].sort(key=lambda a: (not a['reviewed'], a['quality'] != 'studio', -(a['photos'] or 0)))
        d['in_store'] = next((a['in_store'] for a in d['albums'] if a['in_store']), None)
    pri = {'real-madrid': 0, 'barcelona': 1}
    def sport_rank(d):
        sp = (C['teams'].get(d['team_slug']) or {}).get('sport') or d.get('sport') or 'football'
        return 0 if sp in ('football', 'basketball') else (2 if sp in ('hockey', 'ice-hockey') else 1)
    size = {}
    for d in designs.values():
        size[d['team_slug']] = size.get(d['team_slug'], 0) + 1
    items = sorted(designs.values(), key=lambda d: (pri.get(d['team_slug'], 2), sport_rank(d), -size[d['team_slug']],
                                                     d['team_slug'], d['type'], d.get('season') or '', d['audience']))
    old_path = P_(work, 'designs.json')
    if os.path.exists(old_path):  # a later scout: keep every id the agents already work with, number new designs after
        old = {d['key']: d for d in json.load(open(old_path))}
        last = max(int(d['id'][1:]) for d in old.values())
        for d in items:
            if d['key'] in old:
                d['id'] = old[d['key']]['id']
                known = {a['url'] for a in d['albums']}
                d['albums'] += [a for a in old[d['key']]['albums'] if a['url'] not in known]
            else:
                last += 1
                d['id'] = f'W{last:04d}'
        ids = {d['id'] for d in items}
        items += [d for d in old.values() if d['id'] not in ids]
        items.sort(key=lambda d: d['id'])
    else:
        for n, d in enumerate(items, 1):
            d['id'] = f'W{n:04d}'
    groups = {}
    for d in items:
        groups.setdefault(d['team_slug'], []).append(d['id'])
    dump(items, P_(work, 'designs.json'))
    dump(groups, P_(work, 'groups.json'))
    print(len(items), 'designs,', len(groups), 'teams; left out:', dropped, '; already in the store:', sum(1 for d in items if d['in_store']))


# ---------------------------------------------------------------- album pages and contact sheets

def curl(url, dest, referer=None):
    cmd = ['curl', '-sS', '-L', '--fail', '--max-time', '120', '-A', UA, '-o', dest]
    if referer:
        cmd += ['-e', referer]
    subprocess.run(cmd + [url], check=True)


def read_album(work, url):
    aid = album_id(url)
    meta_path = P_(work, 'albums', aid + '.json')
    if os.path.exists(meta_path):
        return json.load(open(meta_path))
    shop = aid.split('-')[0]
    page = P_(work, 'albums', aid + '.html')
    os.makedirs(os.path.dirname(page), exist_ok=True)
    for attempt in range(3):
        try:
            curl(url, page, referer=f'https://{shop}.x.yupoo.com/')
            if os.path.getsize(page) > 2000:
                break
        except subprocess.CalledProcessError:
            pass
        time.sleep(4 * (attempt + 1))
    html = open(page, encoding='utf-8', errors='ignore').read()
    photos = []
    for u in re.findall(r'data-origin-src="([^"]+)"', html):
        u = 'https:' + u if u.startswith('//') else u
        if u not in photos:
            photos.append(u)
    title = re.search(r'showalbumheader__gallerytitle[^>]*>(.*?)<', html, re.S)
    desc = re.search(r'showalbumheader__gallerysubtitle[^>]*>(.*?)</div>', html, re.S)
    clean = lambda s: re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', s or '')).strip()
    meta = {'url': url, 'id': aid, 'shop': shop, 'title': clean(title.group(1) if title else ''),
            'text': clean(desc.group(1) if desc else '')[:600], 'photos': photos}
    dump(meta, meta_path)
    os.remove(page)
    return meta


def cmd_sheet(work, design_id, url=None):
    from PIL import Image, ImageDraw, ImageFont
    designs = {d['id']: d for d in json.load(open(P_(work, 'designs.json')))}
    d = designs[design_id]
    url = url or d['albums'][0]['url']
    meta = read_album(work, url)
    tmp = P_(work, 'thumbs', meta['id'])
    os.makedirs(tmp, exist_ok=True)
    box, cols, pad = 220, 6, 6
    ims = []
    for i, u in enumerate(meta['photos'][:36], 1):
        f = os.path.join(tmp, f'{i:02d}.jpg')
        if not os.path.exists(f):
            try:
                curl(u.replace('/big.', '/medium.').replace('/origin.', '/medium.'), f, referer=f"https://{meta['shop']}.x.yupoo.com/")
            except subprocess.CalledProcessError:
                continue
        try:
            im = Image.open(f).convert('RGB')
            im.thumbnail((box, box))
            ims.append((i, im))
        except Exception:
            continue
    rows = max(1, (len(ims) + cols - 1) // cols)
    sheet = Image.new('RGB', (cols * (box + pad) + pad, rows * (box + pad + 22) + pad), 'white')
    dr = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 18)
    except OSError:
        font = ImageFont.load_default()
    for k, (i, im) in enumerate(ims):
        x, y = pad + (k % cols) * (box + pad), pad + (k // cols) * (box + pad + 22)
        sheet.paste(im, (x, y + 22))
        dr.text((x + 2, y), str(i), fill=(200, 0, 0), font=font)
    out = P_(work, 'sheets', f"{design_id}-{meta['id']}.jpg")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    sheet.save(out, quality=82)
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    os.rmdir(tmp)
    print(json.dumps({'sheet': out, 'album': meta['url'], 'title': meta['title'], 'text': meta['text'],
                      'photos': len(meta['photos']), 'other_albums': [a['url'] for a in d['albums'][1:]]}, ensure_ascii=False))


# ---------------------------------------------------------------- texts

def sizes_list(s, audience):
    if isinstance(s, list):
        out = [str(x).upper().replace('2XL', 'XXL') for x in s]
    elif not s:
        if audience == 'kids':
            raise SystemExit('kids sizes must be given (the album says them)')
        out = ['S', 'M', 'L', 'XL', 'XXL']
    else:
        s = s.upper().replace(' ', '').replace('2XL', 'XXL').replace('XXXL', '3XL').replace('XXXXL', '4XL')
        m = re.fullmatch(r'([0-9A-Z]+)[-~—–到](([0-9A-Z]+))', s)
        if m and m.group(1) in SIZE_ORDER and m.group(2) in SIZE_ORDER:
            a, b = SIZE_ORDER.index(m.group(1)), SIZE_ORDER.index(m.group(2))
            out = SIZE_ORDER[a:b + 1]
        elif m and m.group(1).isdigit() and m.group(2).isdigit():
            a, b = int(m.group(1)), int(m.group(2))
            out = [str(n) for n in range(a, b + 1, 2)]
        else:
            out = [x for x in re.split(r'[,/ ]+', s) if x]
    for x in out:
        if not (x in SIZE_ORDER or x.isdigit()):
            raise SystemExit(f'unknown size {x!r}')
    return out


def season_text(season, retro):
    if not season or season in ('na', 'unstated', 'unknown'):
        return None
    m = re.fullmatch(r'(\d{4})-(\d{2})', season)
    if m:
        return f'{m.group(1)}/{m.group(2)}' if retro else f'{m.group(1)[2:]}/{m.group(2)}'
    if re.fullmatch(r'\d{4}', season):
        return season
    raise SystemExit(f'season {season!r}: use YYYY-YY or YYYY')


def colour_words(rec, g):
    if not rec.get('colour'):
        return '', '', ''
    c1 = COLOURS[rec['colour']]
    c2 = COLOURS[rec['colour2']] if rec.get('colour2') else None
    he = c1[0] if g['he_g'] == 'm' else c1[1]
    ar = c1[3] if g['ar_g'] == 'm' else c1[4]
    en = c1[2]
    if c2:
        he += ' ו' + (c2[0] if g['he_g'] == 'm' else c2[1])
        ar += ' و' + (c2[3] if g['ar_g'] == 'm' else c2[4])
        en += '/' + c2[2]
    return he, en, ar


def ar_def(words):
    return ' '.join('ال' + w for w in words.split())


def team_info(rec):
    slug = rec['team_slug']
    t = dict(C['teams'].get(slug) or {})
    if rec.get('team'):
        t.update(rec['team'])
    for k in ('he', 'en', 'ar', 'league', 'sport'):
        if not t.get(k):
            raise SystemExit(f'team {slug}: {k} missing (a new team needs "team": {{sport, league, he, en, ar}})')
    tx = T['teams'].get(f"{t['sport']}:{slug}") or {}
    t['code'] = t.get('code') or tx.get('code') or re.sub(r'[^A-Z]', '', slug.upper())[:3]
    t['slug'] = slug
    return t


def price_for(ptype, audience):
    aud = 'adult' if audience == 'women' and not any(r['product_type'] == ptype and r['audience'] == 'women' for r in P['rules']) else audience
    for r in P['rules']:
        if r['product_type'] == ptype and r['audience'] == aud:
            if r.get('price') is None:
                raise SystemExit(f'no price for {ptype}/{audience} in catalog/pricing.json')
            return r['price']
    raise SystemExit(f'no price rule for {ptype}/{audience}')


def build(rec):
    g = GARMENTS[rec['garment']]
    team = team_info(rec)
    ptype = g['type']
    aud = rec['audience']
    season = season_text(rec.get('season'), rec.get('retro'))
    c_he, c_en, c_ar = colour_words(rec, g)
    if not rec.get('colour') and not g.get('kit_based'):
        raise SystemExit('colour is required for this garment')
    retro = bool(rec.get('retro'))
    sizes = sizes_list(rec.get('sizes'), aud)
    price = price_for(ptype, aud)
    sfx = {'adult': ('', '', ''), 'kids': (' – ילדים', ' – Kids', ' – أطفال'), 'women': (' – נשים', ' – Women', ' – نسائي')}[aud]
    det = rec.get('detail') or {}
    title = {
        'he': f"{g['he']}{' רטרו' if retro else ''} {team['he']}{' ' + season if season else ''} {c_he}{sfx[0]}",
        'en': f"{team['en']}{' Retro' if retro else ''} {g['en']}{' ' + season if season else ''} {c_en}{sfx[1]}",
        'ar': f"{g['ar']} {team['ar']}{' ريترو' if retro else ''}{' ' + season if season else ''} {c_ar}{sfx[2]}",
    }
    for lang in title:
        if det.get(lang):
            title[lang] += f' | {det[lang]}'
    nat = team['league'] == 'national-teams'
    when = {'he': '', 'en': '', 'ar': ''}
    if season:
        when = {'he': f' ל-{season}' if (nat or retro) else f' לעונת {season}',
                'en': f' from {season}' if (nat or retro) else f' for the {season} season',
                'ar': f' لعام {season}' if (nat or retro) else f' لموسم {season}'}
    who = {'adult': ('', '', ''), 'kids': (' לילדים', ' for kids', ' للأطفال'), 'women': (' לנשים', ' for women', ' للنساء')}[aud]
    rng = f'{sizes[0]} עד {sizes[-1]}' if len(sizes) > 1 else sizes[0]
    rng_en = f'{sizes[0]} to {sizes[-1]}' if len(sizes) > 1 else sizes[0]
    rng_ar = f'من {sizes[0]} إلى {sizes[-1]}' if len(sizes) > 1 else sizes[0]
    ar_of = f'ل{team["ar"]}' if nat else f'لنادي {team["ar"]}'
    desc = seo = None
    if not g.get('kit_based'):  # the kit-based garments write their own texts below
        desc = {
            'he': f"<p>{g['he']}{' רטרו' if retro else ''} של {team['he']}{who[0]}{when['he']}, בצבע {COLOURS[rec['colour']][0]}"
                  f"{' ו' + COLOURS[rec['colour2']][0] if rec.get('colour2') else ''}.</p>"
                  f"<ul><li>{g['pieces']['he']}</li><li>מידות {rng}</li></ul>",
            'en': f"<p>The {team['en']}{' retro' if retro else ''} {g['en'].lower()}{who[1]}{when['en']}, in {c_en.lower().replace('/', ' and ')}.</p>"
                  f"<ul><li>{g['pieces']['en']}</li><li>Sizes {rng_en}</li></ul>",
            'ar': f"<p>{g['ar']}{' ريترو' if retro else ''} {ar_of}{who[2]}{when['ar']}، "
                  f"{'باللونين ' + ar_def(COLOURS[rec['colour']][3]) + ' و' + ar_def(COLOURS[rec['colour2']][3]) if rec.get('colour2') else 'باللون ' + ar_def(COLOURS[rec['colour']][3])}.</p>"
                  f"<ul><li>{g['pieces']['ar']}</li><li>المقاسات {rng_ar}</li></ul>",
        }
        seo = {
            'he': f"{g['he']}{' רטרו' if retro else ''} של {team['he']}{who[0]}{when['he']}, {c_he}, במידות {rng}.",
            'en': f"The {team['en']}{' retro' if retro else ''} {g['en'].lower()}{who[1]}{when['en']}, {c_en.lower()}, sizes {rng_en}.",
            'ar': f"{g['ar']}{' ريترو' if retro else ''} {ar_of}{who[2]}{when['ar']}، {c_ar}، بمقاسات {rng_ar}.",
        }
    kit = rec.get('kit')
    if g.get('kit_based'):  # match shirts: the kit names them, the colour only when there is no kit
        K = KITS[kit] if kit else None
        st = g['set']
        core_he = (K['he_football'] if K else 'חולצה') + ' שרוול ארוך' + (' ומכנס' if st else '') + (' רטרו' if retro else '')
        core_en = f"{K['en'] + ' ' if K else ''}{'Retro ' if retro else ''}Long Sleeve {'Kit' if st else 'Jersey'}"
        base_ar = 'طقم' if st else 'قميص'
        col_he = '' if K or not rec.get('colour') else ' ' + colour_words(rec, {'he_g': 'f', 'ar_g': 'm'})[0]
        col_en = '' if K or not rec.get('colour') else ' ' + c_en
        col_ar = '' if K or not rec.get('colour') else ' ' + colour_words(rec, {'he_g': 'f', 'ar_g': 'm'})[2]
        title = {
            'he': f"{core_he} {team['he']}{' ' + season if season else ''}{col_he}{sfx[0]}",
            'en': f"{team['en']} {core_en}{' ' + season if season else ''}{col_en}{sfx[1]}",
            'ar': f"{base_ar} {team['ar']}{' ' + K['ar'] if K else ''}{' ريترو' if retro else ''} بأكمام طويلة{' ' + season if season else ''}{col_ar}{sfx[2]}",
        }
        for lang in title:
            if det.get(lang):
                title[lang] += f' | {det[lang]}'
        lead_ar = f"{base_ar} {ar_of}{' ' + K['ar'] if K else ''}{' ريترو' if retro else ''} بأكمام طويلة"
        desc = {
            'he': f"<p>{core_he} של {team['he']}{who[0]}{when['he']}.</p><ul><li>{g['pieces']['he']}</li><li>מידות {rng}</li></ul>",
            'en': f"<p>The {team['en']} {core_en.lower()}{who[1]}{when['en']}.</p><ul><li>{g['pieces']['en']}</li><li>Sizes {rng_en}</li></ul>",
            'ar': f"<p>{lead_ar}{who[2]}{when['ar']}.</p><ul><li>{g['pieces']['ar']}</li><li>المقاسات {rng_ar}</li></ul>",
        }
        seo = {
            'he': f"{core_he} של {team['he']}{who[0]}{when['he']}, במידות {rng}.",
            'en': f"The {team['en']} {core_en.lower()}{who[1]}{when['en']}, sizes {rng_en}.",
            'ar': f"{lead_ar}{who[2]}{when['ar']}، بمقاسات {rng_ar}.",
        }
    for lang in seo:
        seo[lang] = seo[lang][:155]
    aid = album_id(rec['album_url'])
    tags = [f"sport:{team['sport']}", f"team:{team['slug']}", f"league:{team['league']}", f'audience:{aud}', 'winter',
            f'type:{TYPE_TAG[ptype]}', f'source:{aid.split("-")[0]}', f'album:{aid}', IMPORT_TAG, 'new']
    if retro:
        tags.append('style:retro')
    if kit:
        tags.append(f'kit:{kit}')
    if rec.get('season') and re.fullmatch(r'\d{4}-\d{2}', rec['season']) and team['sport'] == 'football' and not retro:
        tags.append(f"season:{rec['season']}")
    tags += SEARCH_WORDS[ptype] + [team['en'].lower(), team['ar']] + list((C['teams'].get(team['slug']) or {}).get('keywords') or [])
    seen, tags_u = set(), []
    for t in tags:
        h = re.sub(r'[^0-9a-z֐-׿؀-ۿ]+', '-', t.lower()).strip('-')
        if h not in seen:
            seen.add(h)
            tags_u.append(t)
    slug_season = (rec.get('season') or '').replace('/', '-') if season else ''
    g_en = (f"{kit or ''} long sleeve {'kit' if g['set'] else 'jersey'}" if g.get('kit_based') else g['en'])
    handle = '-'.join(x for x in [team['slug'], re.sub(r'[^a-z0-9]+', '-', g_en.lower()).strip('-'), 'retro' if retro else '',
                                  slug_season, '' if (g.get('kit_based') and kit) else (rec.get('colour') or ''), rec.get('colour2') or '', {'adult': '', 'kids': 'kids', 'women': 'women'}[aud]] if x)
    ak = {'adult': 'A', 'kids': 'K', 'women': 'W'}[aud]
    variants = [{'size': s, 'sku': f"SW-{g['code']}-{team['code']}-{rec['design']}-{ak}-{s}", 'price': price} for s in sizes]
    return {'title': title, 'desc': desc, 'seo': seo, 'tags': tags_u, 'handle': handle, 'type': ptype, 'team': team,
            'variants': variants, 'sizes': sizes, 'price': price, 'aud': aud, 'retro': retro, 'album': aid, 'kit': kit}


# ---------------------------------------------------------------- create

def handle_free(h):
    d = gql('query($h: String!) { productByIdentifier(identifier: {handle: $h}) { id } }', {'h': h})
    return d['productByIdentifier'] is None


def stage_photos(work, rec, meta):
    from PIL import Image
    files = []
    tmpdir = P_(work, 'upload', rec['id'])
    os.makedirs(tmpdir, exist_ok=True)
    for n, idx in enumerate(rec['photos'][:MAX_PHOTOS], 1):
        u = meta['photos'][idx - 1]
        raw = os.path.join(tmpdir, f'{n:02d}.src')
        curl(u, raw, referer=f"https://{meta['shop']}.x.yupoo.com/")
        im = Image.open(raw).convert('RGB')
        if max(im.size) > 2048:
            im.thumbnail((2048, 2048))
        out = os.path.join(tmpdir, f'{n:02d}.jpg')
        im.save(out, quality=90, optimize=True)
        os.remove(raw)
        files.append(out)
    names = [f"sw-winter-{rec['id'].lower()}-{i:02d}.jpg" for i in range(1, len(files) + 1)]
    st = gql('''mutation($i: [StagedUploadInput!]!) { stagedUploadsCreate(input: $i) {
               stagedTargets { url resourceUrl parameters { name value } } userErrors { field message } } }''',
             {'i': [{'resource': 'IMAGE', 'filename': nm, 'mimeType': 'image/jpeg', 'httpMethod': 'PUT'} for nm in names]})['stagedUploadsCreate']
    if st['userErrors']:
        raise RuntimeError(json.dumps(st['userErrors']))
    urls = []
    for f, tg in zip(files, st['stagedTargets']):
        cmd = ['curl', '-sS', '--fail', '--max-time', '300', '-X', 'PUT', '--upload-file', f]
        for p in tg['parameters']:
            cmd += ['-H', f"{p['name']}: {p['value']}"]
        subprocess.run(cmd + [tg['url']], check=True)
        urls.append(tg['resourceUrl'])
        os.remove(f)
    os.rmdir(tmpdir)
    return urls


def mf(key, type_, value):
    return {'namespace': 'sportwear', 'key': key, 'type': type_, 'value': value}


def cmd_create(work, rec_path):
    rec = json.load(open(rec_path))
    out = P_(work, 'created', rec['id'] + '.json')
    if os.path.exists(out):
        print('already created:', json.load(open(out))['handle'])
        return
    b = build(rec)
    designs = {d['id']: d for d in json.load(open(P_(work, 'designs.json')))}
    d = designs[rec['design']]
    alb = next((a for a in d['albums'] if a['id'] == b['album']), None)
    if alb and alb.get('in_store'):
        raise SystemExit(f"album {b['album']} is already in the store: {alb['in_store']}")
    # one product per album and audience, across all agents
    os.makedirs(P_(work, 'locks'), exist_ok=True)
    lock = P_(work, 'locks', f"{b['album']}-{b['aud']}{'-' + str(rec['part']) if rec.get('part') else ''}")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, rec['id'].encode())
        os.close(fd)
    except FileExistsError:
        owner = open(lock).read()
        if owner != rec['id']:
            raise SystemExit(f"album {b['album']} ({b['aud']}) is taken by {owner}")
    existing = gql('query($q: String!) { products(first: 3, query: $q) { nodes { handle } } }', {'q': f"tag:'album:{b['album']}'"})
    same_aud = [n for n in existing['products']['nodes']]
    if same_aud and not rec.get('part'):
        # created before by this tool (a run that stopped before writing created/): check its audience by handle
        hs = [n['handle'] for n in same_aud if n['handle'].endswith('-kids') == (b['aud'] == 'kids')]
        if hs:
            raise SystemExit(f"album {b['album']} already has a product in the store: {hs[0]}")
    handle = b['handle']
    k = 2
    while not handle_free(handle):
        handle = f"{b['handle']}-{k}"
        k += 1
    meta = read_album(work, rec['album_url'])
    if not rec.get('photos'):
        raise SystemExit('no photos chosen')
    urls = stage_photos(work, rec, meta)
    title = b['title']
    alts = [f"{title['he']} – {'חזית' if i == 0 else 'תמונה ' + str(i + 1)}" for i in range(len(urls))]
    metafields = [mf('audience', 'single_line_text_field', b['aud']), mf('team_handle', 'single_line_text_field', b['team']['slug']),
                  mf('league_handle', 'single_line_text_field', b['team']['league']), mf('source_url', 'url', rec['album_url'])]
    if b['retro']:
        metafields.append(mf('styles', 'list.single_line_text_field', json.dumps(['retro'])))
    if b['kit'] and b['kit'] != 'goalkeeper':  # the sportwear.kit metafield has no goalkeeper choice (the kit: tag carries it)
        metafields.append(mf('kit', 'single_line_text_field', b['kit']))
    inp = {
        'title': title['he'], 'handle': handle, 'status': 'DRAFT', 'descriptionHtml': b['desc']['he'],
        'productType': b['type'], 'vendor': rec.get('vendor') or 'SportWear', 'tags': b['tags'],
        'category': f"gid://shopify/TaxonomyCategory/{CATEGORY[b['type']]}",
        'seo': {'title': '', 'description': b['seo']['he']},
        'productOptions': [{'name': 'מידה', 'position': 1, 'values': [{'name': s} for s in b['sizes']]}],
        'variants': [{'optionValues': [{'optionName': 'מידה', 'name': v['size']}], 'sku': v['sku'], 'price': f"{v['price']:.2f}",
                      'inventoryPolicy': 'DENY', 'inventoryItem': {'tracked': True},
                      'inventoryQuantities': [{'locationId': LOCATION, 'name': 'available', 'quantity': QTY}]} for v in b['variants']],
        'files': [{'originalSource': u, 'contentType': 'IMAGE', 'alt': a} for u, a in zip(urls, alts)],
        'metafields': metafields,
    }
    r = gql('''mutation($i: ProductSetInput!) { productSet(synchronous: true, input: $i) {
               product { id handle status options { id name } } userErrors { field message code } } }''', {'i': inp})['productSet']
    if r['userErrors']:
        raise RuntimeError(json.dumps(r['userErrors'], ensure_ascii=False))
    prod = r['product']
    assert prod['status'] == 'DRAFT'
    pid = prod['id']
    log = {'id': rec['id'], 'design': rec['design'], 'product_id': pid, 'handle': prod['handle'], 'title': title,
           'type': b['type'], 'audience': b['aud'], 'team': b['team']['slug'], 'price': b['price'], 'sizes': b['sizes'],
           'album': rec['album_url'], 'photos': len(urls), 'created_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
           'record': rec}
    dump(log, out)  # written before the translations, so a failure there never creates the product twice
    # translations: digests read back from the store
    tc = gql('query($id: ID!) { translatableResource(resourceId: $id) { translatableContent { key digest } } }', {'id': pid})
    dg = {c['key']: c['digest'] for c in tc['translatableResource']['translatableContent']}
    for loc in ('en', 'ar'):
        t = [{'locale': loc, 'key': 'title', 'value': title[loc], 'translatableContentDigest': dg['title']},
             {'locale': loc, 'key': 'body_html', 'value': b['desc'][loc], 'translatableContentDigest': dg['body_html']}]
        if 'meta_description' in dg:
            t.append({'locale': loc, 'key': 'meta_description', 'value': b['seo'][loc], 'translatableContentDigest': dg['meta_description']})
        e = gql('''mutation($id: ID!, $t: [TranslationInput!]!) { translationsRegister(resourceId: $id, translations: $t) {
                   userErrors { field message } } }''', {'id': pid, 't': t})['translationsRegister']['userErrors']
        if e:
            raise RuntimeError(json.dumps(e, ensure_ascii=False))
    opt = prod['options'][0]['id']
    od = gql('query($id: ID!) { translatableResource(resourceId: $id) { translatableContent { key digest } } }', {'id': opt})
    odg = {c['key']: c['digest'] for c in od['translatableResource']['translatableContent']}
    for loc, val in (('en', 'Size'), ('ar', 'المقاس')):
        gql('''mutation($id: ID!, $t: [TranslationInput!]!) { translationsRegister(resourceId: $id, translations: $t) {
               userErrors { field message } } }''', {'id': opt, 't': [{'locale': loc, 'key': 'name', 'value': val, 'translatableContentDigest': odg['name']}]})
    log['translations'] = True
    dump(log, out)
    print(json.dumps({'created': prod['handle'], 'id': pid, 'title': title['he'], 'price': b['price'], 'sizes': b['sizes'], 'photos': len(urls)}, ensure_ascii=False))


def cmd_preview(work, rec_path):
    b = build(json.load(open(rec_path)))
    print(json.dumps({k: b[k] for k in ('title', 'handle', 'type', 'price', 'sizes', 'tags')} | {'desc_he': b['desc']['he']}, ensure_ascii=False, indent=1))


def cmd_list(work, team, types=''):
    for d in json.load(open(P_(work, 'designs.json'))):
        if d['team_slug'] == team and (not types or d['type'] in types.split(',')):
            a = d['albums'][0]
            print(d['id'], d['type'], d.get('season'), d.get('colour'), d['audience'], f"{len(d['albums'])} album(s)",
                  '|', a['title'], '|', (a.get('why') or '')[:90], '| in store: ' + d['in_store'] if d['in_store'] else '')


def cmd_covers(work, team, page='1', types=''):
    """One sheet with the cover of every design of a team (60 per page), labelled with the design id, to spot the same
    design posted twice before opening the albums."""
    from PIL import Image, ImageDraw, ImageFont
    ds = [d for d in json.load(open(P_(work, 'designs.json'))) if d['team_slug'] == team and (not types or d['type'] in types.split(','))]
    page = int(page)
    chunk = ds[(page - 1) * 60: page * 60]
    box, cols, pad = 200, 10, 6
    font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 15)
    rows = max(1, (len(chunk) + cols - 1) // cols)
    sheet = Image.new('RGB', (cols * (box + pad) + pad, rows * (box + pad + 20) + pad), 'white')
    dr = ImageDraw.Draw(sheet)
    tmp = P_(work, 'thumbs', 'covers-' + team)
    os.makedirs(tmp, exist_ok=True)
    for k, d in enumerate(chunk):
        x, y = pad + (k % cols) * (box + pad), pad + (k // cols) * (box + pad + 20)
        dr.text((x + 2, y), f"{d['id']} {d['audience'][0]}", fill=(200, 0, 0), font=font)
        cov = d['albums'][0].get('cover')
        if not cov:
            continue
        f = os.path.join(tmp, d['id'] + '.jpg')
        try:
            curl(cov, f, referer=f"https://{d['albums'][0]['id'].split('-')[0]}.x.yupoo.com/")
            im = Image.open(f).convert('RGB')
            im.thumbnail((box, box))
            sheet.paste(im, (x, y + 20))
            os.remove(f)
        except Exception:
            continue
    out = P_(work, 'sheets', f"covers-{team}{'-' + types.replace(',', '+') if types else ''}-{page}.jpg")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    sheet.save(out, quality=80)
    os.rmdir(tmp) if not os.listdir(tmp) else None
    print(out, f'({len(chunk)} of {len(ds)} designs; pages: {(len(ds) + 59) // 60})')


def cmd_status(work):
    designs = json.load(open(P_(work, 'designs.json')))
    created = os.listdir(P_(work, 'created')) if os.path.isdir(P_(work, 'created')) else []
    print(len(designs), 'designs;', len(created), 'products created')


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    cmd, work, args = sys.argv[1], sys.argv[2], sys.argv[3:]
    {'merge': lambda: cmd_merge(work, *args), 'sheet': lambda: cmd_sheet(work, *args), 'create': lambda: cmd_create(work, *args),
     'preview': lambda: cmd_preview(work, *args), 'list': lambda: cmd_list(work, *args),
     'covers': lambda: cmd_covers(work, *args), 'status': lambda: cmd_status(work)}[cmd]()


if __name__ == '__main__':
    main()
