"""Image API trial through the OpenAI Batch API (/v1/images/edits), see catalog/image-trial/README.md.

The key is read from OPENAI_API_KEY or from the file in SW_OPENAI_KEY_FILE (default ~/.config/sportwear/openai.key,
chmod 600, outside the repo). It is never printed, logged or written anywhere else.

Steps (work dir default: catalog/image-trial/work, git-ignored by not being added):
  prep     download up to 4 supplier photos per product (our earlier renders are skipped), downscale them, and
           write requests.jsonl: one JSON /v1/images/edits body per photo, the references inline as base64 data URLs
           in `images: [{"image_url": ...}]` (file_id references in batch were reported failing with 401 in 2026).
           Sends nothing.
  key      check the key against GET /v1/models and that the model is listed. Prints only ok/fail and the status.
  submit   upload requests.jsonl (purpose=batch) and create the batch (24h window). --only N submits the first N lines
           (a probe); --skip N submits the rest. Every request is sent once: no retries (README).
  status   show the batch(es) state and counts.
  collect  download output/error files, write the JPEGs to catalog/image-trial/out/ and usage.json with costs.
"""
import argparse, base64, io, json, os, re, sys, time, urllib.error, urllib.request, uuid

from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
TRIAL = os.path.join(ROOT, 'catalog', 'image-trial')
API = 'https://api.openai.com/v1'
MODEL = os.environ.get('SW_IMAGE_MODEL', 'gpt-image-2.5-sunburst')
# Batch rates per 1M tokens (README): text input, image input, image output.
RATE = {'text_in': 2.50, 'image_in': 4.00, 'image_out': 15.00}
MAX_REFS = 4
REF_MAX_PX = 1024

OUR_RENDER = re.compile(r'(-model-studio|-model-front)\.jpg|/[^/]+\.png(\?|$)')


def key():
    k = os.environ.get('OPENAI_API_KEY', '').strip()
    if not k:
        path = os.path.expanduser(os.environ.get('SW_OPENAI_KEY_FILE', '~/.config/sportwear/openai.key'))
        if os.path.exists(path):
            k = open(path).read().strip()
    if not k:
        sys.exit('No key: set OPENAI_API_KEY or SW_OPENAI_KEY_FILE.')
    return k


def call(method, path, body=None, raw=None, ctype=None):
    headers = {'Authorization': f'Bearer {key()}'}
    data = None
    if body is not None:
        data, headers['Content-Type'] = json.dumps(body).encode(), 'application/json'
    elif raw is not None:
        data, headers['Content-Type'] = raw, ctype
    req = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


# ---------------------------------------------------------------- prompts

SET_TYPES = {'Tracksuit'}
FIDELITY = (
    ' Reproduce exactly the garment in the reference photos: the same colours and where they sit, the same club crest, '
    'brand logo and sponsor text in the same positions and sizes, the same stripes, piping, panels, zip type, hood, '
    'collar, cuffs and pockets. Copy all text and logos exactly as shown; never invent, add, improve or remove any. '
    'No player name, number or patch unless the references show it. If the references show several colourways, use '
    'the {colour} one. Photorealistic e-commerce photo, sharp fabric detail, no text overlays, no watermark.'
)


def person(row):
    if row['audience'] == 'kids':
        return 'a child of about 10 to 12 years old, an AI-generated person who does not resemble any real person'
    return 'an adult man, an AI-generated model who does not resemble any real person'


def outfit(row):
    if row['product_type'] in SET_TYPES or 'set' in row['handle']:
        return 'wearing the complete set from the references (top and matching pants), white sneakers'
    return 'wearing the garment from the references, with plain dark trousers and white sneakers'


def colour(row):
    # The handle ends with the colourway in English (e.g. "...-2024-25-navy-light-blue", "...-kids").
    words = re.sub(r'(-kids)?(-\d+)?$', '', row['handle']).split('-')
    tail = []
    for w in reversed(words):
        if re.fullmatch(r'\d+', w) or w in ('tracksuit', 'hoodie', 'jacket', 'windbreaker', 'coat', 'top', 'retro', 'zip'):
            break
        tail.insert(0, w)
    return ' '.join(tail) or 'titled'


