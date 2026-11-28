"""Layered collection banners in the store (design/imagery/README.md, "Layered banners").

Each banner of design/imagery/kit-lineups.json has four files, made by scripts/images/kit-lineup.py --layers
(the shirts) and design/imagery/layered-mock/atmosphere-placeholder.py (a code-made atmosphere, until the
AI ones from the prompt pack replace it):
  <name>-atmo-desktop.jpg  -> sportwear.banner             (3072 x 614)
  <name>-atmo-mobile.jpg   -> sportwear.banner_mobile      (1440 x 810)
  <name>-shirts-desktop.png -> sportwear.banner_layer      (3072 x 614, transparent)
  <name>-shirts-mobile.png  -> sportwear.banner_layer_mobile (1440 x 810, transparent)
and goes on every collection the banner lists ("collections").

Steps (each one writes <state>, a JSON file, and reads it back on the next run):
  upload   checks the shop, creates the two layer definitions if missing, uploads the files to Content > Files
           (sw-layered-<name>-<part>) and waits until each is ready. Invisible on the storefront.
  set      reads every target collection's four metafields first (the before-values, kept in <state>), then sets
           them. Visible at once: the theme draws the layered banner.
  prune    deletes the files a re-upload replaced (state "replaced_files"), once no collection points at them.
  rollback puts the before-values back (deletes the metafields that had none).

  python3 scripts/images/layered-banners.py upload <assets_dir> <state.json> --token-file <token.json> [--names a,b]
  python3 scripts/images/layered-banners.py set <state.json> --token-file <token.json> [--names a,b] [--parts bg,layer]
  python3 scripts/images/layered-banners.py rollback <state.json> --token-file <token.json>

To swap in the AI atmospheres later: put <name>-atmo-*.jpg in a folder, `upload` them with --parts bg, then
`set --parts bg`; the shirts stay as they are.

The token file holds {"access_token": ...} for the store's Admin API app; it is read, never printed.
"""
import argparse
import json
import mimetypes
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SHOP = 'sfgzdp-1m.myshopify.com'
API = f'https://{SHOP}/admin/api/2025-10/graphql.json'
PARTS = {
    'bg': [('atmo-desktop.jpg', 'banner'), ('atmo-mobile.jpg', 'banner_mobile')],
    'layer': [('shirts-desktop.png', 'banner_layer'), ('shirts-mobile.png', 'banner_layer_mobile')],
}
DEFINITIONS = [
    ('banner_layer', 'Shirts layer', 'שכבת חולצות'),
    ('banner_layer_mobile', 'Phone shirts layer', 'שכבת חולצות לטלפון'),
]
KEYS = ['banner', 'banner_mobile', 'banner_layer', 'banner_layer_mobile']


class Admin:
    def __init__(self, token_file):
        self.token = json.loads(Path(token_file).read_text())['access_token']

    def __call__(self, query, variables=None):
        body = json.dumps({'query': query, 'variables': variables or {}}).encode()
        req = urllib.request.Request(API, data=body, headers={
            'Content-Type': 'application/json', 'X-Shopify-Access-Token': self.token})
        for attempt in range(5):
            try:
                out = json.loads(urllib.request.urlopen(req, timeout=120).read())
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(3 * (attempt + 1))
                continue
            if out.get('errors'):
                if any('THROTTLED' in json.dumps(e) for e in out['errors']) and attempt < 4:
                    time.sleep(5)
                    continue
                raise SystemExit(f"GraphQL errors: {json.dumps(out['errors'])[:800]}")
            return out['data']


def check_shop(admin):
    domain = admin('{ shop { myshopifyDomain } }')['shop']['myshopifyDomain']
    if domain != SHOP:
        raise SystemExit(f'connected to {domain}, not {SHOP}: stopping')
    return domain


def banners(names):
    cfg = json.loads((REPO / 'design/imagery/kit-lineups.json').read_text())
    out = [b for b in cfg['banners'] if not names or b['name'] in names]
    missing = set(names) - {b['name'] for b in out}
    if missing:
        raise SystemExit(f'not in kit-lineups.json: {sorted(missing)}')
    return out


def ensure_definitions(admin):
    have = admin('''{ metafieldDefinitions(first: 50, ownerType: COLLECTION, namespace: "sportwear") {
        nodes { id key } } }''')['metafieldDefinitions']['nodes']
    keys = {d['key']: d['id'] for d in have}
    made = {}
    for key, name, _he in DEFINITIONS:
        if key in keys:
            made[key] = {'id': keys[key], 'created': False}
            continue
        res = admin('''mutation($d: MetafieldDefinitionInput!) { metafieldDefinitionCreate(definition: $d) {
            createdDefinition { id key } userErrors { field message code } } }''', {'d': {
            'name': name, 'namespace': 'sportwear', 'key': key, 'ownerType': 'COLLECTION', 'type': 'file_reference',
            'description': 'The collection banner\'s shirts on a transparent background, drawn over the banner '
                           '(scripts/images/layered-banners.py).',
            'validations': [{'name': 'file_type_options', 'value': '["Image"]'}],
            'access': {'storefront': 'PUBLIC_READ'}}})['metafieldDefinitionCreate']
        if res['userErrors']:
            raise SystemExit(f'definition {key}: {res["userErrors"]}')
        made[key] = {'id': res['createdDefinition']['id'], 'created': True}
        print('definition', key, 'created')
    return made


