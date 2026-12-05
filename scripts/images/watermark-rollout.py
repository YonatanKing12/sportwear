"""Watermark rollout (phase 2, owner approved V2 on 2026-11-30): the local half of the run.

The Shopify writes (fileCreate for the backups, fileUpdate for the photos) go through the Admin API, by whoever runs
this: the Shopify connector, or the store's Admin API app. This script does everything else, so nothing but media ids
and staged URLs ever needs to be typed into a mutation:

  plan <work>                 reads the public storefront (products.json, /products/<handle>.js) and writes
                              <work>/state.json: every photo to watermark, with its media id, product, position and file.
                              Skipped: photo 1 of every product (Google Merchant main image, until the Merchant step),
                              the supplier's close-ups (sw-detail-*) and the other real detail photos, and the
                              lifestyle scenes (sw-look-*), until a person-aware placement.
  prep <work> <n>             takes the next <n> products not done yet as one batch: downloads each photo from the CDN
                              as PNG (?format=png, pixel-identical to the original), writes the watermarked file
                              (scripts/images/watermark.py, V2, seed = media id), packs the originals into backup zips
                              of at most 18 MB, and records MD5 and SHA-256 of every original and every zip.
  stage <work> <slots.txt> <kind>
                              PUTs the batch's backup zips (kind=zip) or watermarked files (kind=wm, next group of up to
                              as many files as there are slots) to the staged-upload slots (one signed PUT URL per line,
                              reused between groups: a slot is only overwritten after Shopify has copied its file).
                              Prints the line to paste: for zips the fileCreate files, for photos the media ids in slot
                              order.
  verify-backups <work>       downloads each backup zip from cdn.shopify.com and checks its MD5. Photos are replaced only
                              after this passes.
  verify <work>               reads each product's /products/<handle>.js, follows the new ?v= of every photo of the
                              group and compares the CDN's pixels with the watermarked file. Marks them done or failed.
  status <work>               counts.
  zip-ids <work> <gid,gid,...> records the Shopify file GIDs that fileCreate returned for the batch's staged zips, in
                              the order of the ZIPS line. Photos are staged only once every zip has its GID.
  manifest <work> <out.json> [<secret map.json>]
                              updates the backup manifest (catalog/published/image-originals-2026-11-30.json) in place.
                              It holds Shopify file GIDs and hashes only, never a backup's file name or URL: the CDN URL
                              of a backup is public and would hand out the clean original. The GID -> URL map goes only
                              to <secret map.json> (scratchpad, never committed).

Rollback of one photo: resolve the backup's GID through the Admin API (node(id: <gid>) { ... on GenericFile { url } },
or MediaImage { image { url } } for a pilot file), download the zip, take the member, PUT it to a slot, then
fileUpdate { id, originalSource: <slot URL> }. Restoring straight from a CDN URL needs ?format=png, or the CDN hands
Shopify a JPEG (seen in the pilot).
"""
import concurrent.futures as cf
import hashlib
import importlib.util
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

STORE = 'https://sportwear.co.il'
CDN = 'https://cdn.shopify.com/s/files/1/0999/6746/7824/files/'
SKIP_REAL = re.compile(r'^sw-detail-|chest-detail\.|olive-badge|sw-gallery-', re.I)
# lifestyle scenes (people in the street, at the beach, in a cafe): the garment mask fills the frame, so the mark went
# mid-frame and the tiled text over faces and background. Left clean until a person-aware placement (30.11).
SKIP_LIFESTYLE = re.compile(r'^sw-look-', re.I)
ZIP_LIMIT = 18 * 1024 * 1024

_spec = importlib.util.spec_from_file_location('watermark', Path(__file__).with_name('watermark.py'))
wm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wm)


def get(url, tries=8):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'sw-rollout'}), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if i == tries - 1 or e.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(float(e.headers.get('Retry-After') or 0) or 3 * (i + 1))
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def load(work):
    return json.loads((Path(work) / 'state.json').read_text())


def save(work, st):
    p = Path(work) / 'state.json'
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    tmp.replace(p)


def fname(src):
    return src.split('?')[0].rsplit('/', 1)[1]


