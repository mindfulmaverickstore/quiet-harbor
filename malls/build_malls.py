#!/usr/bin/env python3
"""The ready-made mall list (docs/mall-list-plan.md): which OpenStreetMap malls the app draws, and their outlines.

Usage:  python3 pipeline/build_malls.py --pbf thailand.osm.pbf [--pbf more.osm.pbf] --out dist

A build of the whole world runs in pieces: --parts writes what each extract holds, --merge joins those into the files.
        python3 pipeline/build_malls.py --pbf thailand.osm.pbf --parts parts
        python3 pipeline/build_malls.py --merge parts --out dist

Writes  <out>/malls/<lat>_<lon>.json   the malls to draw in each 1 degree square
        <out>/malls/index.json         the squares there are
        <out>/malls/names.json         every named mall, for the search box
        <out>/all-malls.csv            every mall seen, with why it was kept or left out

A supermarket or other single store is not a mall, however big and whatever it has inside (single_store).

A mall is kept when it has MIN_EATERIES places to eat inside, or a building of MIN_AREA_M2 or more. A department store
counts as one when it has MIN_STORE_EATERIES places to eat inside, and whatever is on the hand-made list
(docs/extra-malls.csv, for well-known ones the counting misses) is always kept, and takes the list's names where it has none
(an `english` column there replaces whatever English name OpenStreetMap holds). Every mall tagged in
the file ends up in all-malls.csv: one with no shape of its own (mapped as a group of parts, or an outline that does not
close) is drawn from its members, else placed as a point. Coordinates are [longitude, latitude], as map drawing wants them. The OpenStreetMap file comes from download.geofabrik.de.
A kept mall with no name:en whose name is in Thai, Greek or Cyrillic letters gets the same spelling in our letters as the
map gives such names (maps/add_latin_names.py). Other names (Chinese, Japanese, Korean, Arabic...) stay as written, as on
the map: no English is made up for them. Where OpenStreetMap holds another Latin spelling of its own, that is used, and a
chain in CHAINS gets the English name it uses itself, with the rest left as written ("AEON Mall 春日部").
Needs: pip install osmium pythainlp
"""
import argparse
import csv
import glob
import gzip
import importlib.util
import json
import math
import os
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "maps")]
from add_latin_names import latin  # noqa: E402
from latin_names import CYRILLIC_LANGUAGE, is_latin, osm_latin  # noqa: E402

