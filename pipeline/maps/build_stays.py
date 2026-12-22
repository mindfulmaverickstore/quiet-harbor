#!/usr/bin/env python3
"""Lists every named place to stay (hotel, hostel, guest house...) inside our published maps.

  python3 pipeline/maps/build_stays.py --ids chiangmai hanoi --parts /tmp/parts   # read these maps, one file of places per map
  python3 pipeline/maps/build_stays.py --merge /tmp/parts --out /tmp/stays        # join them into the files the app reads

The files are one per square degree, so a phone reads a few small files whatever map it uses, and maps that overlap (a city and its
country) don't list a hotel twice:
  stays/<lat>_<lon>.json   {"name": [...], "kind": [...], "lat": [...], "lon": [...]}   (gzipped)
Uploads nothing. With the storage keys set (as in build-stays.yml) it reads the maps straight from storage, else from the public
address. Needs: pip install pmtiles mapbox-vector-tile
"""
import argparse, collections, glob, gzip, json, math, os, subprocess, sys, tempfile, urllib.request
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_food_index as food  # reading a map's places, and one entry per place
import build_maps as bm

STAY_KINDS = {'hotel', 'hostel', 'guest_house', 'motel', 'apartment', 'chalet', 'resort', 'bed_and_breakfast', 'camp_site', 'caravan_site', 'alpine_hut'}


def download(pid, local):
    if bm.use_aws():
        r = subprocess.run(['aws', 's3', 'cp', f's3://{bm.BUCKET}/maps/{pid}/city.pmtiles', local, '--endpoint-url', bm.ENDPOINT, '--only-show-errors'], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(r.stderr.strip()[-200:])
        return
    req = urllib.request.Request(f'{bm.PUBLIC}/maps/{pid}/city.pmtiles', headers=bm.UA)
    with urllib.request.urlopen(req, timeout=120) as r, open(local, 'wb') as f:
        while chunk := r.read(8 << 20):
            f.write(chunk)


def read_map(pid, parts):
    with tempfile.TemporaryDirectory() as tmp:
        local = os.path.join(tmp, 'city.pmtiles')
        download(pid, local)
        rows = food.named_places(local, STAY_KINDS)
    with gzip.open(os.path.join(parts, f'{pid}.json.gz'), 'wt', encoding='utf-8') as g:
        json.dump(rows, g, ensure_ascii=False)
    return len(rows)


def try_map(pid, parts):
    for attempt in range(3):
        try:
            print(f'{pid}: {read_map(pid, parts)} places to stay', flush=True)
            return True
        except Exception as e:  # a missing or broken map must not stop the others
            print(f'{pid}: failed ({e})', flush=True)
    return False


def merge(parts, out):
    rows = []
    for path in sorted(glob.glob(os.path.join(parts, '*.json.gz'))):
        with gzip.open(path, 'rt', encoding='utf-8') as g:
            rows += [tuple(r) for r in json.load(g)]
    kept = food.merge_close(rows)
    squares = collections.defaultdict(list)
    for r in kept:
        squares[(math.floor(r[2]), math.floor(r[3]))].append(r)
    os.makedirs(out, exist_ok=True)
    for (lat, lon), list_ in squares.items():
        cols = {'name': [r[0] for r in list_], 'kind': [r[1] for r in list_], 'lat': [r[2] for r in list_], 'lon': [r[3] for r in list_]}
        with gzip.open(os.path.join(out, f'{lat}_{lon}.json'), 'wt', encoding='utf-8') as g:
            json.dump(cols, g, ensure_ascii=False, separators=(',', ':'))
    print(f'{len(rows)} read, {len(kept)} places to stay in {len(squares)} squares')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ids', nargs='+')
    ap.add_argument('--parts')
    ap.add_argument('--merge')
    ap.add_argument('--out')
    a = ap.parse_args()
    if a.merge:
        return merge(a.merge, a.out)
    os.makedirs(a.parts, exist_ok=True)
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        failed = [pid for pid, ok in zip(a.ids, pool.map(try_map, a.ids, [a.parts] * len(a.ids))) if not ok]
    if failed:
        sys.exit('failed: ' + ' '.join(failed))


if __name__ == '__main__':
    main()