def plan(work):
    Path(work).mkdir(parents=True, exist_ok=True)
    products, page = [], 1
    while True:
        d = json.loads(get(f'{STORE}/products.json?limit=250&page={page}'))['products']
        if not d:
            break
        products += d
        page += 1

    cache = Path(work) / 'js'
    cache.mkdir(exist_ok=True)

    def media(p):
        c = cache / f"{p['handle']}.json"
        if not c.exists():
            c.write_bytes(get(f"{STORE}/products/{p['handle']}.js"))
        return p['handle'], json.loads(c.read_text())['media']

    with cf.ThreadPoolExecutor(3) as ex:
        js = dict(ex.map(media, products))
    photos, skipped = [], {'photo_1': 0, 'supplier_detail': 0, 'lifestyle': 0, 'not_image': 0}
    for p in products:
        for m in js[p['handle']]:
            if m['media_type'] != 'image':
                skipped['not_image'] += 1
                continue
            name = fname(m['src'])
            if m['position'] == 1:
                skipped['photo_1'] += 1
                continue
            if SKIP_REAL.search(name):
                skipped['supplier_detail'] += 1
                continue
            if SKIP_LIFESTYLE.search(name):
                skipped['lifestyle'] += 1
                continue
            photos.append(dict(media_id=m['id'], handle=p['handle'], position=m['position'], filename=name,
                               status='todo'))
    st = dict(created=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), products=len(products), skipped=skipped,
              photos=photos, batches=[])
    save(work, st)
    print('products', len(products), 'photos to watermark', len(photos), 'skipped', skipped)


def mark_done(work, ids, note):
    st = load(work)
    for ph in st['photos']:
        if ph['media_id'] in ids:
            ph['status'] = 'done'
            ph['note'] = note
    save(work, st)


def render_cached(work, ph):
    """Original from the CDN (?format=png, pixel-identical) and its watermarked file, cached under <work>/cache."""
    cache = Path(work) / 'cache'
    cache.mkdir(exist_ok=True)
    mid = ph['media_id']
    meta = cache / f'{mid}.json'
    if meta.exists():
        return json.loads(meta.read_text())
    raw = get(CDN + ph['filename'] + '?format=png')
    o = cache / f'{mid}.png'
    o.write_bytes(raw)
    img = Image.open(o)
    res, p = wm.render(img, 'v2', mid % (2 ** 32), False, ph['filename'])
    jpg = ph['filename'].lower().endswith(('.jpg', '.jpeg'))
    out = cache / (f'{mid}.wm.jpg' if jpg else f'{mid}.wm.png')
    if jpg:
        res.save(out, quality=92, optimize=True)
    else:
        res.save(out, optimize=True)
    px = np.asarray(img.convert('RGBA')).tobytes()
    info = dict(orig_md5=hashlib.md5(raw).hexdigest(), orig_sha256=hashlib.sha256(raw).hexdigest(),
                orig_bytes=len(raw), pixel_sha256=hashlib.sha256(px).hexdigest(), placement=p['kind'],
                wm_file=str(out), wm_md5=hashlib.md5(out.read_bytes()).hexdigest())
    meta.write_text(json.dumps(info))
    return info


def prerender(work):
    """Renders every photo still to do into the cache (run in the background; it never writes state.json)."""
    todo = [ph for ph in load(work)['photos'] if ph['status'] == 'todo']
    with cf.ThreadPoolExecutor(4) as ex:
        for i, _ in enumerate(ex.map(lambda ph: render_cached(work, ph), todo)):
            if i % 50 == 0:
                print(i, 'of', len(todo), flush=True)
    print('done', len(todo))