EATERY = {"restaurant", "cafe", "fast_food", "bar", "pub", "ice_cream", "food_court", "biergarten"}
MIN_EATERIES = 3
MIN_AREA_M2 = 8000
# A department store is one company, so it takes more food than a mall to count as one.
MIN_STORE_EATERIES = 5
HAND_LIST = os.path.join(HERE, "..", "docs", "extra-malls.csv")
# The country of a Geofabrik extract, by the start of the file's name, where how Cyrillic is spelt depends on it.
EXTRACT_COUNTRY = {
    "ukraine": "UA", "belarus": "BY", "bulgaria": "BG", "serbia": "RS", "montenegro": "ME", "bosnia-herzegovina": "BA",
    "kosovo": "XK", "macedonia": "MK", "kazakhstan": "KZ", "kyrgyzstan": "KG", "tajikistan": "TJ", "mongolia": "MN",
}
# A chain's own name in English, as the company writes it. Not translations: only the chain's name is swapped in a mall that
# has no English name, and the rest stays as written.
CHAINS = {
    # Japanese
    "イオンモール": "AEON Mall", "イオンタウン": "AEON Town", "イオンスタイル": "AEON Style", "イオンレイクタウン": "AEON LakeTown",
    "イオンフードスタイル": "AEON Food Style", "イオン": "AEON", "ららぽーと": "LaLaport", "ラゾーナ": "LAZONA",
    "パルコシティ": "PARCO CITY", "パルコ": "PARCO", "ルミネエスト": "LUMINE EST", "ルミネ": "LUMINE", "アトレ": "atré",
    "アリオ": "Ario", "イトーヨーカドー": "Ito-Yokado", "ドン・キホーテ": "Don Quijote", "ドンキホーテ": "Don Quijote",
    "ゆめタウン": "youme Town", "アピタ": "Apita", "ピアゴ": "Piago", "アル・プラザ": "Al Plaza", "アルプラザ": "Al Plaza",
    "フジグラン": "Fuji Grand", "西友": "Seiyu", "ダイエー": "Daiei", "マルイ": "Marui", "丸井": "Marui", "そごう": "Sogo",
    "高島屋": "Takashimaya", "髙島屋": "Takashimaya", "三越": "Mitsukoshi", "伊勢丹": "Isetan", "藤井大丸": "Fujii Daimaru",
    "大丸": "Daimaru", "松坂屋": "Matsuzakaya", "阪急百貨店": "Hankyu Department Store", "阪急": "Hankyu",
    "阪神百貨店": "Hanshin Department Store", "阪神": "Hanshin", "近鉄百貨店": "Kintetsu Department Store", "近鉄": "Kintetsu",
    "東急百貨店": "Tokyu Department Store", "東急プラザ": "Tokyu Plaza", "東急スクエア": "Tokyu Square", "東急": "Tokyu", "西武百貨店": "Seibu Department Store", "西武": "Seibu",
    "東武百貨店": "Tobu Department Store", "東武": "Tobu", "京王百貨店": "Keio Department Store", "京王": "Keio",
    "小田急百貨店": "Odakyu Department Store", "小田急": "Odakyu", "コストコ": "Costco",
    # Chinese (simplified and traditional)
    "永旺梦乐城": "AEON Mall", "永旺夢樂城": "AEON Mall", "永旺": "AEON", "万达广场": "Wanda Plaza", "萬達廣場": "Wanda Plaza",
    "万象城": "MixC", "萬象城": "MixC", "大悦城": "Joy City", "大悅城": "Joy City", "来福士广场": "Raffles City",
    "來福士廣場": "Raffles City", "太古里": "Taikoo Li", "新光三越": "Shin Kong Mitsukoshi", "家乐福": "Carrefour",
    "家樂福": "Carrefour", "沃尔玛": "Walmart", "沃爾瑪": "Walmart", "宜家": "IKEA",
    # Korean
    "롯데백화점": "Lotte Department Store", "롯데월드몰": "Lotte World Mall", "롯데몰": "Lotte Mall", "롯데": "Lotte",
    "현대백화점": "Hyundai Department Store", "현대프리미엄아울렛": "Hyundai Premium Outlets",
    "신세계백화점": "Shinsegae Department Store", "신세계": "Shinsegae", "스타필드": "Starfield", "갤러리아": "Galleria",
    "홈플러스": "Homeplus", "이마트": "E-Mart", "AK플라자": "AK Plaza",
}


def _chain_pattern(name):
    """A katakana or Korean name must not start in the middle of a word: "ライオン" (lion) is not "イオン" (AEON)."""
    if "ァ" <= name[0] <= "ヴ":
        return "(?<![ァ-ヴー])" + re.escape(name)
    if "가" <= name[0] <= "힣":
        return "(?<![가-힣])" + re.escape(name)
    return re.escape(name)


# Longest first, so that "イオンモール" is not read as "イオン" followed by "モール".
_CHAIN = re.compile("|".join(map(_chain_pattern, sorted(CHAINS, key=len, reverse=True))))

# Supermarkets and other single stores, often tagged shop=mall, are not malls (decided 29 Dec 2026). A name that is only the
# store's (with a word for its kind of shop) is one store.
STORE_NAMES = (
    "aldi", "auchan", "bodega aurrera", "bunnings", "canadian tire", "carrefour", "chedraui", "costco", "d-mart", "dmart",
    "e.leclerc", "easy", "edeka", "eurospar", "éxito", "giant", "home depot", "homeplus", "hyper u", "ikea", "intermarché",
    "interspar", "jumbo", "kaufland", "kmart", "leclerc", "leroy merlin", "lidl", "lotte mart", "lulu hypermarket",
    "metro", "rewe", "sam's club", "sodimac", "soriana", "spar", "super u", "target", "walmart", "wal-mart", "ашан",
    "лента", "лента24", "магнит", "о'кей", "перекресток", "пятерочка", "пятёрочка", "イトーヨーカドー", "沃尔玛",
    "沃尔玛购物广场", "家乐福", "好市多",
)
STORE_FORMATS = ("supercenter", "supercentre", "superstore", "hypermarket", "hypermart", "extra", "planet", "express",
                 "market", "city", "drive", "híper", "et drive", "center")
# These store names are one store also with a branch name after them ("Big C Rama 4"), unless the name says it is a mall.
STORE_BRANCHES = ("big c", "บิ๊กซี", "tesco lotus", "tesco extra", "lotus's", "โลตัส", "เทสโก้", "e-mart", "emart", "이마트",
                  "롯데마트", "홈플러스", "コストコ", "大润发", "大潤發", "沃尔玛", "永辉超市", "e.leclerc", "walmart")
