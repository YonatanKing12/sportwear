"""Remakes of trial shots (catalog/image-trial), synchronous /v1/images/edits, same model and settings as the trial.
Usage: python3 scripts/images/trial-remake.py <fixes.json> <attempt-dir> [--work DIR]
fixes.json: [{"handle", "shot", "fix"}]; the fix note is appended to the trial prompt. One call per row (no retries
here: a second attempt is a separate run). Writes <attempt-dir>/<handle>__<shot>.jpg and <attempt-dir>/usage.jsonl.
The key comes from the same place as batch-trial.py and is never printed."""
import argparse, base64, importlib.util, json, os, re, time
from concurrent.futures import ThreadPoolExecutor

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('bt', os.path.join(here, 'batch-trial.py'))
bt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bt)

p = argparse.ArgumentParser()
p.add_argument('fixes')
p.add_argument('out')
p.add_argument('--work', default=os.path.join(bt.TRIAL, 'work'))
a = p.parse_args()
os.makedirs(a.out, exist_ok=True)
rows = {r['handle']: r for r in json.load(open(os.path.join(bt.TRIAL, 'trial-30.json')))}
cache = os.path.join(a.work, 'refs')
os.makedirs(cache, exist_ok=True)


def run(fix):
    row = rows[fix['handle']]
    refs = [u for u in row['supplier_photos'] if not bt.OUR_RENDER.search(u)][:bt.MAX_REFS]
    paths = [bt.fetch_ref(u, cache) for u in refs]
    body = {
        'model': bt.MODEL,
        'images': [{'image_url': bt.data_url(x)} for x in paths],
        'prompt': bt.prompts(row)[fix['shot']] + ' Correction: ' + fix['fix'],
        'quality': 'high', 'size': '1024x1024', 'output_format': 'jpeg', 'n': 1,
    }
    name = f"{fix['handle']}__{fix['shot']}"
    started = time.time()
    st, raw = bt.call('POST', '/images/edits', body)
    rec = {'custom_id': name, 'http': st, 'seconds': round(time.time() - started)}
    if st == 200:
        data = json.loads(raw)
        open(os.path.join(a.out, name + '.jpg'), 'wb').write(base64.b64decode(data['data'][0]['b64_json']))
        usage = data.get('usage') or {}
        det = usage.get('input_tokens_details') or {}
        rec['usage'] = {'input_text_tokens': det.get('text_tokens', 0), 'input_image_tokens': det.get('image_tokens', 0),
                        'output_tokens': usage.get('output_tokens', 0)}
    else:
        rec['error'] = raw[:400].decode(errors='replace')
    return rec


with ThreadPoolExecutor(max_workers=5) as pool, open(os.path.join(a.out, 'usage.jsonl'), 'a') as log:
    for rec in pool.map(run, json.load(open(a.fixes))):
        log.write(json.dumps(rec) + '\n')
        print(json.dumps({k: rec[k] for k in ('custom_id', 'http', 'seconds')}), flush=True)