def prep(work, n):
    st = load(work)
    todo_handles = []
    for ph in st['photos']:
        if ph['status'] == 'todo' and ph['handle'] not in todo_handles:
            todo_handles.append(ph['handle'])
    handles = set(todo_handles[:n])
    batch_no = len(st['batches']) + 1
    bdir = Path(work) / f'b{batch_no:03d}'
    (bdir / 'orig').mkdir(parents=True, exist_ok=True)
    (bdir / 'wm').mkdir(exist_ok=True)
    items = [ph for ph in st['photos'] if ph['status'] == 'todo' and ph['handle'] in handles]

    def one(ph):
        return ph['media_id'], render_cached(work, ph)

    with cf.ThreadPoolExecutor(4) as ex:
        info = dict(ex.map(one, items))
    for mid, inf in info.items():  # zip members come straight from the cache (no second copy: disk is tight)
        if hashlib.md5((Path(work) / 'cache' / f'{mid}.png').read_bytes()).hexdigest() != inf['orig_md5']:
            sys.exit(f'cached original of {mid} does not match its MD5')
    # backup zips of at most ZIP_LIMIT bytes, unguessable names
    zips, cur, size = [], [], 0
    for ph in items:
        b = info[ph['media_id']]['orig_bytes']
        if cur and size + b > ZIP_LIMIT:
            zips.append(cur)
            cur, size = [], 0
        cur.append(ph)
        size += b
    if cur:
        zips.append(cur)
    zrecs = []
    for group in zips:
        name = f'swbk-{secrets.token_hex(12)}.zip'
        zp = bdir / name
        with zipfile.ZipFile(zp, 'w', zipfile.ZIP_STORED) as z:
            for ph in group:
                z.write(Path(work) / 'cache' / f"{ph['media_id']}.png", f"{ph['media_id']}.png")
        data = zp.read_bytes()
        zrecs.append(dict(name=name, md5=hashlib.md5(data).hexdigest(), bytes=len(data),
                          members=[ph['media_id'] for ph in group], verified=False, staged=None))
        for ph in group:
            ph['backup'] = dict(zip=name, member=f"{ph['media_id']}.png")
    for ph in items:
        ph.update(info[ph['media_id']])
        ph['status'] = 'prepared'
        ph['batch'] = batch_no
    st['batches'].append(dict(no=batch_no, handles=sorted(handles), zips=zrecs, photos=len(items)))
    save(work, st)
    print(f'batch {batch_no}: {len(handles)} products, {len(items)} photos, {len(zrecs)} zips '
          f'({sum(z["bytes"] for z in zrecs) / 2**20:.0f} MB)')


def put(path, url, ctype):
    r = subprocess.run(['curl', '-s', '-o', '/dev/null', '-w', '%{http_code}', '-X', 'PUT', '-H',
                        f'Content-Type: {ctype}', '--upload-file', str(path), url], capture_output=True, text=True)
    return r.stdout


def stage(work, slots_file, kind):
    st = load(work)
    slots = [s for s in Path(slots_file).read_text().split() if s]
    b = st['batches'][-1]
    bdir = Path(work) / f"b{b['no']:03d}"
    if kind == 'zip':
        zslots = [s for s in slots if s.split('?')[0].endswith('.zip')]
        if any(z['staged'] and not z['verified'] for z in b['zips']):
            sys.exit('staged zips are not verified yet: run verify-backups first')
        todo = [z for z in b['zips'] if not z['verified']][:len(zslots)]
        files = []
        for z, s in zip(todo, zslots):
            code = put(bdir / z['name'], s, 'application/zip')
            if code != '200':
                sys.exit(f'PUT {z["name"]}: {code}')
            z['staged'] = s.split('?')[0]
            files.append({'originalSource': z['staged'], 'filename': z['name'], 'contentType': 'FILE'})
        save(work, st)
        print(json.dumps(files))
        return
    pslots = [s for s in slots if not s.split('?')[0].endswith('.zip')]
    group = [ph for ph in st['photos'] if ph['status'] == 'prepared' and ph.get('batch') == b['no']]
    if any(not z['verified'] for z in b['zips']):
        sys.exit('backups of this batch are not verified yet')
    busy = {ph.get('slot') for ph in st['photos'] if ph['status'] == 'staged'}
    if busy:
        sys.exit(f'{len(busy)} slots still hold photos not verified yet: run verify first')
    used = {'png': [s for s in pslots if s.split('?')[0].endswith('.png')],
            'jpg': [s for s in pslots if s.split('?')[0].endswith('.jpg')]}
    out = []
    for ph in group:
        ext = 'jpg' if ph['wm_file'].endswith('.jpg') else 'png'
        if not used[ext]:
            continue
        s = used[ext].pop(0)
        code = put(ph['wm_file'], s, 'image/jpeg' if ext == 'jpg' else 'image/png')
        if code != '200':
            sys.exit(f'PUT {ph["media_id"]}: {code}')
        ph['status'] = 'staged'
        ph['slot'] = pslots.index(s)
        out.append((pslots.index(s), ph['media_id']))
    save(work, st)
    # one line per photo: media id and the slot's path under .../tmp/<shop>/files/ (for the fileUpdate input)
    for k, mid in sorted(out):
        print(mid, pslots[k].split('?')[0].split('/files/')[1])