# "Centre"-type words that make a chain's name a mall of its own only for these: elsewhere "REWE Center" is the store.
CENTRE_IS_STORE = ("rewe",)
# Words that say the name is a kind of food shop, whoever's it is.
STORE_WORDS = re.compile("super ?market|hyper ?market|hipermercado|supermercado|hypermarché|supermarché|superstore|"
                         "supercent(?:er|re)|超市|スーパーセンター|スーパーマーケット|гипермаркет|супермаркет|(?<!스)마트|"
                         "هايبر ?ماركت|سوبر ?ماركت|ซูเปอร์", re.I)
# Words that say it is a mall all the same (looked for once the words above are taken out).
MALL_WORDS = re.compile("mall|plaza|place|cent(?:re|er)|shopping|galleria|arcade|モール|ショッピング|쇼핑|타운|몰|مول|"
                        "广场|廣場|购物中心|тц|торгов|ศูนย์การค้า|พลาซ่า|มอลล์", re.I)

# A mall mapped as a single point with no building around it: places to eat this close count as inside.
NODE_NEAR_M = 50
# The same name this close together is the same mall mapped twice.
SAME_NAME_M = 150
# A mall drawn as its whole grounds: the buildings on it are outlined (sheds and kiosks smaller than this are not), unless
# they cover less than this share of the grounds, which means the drawn area is the mall itself.
MIN_BUILDING_M2 = 200
MIN_COVERAGE = 0.05
SIMPLIFY_M = 1.5
CELL = 200  # grid cells per degree (about 500 m), to find what is near a mall


# ---- geometry (a ring is a list of (lon, lat), first point repeated at the end) ----

def metres(lat):
    """Metres in one degree of longitude and of latitude."""
    return 111320 * math.cos(math.radians(lat)), 110574


def distance(a, b):
    kx, ky = metres((a[1] + b[1]) / 2)
    return math.hypot((a[0] - b[0]) * kx, (a[1] - b[1]) * ky)


def area(ring):
    kx, ky = metres(ring[0][1])
    ox, oy = ring[0]
    return abs(sum((a[0] - ox) * kx * (b[1] - oy) * ky - (b[0] - ox) * kx * (a[1] - oy) * ky
                   for a, b in zip(ring, ring[1:]))) / 2


def in_ring(ring, p):
    inside = False
    for a, b in zip(ring, ring[1:]):
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
    return inside


def in_any(rings, p):
    return any(in_ring(r, p) for r in rings)


def bbox(ring):
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def centroid(ring):
    ox, oy = ring[0]
    a = cx = cy = 0.0
    for p, q in zip(ring, ring[1:]):
        x1, y1, x2, y2 = p[0] - ox, p[1] - oy, q[0] - ox, q[1] - oy
        f = x1 * y2 - x2 * y1
        a += f
        cx += (x1 + x2) * f
        cy += (y1 + y2) * f
    if not a:
        return ring[0]
    return ox + cx / (3 * a), oy + cy / (3 * a)


def label_point(ring):
    """A point inside the ring for the icon: the centre, or (for an L or U shape) the middle of the widest part across it."""
    c = centroid(ring)
    if in_ring(ring, c):
        return c
    xs = sorted(a[0] + (b[0] - a[0]) * (c[1] - a[1]) / (b[1] - a[1])
                for a, b in zip(ring, ring[1:]) if (a[1] > c[1]) != (b[1] > c[1]))
    spans = [(xs[i + 1] - xs[i], (xs[i] + xs[i + 1]) / 2) for i in range(0, len(xs) - 1, 2)]
    return (max(spans)[1], c[1]) if spans else ring[0]