def prompts(row):
    who, wear, fid = person(row), outfit(row), FIDELITY.format(colour=colour(row))
    flat_what = 'the top laid out with its matching pants below it' if row['product_type'] in SET_TYPES else 'the garment'
    return {
        'model-studio': (
            f'Full-length studio photo, front view, of {who}, standing relaxed with arms down, {wear}. Seamless light '
            'blue-grey studio backdrop, about #A9B4CA at the edges and lighter towards the floor, soft even lighting, '
            'whole body in frame from head to shoes.' + fid
        ),
        'model-front': (
            f'Studio photo, front view, of the same kind of model: {who}, {wear}. Framed from mid-thigh to just above '
            'the head, the garment filling most of the frame. Plain dark slate-grey studio backdrop (#5A6577), soft '
            'even lighting.' + fid
        ),
        'flat-front': (
            f'Flat-lay product photo of {flat_what} alone, front-on, perfectly symmetrical, no person, no mannequin, '
            'no hanger, no shadow, no props, on a plain #F4F4F4 background, centred, filling about 95% of the image '
            'height.' + fid
        ),
    }


# ---------------------------------------------------------------- prep

def fetch_ref(url, cache):
    name = re.sub(r'\?.*$', '', url.rsplit('/', 1)[-1])
    path = os.path.join(cache, name + '.jpg')
    if not os.path.exists(path):
        with urllib.request.urlopen(url, timeout=120) as r:
            img = Image.open(io.BytesIO(r.read())).convert('RGB')
        img.thumbnail((REF_MAX_PX, REF_MAX_PX))
        img.save(path, 'JPEG', quality=90)
    return path


def data_url(path):
    return 'data:image/jpeg;base64,' + base64.b64encode(open(path, 'rb').read()).decode()


def prep(args):
    rows = json.load(open(os.path.join(TRIAL, 'trial-30.json')))
    cache = os.path.join(args.work, 'refs')
    os.makedirs(cache, exist_ok=True)
    plan, lines = [], []
    for row in rows:
        refs = [u for u in row['supplier_photos'] if not OUR_RENDER.search(u)][:MAX_REFS]
        skipped = [u for u in row['supplier_photos'] if OUR_RENDER.search(u)]
        paths = [fetch_ref(u, cache) for u in refs]
        for shot, prompt in prompts(row).items():
            cid = f"{row['handle']}__{shot}"
            body = {
                'model': MODEL,
                'images': [{'image_url': data_url(p)} for p in paths],
                'prompt': prompt,
                'quality': 'high',
                'size': '1024x1024',
                'output_format': 'jpeg',
                'n': 1,
            }
            lines.append(json.dumps({'custom_id': cid, 'method': 'POST', 'url': '/v1/images/edits', 'body': body}))
        plan.append({'handle': row['handle'], 'refs': refs, 'skipped_own_renders': len(skipped)})
    with open(os.path.join(args.work, 'requests.jsonl'), 'w') as f:
        f.write('\n'.join(lines) + '\n')
    json.dump(plan, open(os.path.join(args.work, 'plan.json'), 'w'), indent=1, ensure_ascii=False)
    size = os.path.getsize(os.path.join(args.work, 'requests.jsonl'))
    print(f'{len(lines)} requests, {size / 1e6:.1f} MB, model {MODEL}; nothing sent.')


# ---------------------------------------------------------------- key / submit / status / collect

def check_key(args):
    st, body = call('GET', '/models')
    if st != 200:
        sys.exit(f'key check failed: HTTP {st}')
    ids = {m['id'] for m in json.loads(body)['data']}
    image_models = sorted(i for i in ids if 'image' in i)
    print(f'key ok (HTTP 200), {len(ids)} models; {MODEL} listed: {MODEL in ids}; image models: {image_models}')


def multipart(fields, fname, content):
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fname}"\r\n'
                 'Content-Type: application/jsonl\r\n\r\n'.encode() + content + b'\r\n')
    parts.append(f'--{b}--\r\n'.encode())
    return b''.join(parts), f'multipart/form-data; boundary={b}'