def upload(admin, assets, state, names, parts, only_keys=None):
    check_shop(admin)
    state['definitions'] = ensure_definitions(admin)
    files = state.setdefault('files', {})
    todo = []
    for b in banners(names):
        for part in parts:
            for suffix, key in PARTS[part]:
                if only_keys and key not in only_keys:
                    continue
                path = Path(assets) / f"{b['name']}-{suffix}"
                if not path.exists():
                    raise SystemExit(f'missing {path}')
                todo.append((b['name'], key, path))
    for i in range(0, len(todo), 20):
        batch = todo[i:i + 20]
        inputs = [{'resource': 'IMAGE', 'filename': f'sw-layered-{p.name}', 'mimeType': mimetypes.guess_type(p.name)[0],
                   'httpMethod': 'PUT', 'fileSize': str(p.stat().st_size)} for _n, _k, p in batch]
        targets = admin('''mutation($i: [StagedUploadInput!]!) { stagedUploadsCreate(input: $i) {
            stagedTargets { url resourceUrl } userErrors { field message } } }''', {'i': inputs})['stagedUploadsCreate']
        if targets['userErrors']:
            raise SystemExit(f'staged uploads: {targets["userErrors"]}')
        sources = []
        for (name, key, path), target, inp in zip(batch, targets['stagedTargets'], inputs):
            code = subprocess.run(['curl', '-sS', '-o', '/dev/null', '-w', '%{http_code}', '-X', 'PUT',
                                   '-H', f'Content-Type: {inp["mimeType"]}', '--upload-file', str(path),
                                   target['url']], capture_output=True, text=True, check=True).stdout
            if not code.startswith('2'):
                raise SystemExit(f'upload {path.name}: HTTP {code}')
            sources.append({'originalSource': target['resourceUrl'], 'contentType': 'IMAGE',
                            'filename': inp['filename'], 'duplicateResolutionMode': 'APPEND_UUID',
                            'alt': ''})
        created = admin('''mutation($f: [FileCreateInput!]!) { fileCreate(files: $f) {
            files { id fileStatus } userErrors { field message code } } }''', {'f': sources})['fileCreate']
        if created['userErrors']:
            raise SystemExit(f'fileCreate: {created["userErrors"]}')
        for (name, key, path), f in zip(batch, created['files']):
            old = files.setdefault(name, {}).get(key)
            if old:  # a re-upload: the file it replaces is listed for deletion once nothing points at it
                state.setdefault('replaced_files', []).append(old['id'])
            files[name][key] = {'id': f['id'], 'file': path.name, 'filename': f'sw-layered-{path.name}'}
        print('uploaded', len(batch), 'files')
    wait_ready(admin, [files[n][k]['id'] for n, k, _p in todo])
    return state


def wait_ready(admin, ids):
    for _ in range(60):
        nodes = admin('''query($ids: [ID!]!) { nodes(ids: $ids) { ... on MediaImage { id fileStatus
            image { url width height } } } }''', {'ids': ids})['nodes']
        status = {n['id']: n['fileStatus'] for n in nodes if n}
        failed = [i for i, s in status.items() if s == 'FAILED']
        if failed:
            raise SystemExit(f'files failed: {failed}')
        if all(s == 'READY' for s in status.values()) and len(status) == len(ids):
            print('all', len(ids), 'files ready')
            return
        time.sleep(4)
    raise SystemExit('files not ready after 4 minutes')


def collection_ids(admin, handles):
    out = {}
    for h in handles:
        c = admin('query($h: String!) { collectionByIdentifier(identifier: { handle: $h }) { id } }',
                  {'h': h})['collectionByIdentifier']
        if not c:
            raise SystemExit(f'no collection {h}')
        out[h] = c['id']
    return out


def read_values(admin, ids):
    fields = ' '.join(f'{k}: metafield(namespace: "sportwear", key: "{k}") {{ id value }}' for k in KEYS)
    nodes = admin(f'query($ids: [ID!]!) {{ nodes(ids: $ids) {{ ... on Collection {{ id handle {fields} }} }} }}',
                  {'ids': list(ids)})['nodes']
    return {n['handle']: {k: (n[k] or {}).get('value') for k in KEYS} for n in nodes}