def simplify(ring, tolerance=SIMPLIFY_M):
    """Douglas-Peucker: drops points that are within tolerance metres of the line without them."""
    if len(ring) <= 5:
        return ring
    kx, ky = metres(ring[0][1])
    pts = [((p[0] - ring[0][0]) * kx, (p[1] - ring[0][1]) * ky) for p in ring]
    # A closed ring: split it at the point furthest from the start, so there are two open lines.
    far = max(range(len(pts)), key=lambda i: math.hypot(*pts[i]))
    keep = {0, far, len(pts) - 1}
    stack = [(0, far), (far, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (ax, ay), (bx, by) = pts[i], pts[j]
        length = (bx - ax) ** 2 + (by - ay) ** 2
        worst, at = 0.0, None
        for k in range(i + 1, j):
            x, y = pts[k]
            t = max(0.0, min(1.0, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / length)) if length else 0.0
            d = math.hypot(x - ax - t * (bx - ax), y - ay - t * (by - ay))
            if d > worst:
                worst, at = d, k
        if worst > tolerance:
            keep.add(at)
            stack += [(i, at), (at, j)]
    out = [ring[i] for i in sorted(keep)]
    return out if len(out) >= 4 else ring


class Grid:
    """Finds what is near a place without looking at everything."""

    def __init__(self):
        self.cells = defaultdict(list)

    @staticmethod
    def span(box):
        w, s, e, n = box
        return [(x, y) for x in range(math.floor(w * CELL), math.floor(e * CELL) + 1)
                for y in range(math.floor(s * CELL), math.floor(n * CELL) + 1)]

    def add(self, box, item):
        for c in self.span(box):
            self.cells[c].append(item)

    def near(self, box):
        seen = {}
        for c in self.span(box):
            for item in self.cells.get(c, ()):
                seen[id(item)] = item
        return list(seen.values())


def around(p, m):
    kx, ky = metres(p[1])
    return p[0] - m / kx, p[1] - m / ky, p[0] + m / kx, p[1] + m / ky


def mall_box(mall):
    if mall["rings"]:
        boxes = [bbox(r) for r in mall["rings"]]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
    return around(mall["point"], NODE_NEAR_M)


# ---- reading the OpenStreetMap file ----

def in_use(tags):
    return tags.get("disused") != "yes" and tags.get("abandoned") != "yes" and tags.get("building") != "construction"


def is_mall(tags):
    return tags.get("shop") == "mall" and in_use(tags)


def is_store(tags):
    return tags.get("shop") == "department_store" and in_use(tags)


def read_hand_list(path):
    """{"w123": (name, english)} from rows of osm,name,note,english, where osm reads way/123 as in an openstreetmap.org
    address. english is mostly left empty."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = [(row["osm"].split("/"), row["name"], row.get("english") or "") for row in csv.DictReader(f)]
    return {kind[0] + str(int(number)): (name, english) for (kind, number), name, english in rows}


def name_from_list(m, listed):
    """Marks a mall that is on the hand-made list and gives it the list's names."""
    if m["id"] not in listed:
        return
    m["listed"] = True
    name, english = listed[m["id"]]
    if not m["name"]:
        m["name"] = name
    elif not m["en"] and name != m["name"]:
        m["en"] = name  # the list's name serves as the English one where OpenStreetMap has none
    if english:
        m["en"] = english if english != m["name"] else None


def is_eatery(tags):
    return tags.get("amenity") in EATERY or tags.get("shop") == "bakery"


def join_lines(lines):
    """Closed rings made from lines: closed ones as they are, open pieces joined end to end (what stays open is dropped)."""
    rings = [line for line in lines if len(line) >= 4 and line[0] == line[-1]]
    open_lines = [list(line) for line in lines if len(line) >= 2 and line[0] != line[-1]]
    while open_lines:
        ring = open_lines.pop()
        while ring[0] != ring[-1]:
            for i, line in enumerate(open_lines):
                if ring[-1] in (line[0], line[-1]):
                    ring += line[1:] if line[0] == ring[-1] else line[-2::-1]
                    del open_lines[i]
                    break
            else:
                break
        if len(ring) >= 4 and ring[0] == ring[-1]:
            rings.append(ring)
    return rings


def member_shape(members, ways):
    """What to draw for a mall with no shape of its own. members: [(type, ref, role)]; ways: {id: {"line", "tags"}}.
    Returns (kind, rings, point): an outline where the members give one, else a point among them."""
    mine = [(ways[ref], role) for type_, ref, role in members
            if type_ == "w" and ref in ways and ways[ref]["tags"].get("amenity") != "parking"]
    chosen = [w for w, role in mine if role == "outline"] or [w for w, _ in mine]
    built = [w for w in chosen if w["tags"].get("building", "no") != "no"]
    rings = join_lines([w["line"] for w in built or chosen])
    if rings:
        return "building" if built else "grounds", rings, None
    points = [p for w in chosen for p in w["line"]]
    if not points:
        return "node", None, None
    return "node", None, (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))


def outer_rings(obj):
    rings = [[(n.lon, n.lat) for n in ring] for ring in obj.outer_rings()]
    return [r for r in rings if len(r) >= 4]


def mall_entry(key, tags, kind, rings, point):
    name, english = tags.get("name"), tags.get("name:en")
    return {"id": key, "name": name or english or "", "en": english if english and english != name else None,
            "latin": osm_latin(dict(tags)), "kind": kind, "rings": rings, "point": point}


def read_places(path):
    """Every mall, department store and place to eat in the file. Third value: tagged malls with no shape, not yet in the
    first."""
    import osmium
    keys = osmium.filter.KeyFilter("shop", "amenity")
    malls, eateries, tagged, drawn = [], [], {}, set()
    for obj in osmium.FileProcessor(path).with_areas(keys).with_filter(keys):
        tags = obj.tags
        mall, eats = is_mall(tags), is_eatery(tags)
        store = obj.is_area() and is_store(tags)
        if not (mall or eats or store):
            continue
        rings, point = None, None
        if obj.is_node():
            point = (obj.location.lon, obj.location.lat)
            key = f"n{obj.id}"
        elif obj.is_area():
            rings = outer_rings(obj)
            if not rings:
                continue
            key = f"{'w' if obj.from_way() else 'r'}{obj.orig_id()}"
        else:
            # The way or relation itself. Its area, if it makes one, comes separately; note it in case it does not.
            if mall and obj.is_way():
                tagged[f"w{obj.id}"] = {"tags": dict(tags), "members": [("w", obj.id, "")]}
            elif mall:
                tagged[f"r{obj.id}"] = {"tags": dict(tags), "members": [(m.type, m.ref, m.role) for m in obj.members]}
            continue
        if eats:
            eateries.append(point or centroid(rings[0]))
        if mall or store:
            kind = "node" if obj.is_node() else "building" if tags.get("building", "no") != "no" else "grounds"
            malls.append({**mall_entry(key, tags, kind, rings, point), "store": store})
            drawn.add(key)
    return malls, eateries, {k: v for k, v in tagged.items() if k not in drawn}


def add_listed(path, listed, malls, shapeless):
    """Hand-listed places that no tag brought in (a "retail building", say), to be read by their number."""
    import osmium
    missing = listed.keys() - {m["id"] for m in malls} - shapeless.keys()
    for key in missing:
        if key[0] == "w":
            shapeless[key] = {"tags": None, "members": [("w", int(key[1:]), "")]}
    relations = {int(key[1:]) for key in missing if key[0] == "r"}
    if relations:
        for r in osmium.FileProcessor(path, osmium.osm.RELATION).with_filter(osmium.filter.IdFilter(relations)):
            shapeless[f"r{r.id}"] = {"tags": dict(r.tags), "members": [(m.type, m.ref, m.role) for m in r.members]}


def read_shapeless(path, shapeless):
    """Malls with no shape of their own, drawn from their members (or placed as a point). Second value: nowhere at all."""
    import osmium
    wanted = {ref for m in shapeless.values() for type_, ref, _ in m["members"] if type_ == "w"}
    ways = {}
    if wanted:
        reader = (osmium.FileProcessor(path).with_locations()
                  .with_filter(osmium.filter.EntityFilter(osmium.osm.WAY)).with_filter(osmium.filter.IdFilter(wanted)))
        for obj in reader:
            ways[obj.id] = {"line": [(n.lon, n.lat) for n in obj.nodes if n.location.valid()], "tags": dict(obj.tags)}
    malls, lost = [], []
    for key, m in shapeless.items():
        tags = m["tags"]
        if tags is None:  # a way from the hand list
            way = ways.get(m["members"][0][1])
            if not way:
                continue  # it is in another extract
            tags = way["tags"]
        kind, rings, point = member_shape(m["members"], ways)
        if not rings and not point:
            lost.append((key, tags.get("name", "")))
            continue
        entry = mall_entry(key, tags, kind, rings, point)
        entry["parts"] = [f"w{ref}" for type_, ref, _ in m["members"] if type_ == "w" and f"w{ref}" != key]
        malls.append(entry)
    return malls, lost


def read_buildings(path, malls):
    """The building outlines near a mall that needs them (a point, or grounds)."""
    import osmium
    wanted = Grid()
    for m in malls:
        if m["kind"] != "building":
            wanted.add(mall_box(m), m)
    buildings = Grid()
    keys = osmium.filter.KeyFilter("building")
    reader = (osmium.FileProcessor(path).with_areas(keys)
              .with_filter(osmium.filter.EntityFilter(osmium.osm.AREA)).with_filter(keys))
    for obj in reader:
        if obj.tags.get("building") == "no":
            continue
        for ring in outer_rings(obj):
            box = bbox(ring)
            if wanted.near(box):
                buildings.add(box, {"ring": ring, "area": area(ring)})
    return buildings


# ---- deciding ----

def shape(mall, buildings):
    """Sets the outline to draw and the size that counts."""
    if mall["kind"] == "building":
        mall["outline"] = mall["rings"]
        mall["area"] = sum(area(r) for r in mall["rings"])
        return
    near = buildings.near(mall_box(mall))
    if mall["kind"] == "node":
        holding = [b for b in near if in_ring(b["ring"], mall["point"])]
        best = max(holding, key=lambda b: b["area"]) if holding else None
        mall["outline"] = [best["ring"]] if best else []
        mall["area"] = best["area"] if best else 0
        return
    on_it = [b for b in near if b["area"] >= MIN_BUILDING_M2 and in_any(mall["rings"], centroid(b["ring"]))]
    grounds = sum(area(r) for r in mall["rings"])
    if sum(b["area"] for b in on_it) >= MIN_COVERAGE * grounds:
        mall["outline"] = [b["ring"] for b in on_it]
        # The largest building, not the whole lot: a row of small shops round a car park is not a big mall.
        mall["area"] = max(b["area"] for b in on_it)
    else:
        mall["outline"] = mall["rings"]
        mall["area"] = grounds


def count_eateries(mall, eateries):
    """eateries: a Grid of {"at": point}. Inside the mall's own area; for a point, inside its building, else close by."""
    rings = mall["rings"] or mall["outline"]
    if rings:
        return sum(1 for e in eateries.near(mall_box({"rings": rings})) if in_any(rings, e["at"]))
    return sum(1 for e in eateries.near(mall_box(mall)) if distance(e["at"], mall["point"]) <= NODE_NEAR_M)


def place_label(mall):
    if mall["point"]:
        return mall["point"]
    return label_point(max(mall["outline"], key=area))


def judge(mall):
    if mall.get("listed"):
        mall["kept"], mall["why"] = True, "on the hand-made list"
        return
    if mall.get("store"):
        mall["kept"] = mall["eateries"] >= MIN_STORE_EATERIES
        mall["why"] = "department store with food" if mall["kept"] else "department store without enough food"
        return
    by_food, by_size = mall["eateries"] >= MIN_EATERIES, mall["area"] >= MIN_AREA_M2
    mall["kept"] = by_food or by_size
    mall["why"] = "eateries and size" if by_food and by_size else "eateries" if by_food else "size" if by_size else "too few eateries, too small"


def dedupe(malls):
    """Drops the same mall mapped twice, and the parts of a mall that are tagged as malls of their own."""
    # A group whose parts are malls in their own right, and drawn, adds nothing.
    drawn = {m["id"] for m in malls if m["kept"]}
    covered = {m["id"] for m in malls if drawn.intersection(m.get("parts", ()))}
    for m in malls:
        if m["id"] in covered:
            m["kept"], m["why"] = False, "listed by its parts"
    seen = Grid()
    # Areas before points, the biggest first: each later one is checked against what is already there.
    for m in sorted((m for m in malls if m["id"] not in covered), key=lambda m: (m["kind"] == "node", -m["area"])):
        for k in seen.near(around(m["at"], 1500)):
            rings = k["rings"] or k["outline"]
            same_name = m["name"] and m["name"].casefold() == k["name"].casefold()
            if m["kind"] == "node" and rings and in_any(rings, m["at"]):
                why = "same mall"
            elif same_name and distance(m["at"], k["at"]) <= SAME_NAME_M:
                why = "same mall"
            # An unnamed outline round a named mall is that mall drawn twice: it takes the name.
            elif m["name"] and not k["name"] and rings and in_any(k["outline"] or rings, m["at"]):
                why = "same mall"
            elif k["kept"] and rings and m["area"] <= k["area"] and in_any(k["outline"] or rings, m["at"]):
                why = "part of"
            else:
                continue
            if why == "same mall":
                # Names are only borrowed for the same name or none: a market inside ICONSIAM must not rename it.
                if not k["name"]:
                    k["name"], k["en"] = m["name"], m["en"]
                elif same_name:
                    k["en"] = k["en"] or m["en"]
                if m["kept"] and not k["kept"]:
                    k["kept"], k["why"] = True, m["why"]
            m["kept"], m["why"] = False, f"{why} {k['name'] or k['id']}"
            break
        else:
            seen.add(mall_box(m), m)


def chain_name(name):
    """The name with a chain's own English name where its local one stood, or None when no chain is in it."""
    swapped, found = _CHAIN.subn(lambda m: f" {CHAINS[m.group()]} ", name)
    if not found:
        return None
    # A name already written both ways ("AEON イオン") is not said twice.
    return re.sub(r"(?i)\b(\w+)(\s+\1\b)+", r"\1", " ".join(swapped.split()))


def single_store(name):
    """True when the name says this is one store, not a mall."""
    text = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
    if not text:
        return False
    if text in STORE_NAMES:
        return True
    for store in STORE_NAMES:
        if text.startswith(store + " ") and text[len(store) + 1:] in STORE_FORMATS:
            return text[len(store) + 1:] != "center" or store in CENTRE_IS_STORE
    branch = next((s for s in STORE_BRANCHES if text == s or text.startswith(s + " ") or not s.isascii() and text.startswith(s)), None)
    rest = STORE_WORDS.sub(" ", text[len(branch):] if branch else text)
    if branch == "沃尔玛":  # "购物广场" is in the name of its stores
        rest = rest.replace("购物广场", " ")
    return bool(branch or STORE_WORDS.search(text)) and not MALL_WORDS.search(rest)


def extract_country(path):
    name = os.path.basename(path).split("~")[-1]  # the world build names its files by the whole path: europe~ukraine
    return next((country for start, country in EXTRACT_COUNTRY.items() if name.startswith(start)), None)


def spell(malls, country):
    """The name in our letters for the kept malls that get one (see the top of the file)."""
    language = CYRILLIC_LANGUAGE.get(country, "ru")
    for m in malls:
        name = m["name"]
        if m["kept"] and not m["en"] and not is_latin(name):
            m["en"] = m.get("latin") or latin(name, language)


def build(path, listed):
    """Every mall in one OpenStreetMap file, judged. Second value: tagged malls that have no position at all."""
    malls, food, shapeless = read_places(path)
    add_listed(path, listed, malls, shapeless)
    grouped, lost = read_shapeless(path, shapeless)
    malls += grouped
    buildings = read_buildings(path, malls)
    eateries = Grid()
    for at in food:
        eateries.add((at[0], at[1], at[0], at[1]), {"at": at})
    for m in malls:
        name_from_list(m, listed)
        shape(m, buildings)
        m["eateries"] = count_eateries(m, eateries)
        m["at"] = place_label(m)
        judge(m)
    # A department store that does not count is not a mall at all (and must not stand in for one next to it).
    malls = [m for m in malls if m["kept"] or not m.get("store")]
    dedupe(malls)
    # After the doubles are merged, so that a spelling never stands in for the English name one of them carries.
    spell(malls, extract_country(path))
    return malls, lost


# ---- writing ----

def record(mall):
    """One mall as the app reads it: n name, en English name, p icon spot, o outline rings."""
    out = {"n": mall["name"], "p": [round(v, 5) for v in mall["at"]]}
    if mall["en"]:
        out["en"] = mall["en"]
    if mall["outline"]:
        out["o"] = [[[round(x, 5), round(y, 5)] for x, y in simplify(r)] for r in mall["outline"]]
    return out


def names(malls):
    """For the search box: every named mall as [name, English name or "", latitude, longitude], the best known first."""
    named = sorted((m for m in malls if m["kept"] and m["name"]), key=lambda m: (-m["eateries"], -m["area"], m["name"]))
    return [[m["name"], m["en"] or "", round(m["at"][1], 4), round(m["at"][0], 4)] for m in named]


def write(malls, out, listed=None):
    malls = list(malls)
    squares = defaultdict(list)
    for m in malls:
        # Again here, so that a name added to the list reaches the files without reading the extracts again.
        name_from_list(m, listed or {})
        # Here rather than when reading, so that parts read by an earlier version follow today's rule.
        if m["kept"] and not m.get("listed") and m["why"] != "on the hand-made list" and single_store(m["name"]):
            m["kept"], m["why"] = False, "one store"
        # Here rather than with the other names, so that parts read by an earlier version get it too.
        if m["kept"] and not m["en"] and not is_latin(m["name"]):
            m["en"] = chain_name(m["name"])
        if m["kept"]:
            squares[(math.floor(m["at"][1]), math.floor(m["at"][0]))].append(record(m))
    folder = os.path.join(out, "malls")
    os.makedirs(folder, exist_ok=True)
    today = date.today().isoformat()
    sizes = {}
    for (lat, lon), found in sorted(squares.items()):
        text = json.dumps({"updated": today, "malls": found}, ensure_ascii=False, separators=(",", ":")).encode()
        with open(os.path.join(folder, f"{lat}_{lon}.json"), "wb") as f:
            f.write(text)
        sizes[f"{lat}_{lon}"] = (len(found), len(text), len(gzip.compress(text)))
    with open(os.path.join(folder, "index.json"), "w") as f:
        json.dump({"updated": today, "squares": sorted(sizes)}, f, separators=(",", ":"))
    with open(os.path.join(folder, "names.json"), "w", encoding="utf-8") as f:
        json.dump({"updated": today, "malls": names(malls)}, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(out, "all-malls.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "name", "name_en", "kind", "eateries", "area_m2", "kept", "why", "lat", "lon"])
        for m in sorted(malls, key=lambda m: m["id"]):
            w.writerow([m["id"], m["name"], m["en"] or "", m["kind"], m["eateries"], round(m["area"]),
                        "yes" if m["kept"] else "no", m["why"], round(m["at"][1], 5), round(m["at"][0], 5)])
    return sizes


# ---- a build in pieces ----

PART_FIELDS = ("id", "name", "en", "kind", "eateries", "area", "kept", "why", "at")


def write_part(malls, path):
    """What one extract holds, as far as writing the files needs it."""
    rows = []
    for m in malls:
        row = {k: m[k] for k in PART_FIELDS}
        row["outline"] = [[[round(x, 6), round(y, 6)] for x, y in simplify(r)] for r in m["outline"]] if m["kept"] else []
        rows.append(row)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))


def read_parts(folder):
    """Every extract's malls in one list. A mall near a border is in both neighbours, one of which may hold only some of its
    places to eat: the reading that keeps it, or saw more, wins. Then doubles across the border are merged."""
    paths = sorted(glob.glob(os.path.join(folder, "*.json.gz")))
    if not paths:
        raise SystemExit(f"no parts in {folder}")
    found = {}
    rank = lambda m: (m["kept"], m["eateries"], m["area"])
    for path in paths:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for m in json.load(f):
                if m["id"] not in found or rank(m) > rank(found[m["id"]]):
                    found[m["id"]] = {**m, "rings": m["outline"] or None, "point": m["at"]}
    malls = list(found.values())
    dedupe(malls)
    return malls


def report(sizes):
    kept = sum(n for n, _, _ in sizes.values())
    raw, packed = sum(r for _, r, _ in sizes.values()), sum(p for _, _, p in sizes.values())
    print(f"{kept} malls in {len(sizes)} squares, {raw / 1e6:.2f} MB ({packed / 1e6:.2f} MB compressed), "
          f"{raw // max(1, kept)} bytes a mall ({packed // max(1, kept)} compressed)")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pbf", action="append", help="OpenStreetMap extract (repeat for more)")
    ap.add_argument("--out", help="folder for the files the app reads")
    ap.add_argument("--parts", help="with --pbf: write only what each extract holds, into this folder")
    ap.add_argument("--merge", help="write the files from the parts in this folder")
    ap.add_argument("--extra", default=HAND_LIST, help="the hand-made list")
    args = ap.parse_args()
    if args.merge:
        if not args.out:
            ap.error("--merge needs --out")
        report(write(read_parts(args.merge), args.out, read_hand_list(args.extra)))
        return
    if not args.pbf or not (args.out or args.parts):
        ap.error("give --pbf with --out or --parts, or --merge with --out")
    if importlib.util.find_spec("pythainlp") is None:  # without it Thai names silently get no spelling
        raise SystemExit("Missing spelling library: pip install pythainlp")
    listed = read_hand_list(args.extra)
    everything = {}
    for path in args.pbf:
        malls, lost = build(path, listed)
        print(f"{os.path.basename(path)}: {len(malls)} malls, {sum(m['kept'] for m in malls)} kept")
        for key, name in lost:
            print(f"  NOT IN THE LIST, no position: {key} {name}")
        if args.parts:
            os.makedirs(args.parts, exist_ok=True)
            write_part(malls, os.path.join(args.parts, os.path.basename(path).split(".")[0] + ".json.gz"))
        # Neighbouring extracts share their border strip.
        everything.update({m["id"]: m for m in malls})
    absent = [name for key, (name, _) in listed.items() if key not in everything]
    note = " (not here: " + ", ".join(absent) + ")" if absent else ""
    print(f"hand list: {len(listed) - len(absent)} of {len(listed)} in these files{note}")
    if args.out:
        report(write(everything.values(), args.out, listed))


if __name__ == "__main__":
    main()