def verify_backups(work):
    st = load(work)
    b = st['batches'][-1]
    for z in b['zips']:
        if z['verified']:
            continue
        try:
            data = get(CDN + z['name'])
            z['verified'] = hashlib.md5(data).hexdigest() == z['md5']
        except Exception as e:  # not processed yet
            z['error'] = str(e)[:80]
    save(work, st)
    print('zips verified', sum(z['verified'] for z in b['zips']), 'of', len(b['zips']))


def verify(work):
    st = load(work)
    staged = [ph for ph in st['photos'] if ph['status'] == 'staged']
    by_handle = {}
    for ph in staged:
        by_handle.setdefault(ph['handle'], []).append(ph)

    def check(handle):
        media = {m['id']: m for m in json.loads(get(f'{STORE}/products/{handle}.js'))['media']}
        res = []
        for ph in by_handle[handle]:
            m = media.get(ph['media_id'])
            if not m or m['position'] != ph['position']:
                res.append((ph['media_id'], 'failed', 'media id or position changed'))
                continue
            src = m['src'] if m['src'].startswith('http') else 'https:' + m['src']
            data = get(src + ('&' if '?' in src else '?') + 'format=png')
            a = np.asarray(Image.open(__import__('io').BytesIO(data)).convert('RGB')).astype(int)
            b = np.asarray(Image.open(ph['wm_file']).convert('RGB')).astype(int)
            d = int(abs(a - b).max()) if a.shape == b.shape else 999
            tol = 3 if ph['wm_file'].endswith('.jpg') else 0
            res.append((ph['media_id'], 'done' if d <= tol else 'staged', f'max pixel diff {d}; {src.split("/")[-1]}'))
        return res

    with cf.ThreadPoolExecutor(8) as ex:
        results = [r for rs in ex.map(check, by_handle) for r in rs]
    st = load(work)
    idx = {ph['media_id']: ph for ph in st['photos']}
    for mid, status, note in results:
        idx[mid]['status'] = status
        idx[mid]['verify'] = note
    save(work, st)
    from collections import Counter
    print(Counter(s for _, s, _ in results))
    pend = [f'{mid}:{n}' for mid, s, n in results if s != 'done']
    if pend:
        print('not yet:', ' '.join(pend[:10]))


def status(work):
    from collections import Counter
    st = load(work)
    print(Counter(ph['status'] for ph in st['photos']), 'batches', len(st['batches']))


def zip_ids(work, gids):
    st = load(work)
    b = st['batches'][-1]
    todo = [z for z in b['zips'] if z['staged'] and not z.get('gid')]
    if len(gids) != len(todo):
        sys.exit(f'{len(todo)} staged zips without a GID, {len(gids)} GIDs given')
    for z, g in zip(todo, gids):
        if not g.startswith('gid://shopify/GenericFile/'):
            sys.exit(f'not a GenericFile GID: {g}')
        z['gid'] = g
    save(work, st)
    print('zip GIDs recorded', len(gids))


def manifest(work, out, secret=None):
    """Upserts this run's rows into the committed manifest: GIDs and hashes, no backup file names or URLs."""
    st = load(work)
    p = Path(out)
    man = json.loads(p.read_text()) if p.exists() else dict(zips=[], photos=[])
    zip_gid = {}
    for b in st['batches']:
        for z in b['zips']:
            if not z.get('gid'):
                continue
            zip_gid[z['name']] = z['gid']
            row = dict(gid=z['gid'], md5=z['md5'], bytes=z['bytes'], members=len(z['members']), verified=z['verified'])
            man['zips'] = [r for r in man['zips'] if r['gid'] != z['gid']] + [row]
    rows = {r['media_id']: r for r in man['photos']}
    smap = {}
    for ph in st['photos']:
        if 'backup' not in ph or ph['backup']['zip'] not in zip_gid:
            continue
        mid = f"gid://shopify/MediaImage/{ph['media_id']}"
        gid = zip_gid[ph['backup']['zip']]
        rows[mid] = dict(media_id=mid, product_handle=ph['handle'], position=ph['position'],
                         source_file=ph['filename'], backup_file=gid, backup_member=ph['backup']['member'],
                         backup_kind='pixel-identical PNG from the CDN (?format=png), stored in a zip '
                                     '(Shopify generic file)',
                         md5=ph['orig_md5'], sha256=ph['orig_sha256'], pixel_sha256=ph['pixel_sha256'],
                         backup_verified=True, batch=ph['batch'],
                         status='watermarked' if ph['status'] == 'done' else ph['status'])
        smap[gid] = CDN + ph['backup']['zip']
    man['photos'] = list(rows.values())
    text = json.dumps(man, ensure_ascii=False, indent=1) + '\n'
    if re.search(r'swbk-[0-9a-f]{8,}|cdn\.shopify\.com/[^"]*swbk', text):
        sys.exit('refusing to write: a backup file name or URL would end up in the committed manifest')
    p.write_text(text)
    if secret:
        sp = Path(secret)
        old = json.loads(sp.read_text()) if sp.exists() else {}
        old.setdefault('zips', {}).update({g: dict(url=u) for g, u in smap.items()})
        sp.write_text(json.dumps(old, indent=1))
    print(len(man['photos']), 'photo rows,', len(man['zips']), 'zips')