def set_values(admin, state, names, parts):
    check_shop(admin)
    keys = [key for part in parts for _s, key in PARTS[part]]
    targets = []
    for b in banners(names):
        if b['name'] not in state.get('files', {}):
            raise SystemExit(f"{b['name']}: not uploaded")
        for h in b.get('collections', [b['name']]):
            targets.append((b['name'], h))
    ids = collection_ids(admin, [h for _n, h in targets])
    before = read_values(admin, ids.values())
    state.setdefault('before', {})
    for h, vals in before.items():
        state['before'].setdefault(h, vals)  # the first run's values stay the rollback point
    metafields = []
    for name, h in targets:
        for key in keys:
            metafields.append({'ownerId': ids[h], 'namespace': 'sportwear', 'key': key, 'type': 'file_reference',
                               'value': state['files'][name][key]['id']})
    for i in range(0, len(metafields), 25):
        res = admin('''mutation($m: [MetafieldsSetInput!]!) { metafieldsSet(metafields: $m) {
            metafields { id } userErrors { field message code } } }''', {'m': metafields[i:i + 25]})['metafieldsSet']
        if res['userErrors']:
            raise SystemExit(f'metafieldsSet: {res["userErrors"]}')
    after = read_values(admin, ids.values())
    state.setdefault('after', {}).update(after)
    state['collections'] = {h: ids[h] for _n, h in targets} | state.get('collections', {})
    print('set', len(metafields), 'metafields on', len(targets), 'collections')
    return state


def rollback(admin, state):
    check_shop(admin)
    sets, deletes = [], []
    for h, vals in state['before'].items():
        cid = state['collections'][h]
        for key in KEYS:
            if vals.get(key):
                sets.append({'ownerId': cid, 'namespace': 'sportwear', 'key': key, 'type': 'file_reference',
                             'value': vals[key]})
            else:
                deletes.append({'ownerId': cid, 'namespace': 'sportwear', 'key': key})
    for i in range(0, len(sets), 25):
        res = admin('''mutation($m: [MetafieldsSetInput!]!) { metafieldsSet(metafields: $m) {
            userErrors { field message } } }''', {'m': sets[i:i + 25]})['metafieldsSet']
        if res['userErrors']:
            raise SystemExit(res['userErrors'])
    for i in range(0, len(deletes), 25):
        res = admin('''mutation($m: [MetafieldIdentifierInput!]!) { metafieldsDelete(metafields: $m) {
            userErrors { field message } } }''', {'m': deletes[i:i + 25]})['metafieldsDelete']
        if res['userErrors']:
            raise SystemExit(res['userErrors'])
    print('rolled back', len(sets), 'set,', len(deletes), 'deleted')


def prune(admin, state):
    """Deletes the files a re-upload replaced, once no target collection's metafield points at them."""
    check_shop(admin)
    old = state.get('replaced_files', [])
    if not old:
        print('nothing to prune')
        return
    used = {v for vals in read_values(admin, state['collections'].values()).values() for v in vals.values() if v}
    still = [i for i in old if i in used]
    if still:
        raise SystemExit(f'{len(still)} replaced files are still in use: run set first')
    res = admin('''mutation($ids: [ID!]!) { fileDelete(fileIds: $ids) { deletedFileIds userErrors { field message } } }''',
                {'ids': old})['fileDelete']
    if res['userErrors']:
        raise SystemExit(res['userErrors'])
    state.setdefault('deleted_files', [])
    if isinstance(state['deleted_files'], dict):
        state['deleted_files'] = state['deleted_files'].get('ids', [])
    state['deleted_files'] += res['deletedFileIds']
    state['replaced_files'] = [i for i in old if i not in res['deletedFileIds']]
    print('deleted', len(res['deletedFileIds']), 'replaced files')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('step', choices=['upload', 'set', 'prune', 'rollback'])
    ap.add_argument('paths', nargs='+', help='upload: <assets_dir> <state.json>; set/rollback: <state.json>')
    ap.add_argument('--token-file', required=True)
    ap.add_argument('--parts', default='bg,layer')
    ap.add_argument('--names', default='', help='comma-separated banner names (default: all)')
    ap.add_argument('--keys', default='', help='upload only these metafield keys, e.g. banner_layer_mobile')
    args = ap.parse_args()
    admin = Admin(args.token_file)
    parts = args.parts.split(',')
    names = [n for n in args.names.split(',') if n]
    state_path = Path(args.paths[-1])
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if args.step == 'upload':
        state = upload(admin, args.paths[0], state, names, parts, [k for k in args.keys.split(',') if k])
    elif args.step == 'set':
        state = set_values(admin, state, names, parts)
    elif args.step == 'prune':
        prune(admin, state)
    else:
        rollback(admin, state)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