def submit(args):
    lines = open(os.path.join(args.work, 'requests.jsonl'), 'rb').read().splitlines()
    lines = lines[args.skip:]
    if args.only:
        lines = lines[:args.only]
    raw, ctype = multipart({'purpose': 'batch'}, 'requests.jsonl', b'\n'.join(lines) + b'\n')
    st, body = call('POST', '/files', raw=raw, ctype=ctype)
    if st != 200:
        sys.exit(f'upload failed: HTTP {st} {body[:400].decode(errors="replace")}')
    file_id = json.loads(body)['id']
    st, body = call('POST', '/batches', {'input_file_id': file_id, 'endpoint': '/v1/images/edits',
                                         'completion_window': '24h'})
    if st != 200:
        sys.exit(f'batch create failed: HTTP {st} {body[:400].decode(errors="replace")}')
    batch = json.loads(body)
    log = os.path.join(args.work, 'batches.json')
    ids = json.load(open(log)) if os.path.exists(log) else []
    ids.append(batch['id'])
    json.dump(ids, open(log, 'w'))
    print(f"batch {batch['id']} created with {len(lines)} requests, status {batch['status']}")


def batches(args):
    return json.load(open(os.path.join(args.work, 'batches.json')))


def status(args):
    for bid in batches(args):
        st, body = call('GET', f'/batches/{bid}')
        b = json.loads(body)
        print(bid, b['status'], b.get('request_counts'), (b.get('errors') or {}).get('data'))


def collect(args):
    out = os.path.join(TRIAL, 'out')
    os.makedirs(out, exist_ok=True)
    rows, tot = [], {'text_in': 0, 'image_in': 0, 'image_out': 0}
    for bid in batches(args):
        b = json.loads(call('GET', f'/batches/{bid}')[1])
        for kind in ('output_file_id', 'error_file_id'):
            if not b.get(kind):
                continue
            st, content = call('GET', f'/files/{b[kind]}/content')
            for line in content.decode().splitlines():
                rec = json.loads(line)
                resp = rec.get('response') or {}
                body = resp.get('body') or {}
                usage = body.get('usage') or {}
                det = usage.get('input_tokens_details') or {}
                u = {'text_in': det.get('text_tokens', 0), 'image_in': det.get('image_tokens', 0),
                     'image_out': usage.get('output_tokens', 0)}
                ok = resp.get('status_code') == 200 and body.get('data')
                if ok:
                    open(os.path.join(out, rec['custom_id'] + '.jpg'), 'wb').write(
                        base64.b64decode(body['data'][0]['b64_json']))
                for k in tot:
                    tot[k] += u[k]
                rows.append({'custom_id': rec['custom_id'], 'batch': bid,
                             'status': 'ok' if ok else 'failed', 'http': resp.get('status_code'),
                             'error': None if ok else (body.get('error') or rec.get('error')),
                             'usage': {'input_text_tokens': u['text_in'], 'input_image_tokens': u['image_in'],
                                       'output_tokens': u['image_out']},
                             'cost_usd': round(sum(u[k] * RATE[k] for k in u) / 1e6, 5)})
    cost = sum(tot[k] * RATE[k] for k in tot) / 1e6
    made = sum(r['status'] == 'ok' for r in rows)
    per = cost / made if made else None
    summary = {
        'model': MODEL, 'quality': 'high', 'size': '1024x1024', 'via': 'Batch API /v1/images/edits',
        'rates_per_1m_tokens_usd': RATE, 'requests': len(rows), 'images_made': made,
        'failed': len(rows) - made, 'tokens': {'input_text': tot['text_in'], 'input_image': tot['image_in'],
                                               'output': tot['image_out']},
        'total_cost_usd': round(cost, 4), 'cost_per_image_usd': round(per, 4) if per else None,
        'estimate_4000_images_usd': round(per * 4000, 2) if per else None,
        'estimate_note': 'cost per successful image, so failed requests that were billed are spread over the images made',
    }
    rows.sort(key=lambda r: r['custom_id'])
    json.dump({'summary': summary, 'requests': rows}, open(os.path.join(TRIAL, 'usage.json'), 'w'), indent=1,
              ensure_ascii=False)
    print(json.dumps(summary, indent=1))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('step', choices=['prep', 'key', 'submit', 'status', 'collect'])
    p.add_argument('--work', default=os.path.join(TRIAL, 'work'))
    p.add_argument('--only', type=int, default=0)
    p.add_argument('--skip', type=int, default=0)
    a = p.parse_args()
    os.makedirs(a.work, exist_ok=True)
    {'prep': prep, 'key': check_key, 'submit': submit, 'status': status, 'collect': collect}[a.step](a)