def step(work, slots_file, batch_size):
    """One step of the run, whatever comes next: verify the photos in flight, then stage the next group of photos,
    or verify and stage the batch's backup zips, or prepare the next batch. Prints what to paste into the mutation:
    'ZIPS <json>' for fileCreate, or 'PHOTOS' and one '<media id> <slot path>' line per photo for fileUpdate."""
    import io
    import contextlib
    for _ in range(12):
        if not any(ph['status'] == 'staged' for ph in load(work)['photos']):
            break
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            verify(work)
        if not any(ph['status'] == 'staged' for ph in load(work)['photos']):
            break
        time.sleep(15)
    st = load(work)
    if any(ph['status'] == 'staged' for ph in st['photos']):
        sys.exit('photos still in flight: ' + ' '.join(str(ph['media_id']) for ph in st['photos']
                                                        if ph['status'] == 'staged'))
    b = st['batches'][-1] if st['batches'] else None
    if b and any(z['staged'] and not z['verified'] for z in b['zips']):
        for _ in range(12):
            with contextlib.redirect_stdout(io.StringIO()):
                verify_backups(work)
            b = load(work)['batches'][-1]
            if not any(z['staged'] and not z['verified'] for z in b['zips']):
                break
            time.sleep(10)
        if any(z['staged'] and not z['verified'] for z in b['zips']):
            sys.exit('backup zips not verified yet')
    if b and any(not z['verified'] for z in b['zips']):
        print('ZIPS', end=' ')
        stage(work, slots_file, 'zip')
        return
    if b and any(ph['status'] == 'prepared' for ph in load(work)['photos']):
        if any(not z.get('gid') for z in b['zips']):
            sys.exit('record the zips\' file GIDs first: zip-ids <work> <gid,...> (from the fileCreate result)')
        print('PHOTOS')
        stage(work, slots_file, 'wm')
        return
    st = load(work)
    if not any(ph['status'] == 'todo' for ph in st['photos']):
        print('ALL DONE')
        status(work)
        return
    with contextlib.redirect_stdout(io.StringIO()):
        prep(work, batch_size)
    b = load(work)['batches'][-1]
    print(f"BATCH {b['no']}: {len(b['handles'])} products, {b['photos']} photos", end='; ZIPS ')
    stage(work, slots_file, 'zip')


if __name__ == '__main__':
    cmd, *a = sys.argv[1:]
    {'plan': lambda: plan(a[0]), 'prep': lambda: prep(a[0], int(a[1])), 'stage': lambda: stage(a[0], a[1], a[2]),
     'verify-backups': lambda: verify_backups(a[0]), 'prerender': lambda: prerender(a[0]),
     'step': lambda: step(a[0], a[1], int(a[2]) if len(a) > 2 else 100), 'verify': lambda: verify(a[0]), 'status': lambda: status(a[0]),
     'manifest': lambda: manifest(a[0], a[1], a[2] if len(a) > 2 else None),
     'zip-ids': lambda: zip_ids(a[0], [g for g in a[1].split(',') if g]), 'mark-done': lambda: mark_done(a[0], set(map(int, a[1].split(','))), a[2])}[cmd]()
