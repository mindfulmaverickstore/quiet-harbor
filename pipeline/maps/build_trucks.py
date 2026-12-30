#!/usr/bin/env python3
"""Builds the food truck layer: places that are food trucks or street food stalls, one file per 1-degree square like our place
data: trucks/<lat>_<lon>.json (gzip), plus trucks/index.json.

  HF_TOKEN=... MATCH_RULES='{...}' python3 pipeline/maps/build_trucks.py

Sources: Overture Maps, category "food_truck_stand" (CDLA Permissive 2.0), and Foursquare Open Source Places, category "Food Truck"
(Apache 2.0). Closed ones and ones Overture doubts exist (confidence under 0.3) are left out. A truck seen in both is kept once.
Trucks move, so each one carries the day its source last had it ("updated") and the layer says so; "diet" is set only when
the name carries one of our matching words (MATCH_RULES), since neither source flags diets for trucks. City lists add more.

Every source stands on its own. A good read is saved (trucks-build/<source>.json.gz); one that fails, comes back empty or has
shrunk by more than a tenth is replaced by that saved copy, so one source's trouble never removes or holds back another's.
The run then ends as failed (GitHub emails that) and the schedule tries again, twice a day, until every source reads cleanly.
trucks-build/status.json records what happened (the admin page shows it). The list published before is kept in
trucks-previous/. By hand: ACCEPT=sf,brisbane takes a smaller read as real; RESTORE=true puts the previous list back;
TEST_FAIL=true only fails the run, to see that the email arrives.
"""
import datetime, gzip, io, json, math, os, re, subprocess, sys, tempfile, time, unicodedata, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

import duckdb
from PIL import Image, ImageOps

from find_truck_links import add_site_links, page

RULES = json.loads(os.environ['MATCH_RULES'])
ENDPOINT, BUCKET = os.environ['S3_ENDPOINT'], os.environ['S3_BUCKET']
FSQ_RELEASE = os.environ.get('FSQ_RELEASE', '2026-10-15')
FSQ_TRUCK = '4bf58dd8d48988d1cb941735'
# Trucks come and go: only Foursquare listings refreshed in the last two years are kept.
CUTOFF = (datetime.date.today() - datetime.timedelta(days=730)).isoformat()
NAME_A = re.compile(RULES['name_a'])
# Letters and digits of any alphabet, without accents; "&" and "and" are the same. The vowel signs of Thai and others stay.
def norm(name):
    s = unicodedata.normalize('NFKD', (name or '').casefold().replace('&', ' and '))
    return ''.join(c for c in s if (c.isalnum() or unicodedata.category(c)[0] == 'M') and not '\u0300' <= c <= '\u036f')


# Another alphabet than Latin (Greek, Thai, Chinese...).
def other_alphabet(s):
    return any(c.isalpha() and c > '\u024f' and not '\u1e00' <= c <= '\u1eff' for c in s)


# Words that describe a truck rather than name it: "Zinneken's" and "Zinneken's Waffle Truck" are one truck.
GENERIC = {'the', 'food', 'foods', 'fast', 'truck', 'trucks', 'cart', 'van', 'wagon', 'stand', 'chip', 'chips', 'fries', 'french', 'super', 'waffle', 'waffles', 'and'}
# Names too common to tell two trucks apart (as core() writes them).
COMMON = {'halal', 'coffee', 'taco', 'burger', 'pizza', 'fruit', 'juice', 'kebab', 'cafe', 'bbq', 'grill', 'kitchen', 'street', 'mexican', 'dog hot', 'cream ice'}


# The words of a name that tell it apart, in a fixed order: no apostrophes or plurals, "ie" and "y" alike, and nothing after " - "
# (a branch or street). Used only to compare a city's own entry with other listings nearby.
def core(name, branch=False):  # branch=True keeps what follows " - "
    name = (name or '').lower()
    s = unicodedata.normalize('NFKD', (name if branch else name.split(' - ')[0]).replace('&', ' and '))
    if other_alphabet(s):  # no word rules: the whole name
        return norm(name)
    words = []
    for w in re.findall(r'[^\W_]+', re.sub(r"['’`\u0300-\u036f]", '', s)):
        if w in GENERIC:
            continue
        if w.endswith('s') and len(w) > 3:
            w = w[:-1]
        if w.endswith('ie'):
            w = w[:-2] + 'y'
        words.append(w)
    return ' '.join(sorted(words))


# A street with a house number ("123 Main St", "Hauptstrasse 12"), not a road, lane or street that only has a number
# ("Highway 101", "5th Ave", "Calle 10", a Thai soi).
def numbered(street):
    s = (street or '').strip().lower()
    if re.match(r'\d+[a-z]?(?:\s*[-/]\s*\d+[a-z]?)?,?\s+(?!(?:st|nd|rd|th)\b)\S', s):
        return True
    road = (r'\b(highway|hwy|route|rte|road|rd|us|sr|cr|fm|br|rn|ruta|rodovia|carretera|km|interstate|i|d|soi|calle|carrera|cra|rua|av|ave|'
            r'avenida|street|st|jalan|jl|boulevard|blvd|suite|ste|unit|space|lot|exit)\.?,?\s+\d+[a-z]?$')
    return bool(re.search(r'[a-z\u00c0-\u024f\u0370-\u04ff]\.?,?\s+\d{1,4}[a-z]?$', s)) and not re.search(road, s)


# The part of an address after the town, so that a maps app finds the right one ("OR 97214, US").
def area(region, postcode, country):
    region = re.sub(r'^[A-Z]{2}-', '', str(region or ''))
    return ', '.join(x for x in (' '.join(str(v) for v in (region, postcode) if v), str(country or '')) if x)


# The same name written the same way, or with the same telling words.
def same_name(a, b):
    return norm(a) == norm(b) != '' or core(a) == core(b) != ''


NOW = datetime.datetime.now(datetime.timezone.utc)
TODAY = NOW.date().isoformat()
BRISBANE_NOW = NOW.astimezone(datetime.timezone(datetime.timedelta(hours=10)))
# The week's build is due from Monday 09:40 (UTC): a scheduled run does nothing once that week's has passed.
WEEK = '{}-W{:02d}'.format(*(NOW - datetime.timedelta(hours=9, minutes=40)).isocalendar()[:2])
ACCEPT = {x.strip() for x in os.environ.get('ACCEPT', '').split(',') if x.strip()}
RUN = '{}/{}/actions/runs/{}'.format(*(os.environ.get(k, '') for k in ('GITHUB_SERVER_URL', 'GITHUB_REPOSITORY', 'GITHUB_RUN_ID')))


def aws(*args, **kw):
    return subprocess.run(['aws', 's3', *args, '--endpoint-url', ENDPOINT], check=kw.pop('check', True), **kw)


def names_under(prefix):
    r = aws('ls', f's3://{BUCKET}/{prefix}', check=False, capture_output=True, text=True)
    if r.returncode and r.stderr.strip():  # an empty folder answers with an error code and no message
        raise RuntimeError(f'could not list {prefix}: {r.stderr.strip()[:200]}')
    return {line.split()[-1] for line in r.stdout.splitlines() if line.strip()}


def read_stored(prefix, name):
    if name not in names_under(prefix):
        return None
    return aws('cp', f's3://{BUCKET}/{prefix}{name}', '-', capture_output=True).stdout


def store(data, key, *headers):
    with tempfile.NamedTemporaryFile() as f:
        f.write(data)
        f.flush()
        aws('cp', f.name, f's3://{BUCKET}/{key}', '--only-show-errors', *headers)


# The list files from one folder to another, photos apart. Every file is copied (a plain sync would skip ones it takes to be
# newer), then the ones the source no longer has are removed.
def copy_list(frm, to):
    args = (f's3://{BUCKET}/{frm}', f's3://{BUCKET}/{to}', '--exclude', 'photos/*', '--only-show-errors')
    aws('cp', *args, '--recursive')
    aws('sync', *args, '--delete')


def write_status(status):
    status['checked'] = NOW.isoformat(timespec='seconds')
    status['run'] = RUN
    store(json.dumps(status, ensure_ascii=False).encode(), 'trucks-build/status.json', '--content-type', 'application/json', '--cache-control', 'max-age=60')


# An error as one short line, without any of our keys in it (the status file can be read by anyone).
def plain(e):
    # Our own complaints (ValueError) read as they are; anything else is named too.
    text = ((str(e) if type(e) is ValueError else f'{type(e).__name__}: {e}').splitlines() or [''])[0]
    for k in ('HF_TOKEN', 'MATCH_RULES', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'S3_ENDPOINT', 'S3_BUCKET'):
        if len(os.environ.get(k, '')) > 5:
            text = text.replace(os.environ[k], '...')
    return text[:200]


def fetch_json(url):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'map-build/1.0'}), timeout=60))


def database():
    db = duckdb.connect()
    db.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    return db


# ===== The sources. Each returns the trucks as we list them, or raises. =====

def from_overture():
    release = json.load(urllib.request.urlopen('https://stac.overturemaps.org/catalog.json', timeout=30))['latest']
    db = database()
    # Overture's files are public: read them without our storage keys (they would be refused).
    db.execute("CREATE OR REPLACE SECRET ov (TYPE S3, KEY_ID '', SECRET '', REGION 'us-west-2', SCOPE 's3://overturemaps-us-west-2')")
    rows = db.execute(f"""
        select id, names.primary, bbox.ymin, bbox.xmin, websites[1], phones[1], addresses[1].freeform, addresses[1].locality, socials,
            addresses[1].region, addresses[1].postcode, addresses[1].country
        from read_parquet('s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*', hive_partitioning=1)
        where taxonomy.primary = 'food_truck_stand' and names.primary is not null
          and coalesce(operating_status, 'open') <> 'permanently_closed' and (confidence is null or confidence >= 0.3)""").fetchall()
    out = []
    for gid, name, lat, lon, web, phone, street, city, socials, region, postcode, country in rows:
        t = {'id': f'ov/{gid}', 'name': name, 'lat': round(lat, 6), 'lon': round(lon, 6), 'src': 'Overture Maps', 'updated': release[:10]}
        for k, v in (('website', web), ('phone', phone), ('street', street), ('city', city), ('_area', area(region, postcode, country))):
            if v: t[k] = str(v)
        for u in socials or []:
            low = str(u).lower()
            if 'instagram.com' in low and 'instagram' not in t:
                t['instagram'] = str(u)
            elif ('facebook.com' in low or 'fb.com' in low) and 'facebook' not in t:
                t['facebook'] = str(u)
        out.append(t)
    return {'trucks': out, 'release': release}


def from_foursquare():
    db = database()
    db.execute(f"CREATE SECRET hf (TYPE HUGGINGFACE, TOKEN '{os.environ['HF_TOKEN']}')")
    rows = db.execute(f"""
        select fsq_place_id, name, latitude, longitude, website, tel, address, locality, cast(date_refreshed as varchar), instagram, facebook_id,
            region, postcode, country
        from read_parquet('hf://datasets/foursquare/fsq-os-places/release/dt={FSQ_RELEASE}/places/parquet/*.parquet')
        where date_closed is null and name is not null and latitude is not null and list_contains(fsq_category_ids, '{FSQ_TRUCK}')
          and cast(date_refreshed as varchar) >= '{CUTOFF}'""").fetchall()
    out = []
    for fid, name, lat, lon, web, phone, street, city, refreshed, ig, fb, region, postcode, country in rows:
        t = {'id': f'fsq/{fid}', 'name': name, 'lat': round(lat, 6), 'lon': round(lon, 6), 'src': 'Foursquare', 'updated': (refreshed or '')[:10]}
        for k, v in (('website', web), ('phone', phone), ('street', street), ('city', city), ('_area', area(region, postcode, country))):
            if v: t[k] = str(v)
        if ig:
            t['instagram'] = f'https://www.instagram.com/{str(ig).strip().lstrip("@")}'
        if fb:
            t['facebook'] = f'https://www.facebook.com/{fb}'
        out.append(t)
    return {'trucks': out}


# City of Vancouver Open Data, "Food Vendors": permitted street food spots (Open Government Licence - Vancouver). Fixed spots, so
# they are marked "fixed"; the description is kept, and a description with one of our matching words sets "diet".
def from_vancouver():
    out = []
    url = 'https://opendata.vancouver.ca/api/explore/v2.1/catalog/datasets/food-vendors/records?limit=100'
    for r in fetch_json(url).get('results', []):
        pt = r.get('geo_point_2d')
        if not pt or r.get('status') not in (None, 'open'):
            continue
        desc = (r.get('description') or '').strip()
        t = {'id': f'yvr/{r["key"]}', 'name': (r.get('business_name') or desc or 'Street food').strip(), 'lat': round(pt['lat'], 6), 'lon': round(pt['lon'], 6),
             'src': 'City of Vancouver Open Data', 'updated': datetime.date.today().isoformat(), 'fixed': True}
        if desc:
            t['note'] = desc
        if r.get('location'):
            t['street'] = r['location']
        t['city'] = 'Vancouver'
        if NAME_A.search(desc.lower()):
            t['diet'] = True
        out.append(t)
    return {'trucks': out}


# City and County of San Francisco, "Mobile Food Facility Permit" (public domain, ODC-PDDL): trucks and carts with a current
# permit, one record per spot they may use. Fixed spots, so they are marked "fixed"; what they sell is kept as the note.
def from_san_francisco():
    out = []
    url = "https://data.sf.gov/resource/rqzj-sfat.json?$limit=5000&$where=status in('APPROVED','ISSUED')"
    sf = fetch_json(urllib.parse.quote(url, safe=":/?=&$,'()"))
    today = datetime.date.today().isoformat()
    for r in sf:
        if not r.get('latitude') or not r.get('applicant') or str(r.get('expirationdate', '9999'))[:10] < today:
            continue
        food = (r.get('fooditems') or '').strip()
        t = {'id': f'sf/{r["objectid"]}', 'name': r['applicant'].strip(), 'lat': round(float(r['latitude']), 6), 'lon': round(float(r['longitude']), 6),
             'src': 'City and County of San Francisco', 'updated': today, 'fixed': True, 'city': 'San Francisco'}
        if food:
            t['note'] = food[:140]
        if r.get('address'):
            t['street'] = r['address'].title()
        if NAME_A.search(food.lower()):
            t['diet'] = True
        out.append(t)
    return {'trucks': out}


# City of Brussels, "Food trucks / commerces ambulants" (CC0, public domain): the selected food truck and mobile trader spots that
# have a map position (some only list a roaming area, so they are left out). Stalls selling jewellery and the like are skipped.
def from_brussels():
    out = []
    url = 'https://opendata.brussels.be/api/explore/v2.1/catalog/datasets/bxl_food_trucks_commerces_ambulants/records?limit=100'
    for r in fetch_json(url).get('results', []):
        pt = r.get('coordonnees_geographiques')
        food = (r.get('produits') or '').strip()
        if not pt or not r.get('nom') or re.search(r'bijou|v[eê]tement|jewel|textile|maroquin|accessoire', food.lower()):
            continue
        t = {'id': f'bxl/{norm(r["nom"])[:24]}{round(pt["lat"] * 1e4)}', 'name': r['nom'].strip().title(), 'lat': round(pt['lat'], 6), 'lon': round(pt['lon'], 6),
             'src': 'City of Brussels Open Data', 'updated': datetime.date.today().isoformat(), 'fixed': True, 'city': 'Brussels'}
        if food:
            t['note'] = food[:140]
        if r.get('localisation'):
            t['street'] = r['localisation'][:120]
        if NAME_A.search(food.lower()):
            t['diet'] = True
        out.append(t)
    return {'trucks': out}


# City of Ottawa open data, "Street Food Vendors 2025": the approved carts and trucks and their designated spaces (Open Government
# Licence - City of Ottawa; the app carries its credit line). Fixed spots. The city updates the list when vendors change, so
# "updated" is the day it last did.
def from_ottawa():
    url = 'https://services.arcgis.com/G6F8XLCl5KtAlZ2G/arcgis/rest/services/Street_Food_Vendors_2023/FeatureServer/0'
    edited = fetch_json(f'{url}?f=json')['editingInfo']['dataLastEditDate']
    day = datetime.datetime.fromtimestamp(edited / 1000, datetime.timezone.utc).date().isoformat()
    out = []
    for f in fetch_json(f'{url}/query?where=1%3D1&outFields=*&returnGeometry=false&f=json')['features']:
        r = f['attributes']
        if not r.get('Latitude') or not r.get('Trade_Name'):
            continue
        # The city writes names in capitals.
        name = re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: m.group().capitalize(), r['Trade_Name'].strip())
        t = {'id': f'ott/{r["Space_Number"]}', 'name': name, 'lat': round(r['Latitude'], 6), 'lon': round(r['Longitude'], 6),
             'src': 'City of Ottawa', 'updated': day, 'fixed': True, 'city': 'Ottawa'}
        if r.get('Location_Description'):
            t['street'] = r['Location_Description']
        out.append(t)
    return {'trucks': out}


# Visits in order, with back-to-back or repeated ones (10:00-15:00 then 15:00-21:00) as one.
def one_visit(visits):
    out = []
    for start, end in sorted(visits):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


# A city's weekly timetable turned into dated visits for the next three weeks, one listing per truck per place, like a
# council's bookings. "slots": (name, place, lat, lon, weekday 0 = Monday, start, finish, extra fields), times as (hour, minute).
# "season": the first and last (month, day) the city's trucks trade; outside it there are no visits, and a truck with none is
# still listed at its spots, marked with the next season's dates and its usual weekdays (the app shows it as closed for winter).
def timetable(prefix, zone, slots, src, city, updated, season=None):
    today = NOW.astimezone(ZoneInfo(zone)).date()
    days = [today + datetime.timedelta(days=i) for i in range(21)]
    if season:
        days = [d for d in days if season[0] <= (d.month, d.day) <= season[1]]
    listed, weekdays = {}, {}
    for name, place, lat, lon, weekday, start, finish, extra in slots:
        t = listed.setdefault((norm(place), core(name) or norm(name)), {
            'id': f'{prefix}/{norm(place)}/{norm(name)}', 'name': name, 'lat': round(lat, 6), 'lon': round(lon, 6), 'src': src,
            'updated': updated, 'fixed': True, 'booked': True, 'city': city, 'street': place, 'when': [], **extra})
        weekdays.setdefault(t['id'], set()).add(weekday)
        for d in days:
            if d.weekday() == weekday:
                a = datetime.datetime.combine(d, datetime.time(*start), ZoneInfo(zone))
                b = datetime.datetime.combine(d, datetime.time(*finish), ZoneInfo(zone))
                if b <= a:  # past midnight
                    b += datetime.timedelta(days=1)
                t['when'].append([a.isoformat(timespec='minutes'), b.isoformat(timespec='minutes')])
    for t in listed.values():
        t['when'] = one_visit(t['when'])
        if season and not t['when']:
            year = today.year if (today.month, today.day) < season[0] else today.year + 1
            t['season'] = [datetime.date(year, *season[0]).isoformat(), datetime.date(year, *season[1]).isoformat()]
            t['days'] = sorted(weekdays[t['id']])
    return {'trucks': list(listed.values()), 'vendors': [], 'size': len(slots), 'off_season': bool(season) and not days}


# City of Boston, "food_truck_schedule" (PDDL, public domain): which truck has which city site on which weekday. The city's
# trucks do not trade from 1 November to 31 March (boston.gov, Food Truck Lottery: site rules).
def from_boston():
    url = 'https://services.arcgis.com/sFnw0xNflSi8J0uh/arcgis/rest/services/food_truck_schedule/FeatureServer/0'
    week = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
    def clock(text):  # "11am", "3pm"
        hour, half = re.fullmatch(r'(\d{1,2})(am|pm)', text.strip().lower()).groups()
        return (int(hour) % 12 + (12 if half == 'pm' else 0), 0)
    slots = []
    for f in fetch_json(f'{url}/query?where=1%3D1&outFields=*&returnGeometry=false&f=json')['features']:
        r = f['attributes']
        start, finish = r['Hours'].split('-')
        link = (r.get('Link') or '').strip()
        extra = {'instagram': link.split('?')[0]} if 'instagram.com' in link else {'website': link} if link.startswith('http') else {}
        slots.append((r['Truck'].strip(), r['Location'].strip(), r['y'], r['x'], week.index(r['Day'].strip().lower()), clock(start), clock(finish), extra))
    return timetable('bos', 'America/New_York', slots, 'City of Boston', 'Boston', TODAY, season=((4, 1), (10, 31)))


# Ville de Saint-Maur-des-Fosses open data, "Points de foodtrucks hebdomadaires" (Licence Ouverte 2.0, Etalab): the weekly
# rota of the town's food truck places. Free slots are left out, and so are the contact details in the list.
def from_saint_maur():
    api = 'https://data.opendatasoft.com/api/explore/v2.1/catalog/datasets/points-de-foodtrucks-hebdomadaires@saint-maur'
    day = fetch_json(api)['metas']['default']['modified'][:10]
    slots = []
    for r in fetch_json(f'{api}/records?limit=100')['results']:
        name = (r.get('foodtruck') or '').strip()
        hours = re.findall(r'(\d{1,2})h(\d\d)?\s*-\s*(\d{1,2})h(\d\d)?', r.get('horaires') or '')
        if not hours or not name:
            continue
        for h1, m1, h2, m2 in hours:  # "11h-15h et 16h-22h"
            slots.append((name[:1].upper() + name[1:], r['lieu'].strip(), r['ycoord'], r['xcoord'], int(r['jour'][:2]) - 1,
                          (int(h1), int(m1 or 0)), (int(h2), int(m2 or 0)), {}))
    return timetable('stm', 'Europe/Paris', slots, 'Ville de Saint-Maur-des-Fossés', 'Saint-Maur-des-Fossés', day)


# Brisbane City Council, "Food Trucks and Coffee Carts" (CC BY 4.0, credit: Brisbane City Council). The council's sites are empty
# unless someone has booked them, so only trucks with an upcoming booking are on the map: one per truck per site, with its dates.
# Vendors with nothing booked are listed for search only. The council's "Vegan" tag means vegan food is offered, not that the
# truck is vegan, so it sets "options", never "diet". "_photo" is the council's picture, copied below.
def links_of(v):
    out = {}
    for k, f in (('website', 'website'), ('instagram', 'instagram_url'), ('facebook', 'facebook_url')):
        if v.get(f): out[k] = v[f].split('?')[0] if k == 'instagram' else v[f]  # no tracking codes
    if 'Vegan' in (v.get('dietary_category') or []):
        out['options'] = True
    if v.get('cover_photo'):
        out['_photo'] = {'id': v['cover_photo']['id'], 'url': v['cover_photo']['url']}
    return out


def from_brisbane():
    base = 'https://data.brisbane.qld.gov.au/api/explore/v2.1/catalog/datasets/bne-food-trucks-'
    vehicles = {v['vehicle_id']: v for v in fetch_json(f'{base}vehicles/exports/json')}
    today = BRISBANE_NOW.date().isoformat()
    booked = {}
    for r in fetch_json(f'{base}bookings/exports/json'):
        if r.get('geopoint') and r.get('name') and (r.get('booking_date') or '') >= today:
            booked.setdefault((r['location_id'], r['vehicle_id']), []).append(r)
    out = []
    for (site, vehicle), rows in booked.items():
        rows.sort(key=lambda r: r['booking_date'])
        r, v = rows[0], vehicles.get(vehicle, {})
        days = list(dict.fromkeys(datetime.date.fromisoformat(x['booking_date']).strftime('%a %-d %b') for x in rows))
        sells = ', '.join(r.get('category') or [])
        note = (f'{sells}. ' if sells else '') + 'Booked ' + ', '.join(days[:4]) + (' and later' if len(days) > 4 else '') + '; bookings can change'
        t = {'id': f'bne/{site}/{vehicle}', 'name': r['name'].strip(), 'lat': round(r['geopoint']['lat'], 6), 'lon': round(r['geopoint']['lon'], 6),
             'src': 'Brisbane City Council', 'updated': today, 'fixed': True, 'booked': True, 'city': 'Brisbane', 'note': note}
        # The times as Brisbane time, so the phone can say "Here now" wherever it is set to.
        t['when'] = one_visit([f'{x["booking_date"]}T{x["start"]}+10:00', f'{x["booking_date"]}T{x["finish"]}+10:00'] for x in rows if x.get('start') and x.get('finish'))
        if sells:
            t['sells'] = sells
        if r.get('street'):
            t['street'] = ', '.join(x for x in (r['street'], r.get('suburb')) if x)
        t.update(links_of(v))
        if 'Vegan' in (r.get('dietary_category') or []):
            t['options'] = True
        out.append(t)
    booked_names = {norm(rows[0]['name']) for rows in booked.values()}
    booked_ids = {vehicle for _, vehicle in booked}
    idle = []
    for vid, v in vehicles.items():
        name = (v.get('name') or '').strip()
        if not name or vid in booked_ids or norm(name) in booked_names:
            continue
        sells = v.get('category')
        sells = ', '.join(sells) if isinstance(sells, list) else (sells or '')
        idle.append({'id': f'bne/{vid}', 'name': name, **({'sells': sells} if sells else {}), **links_of(v)})
    # The vendor list is what is measured for a sudden drop: bookings rise and fall with the season.
    return {'trucks': out, 'vendors': idle, 'size': len(vehicles)}


# City of Cambridge, Massachusetts, "Mobile Food Truck Permits" (PDDL, public domain): what each permit says the truck sells and,
# for each weekday, when and where. The list has no map positions, so only the places below become pins: each is (how the
# permits write it, the street to show, position, approximate). Positions are from the city's address and open space lists;
# 549 Main St is in neither, so it is worked out from its neighbours. A permit year runs 1 May to 30 April.
CAMBRIDGE_SPOTS = (
    (r'\b1 oxford st|science (center )?plaza|harvard (plaza|commons)', 'Science Center Plaza, 1 Oxford St', 42.375833, -71.116893, False),
    (r'carl barron', 'Carl Barron Plaza, Central Square', 42.365397, -71.103943, False),
    (r'third (st )?(and|&) (binney|benny)', 'Third St at Binney St', 42.365678, -71.082406, False),
    (r'\b1 kendall', 'One Kendall Square', 42.366670, -71.090798, False),
    (r'\b1151 mass', '1151 Massachusetts Ave', 42.371445, -71.114288, False),
    (r'\b174 binney', '174 Binney St', 42.365562, -71.082735, False),
    (r'\b292 main', '292 Main St', 42.362273, -71.085862, False),
    (r'\b30 cambridge ?park', '30 CambridgePark Dr', 42.394414, -71.142807, False),
    (r'\b359 rindge', '359 Rindge Ave', 42.394532, -71.137130, False),
    (r'\b549 main', '549 Main St', 42.362850, -71.091500, True),
)
# Wordings that name no one place to stand: events and private hire, "various", or an area too wide for a pin.
CAMBRIDGE_NO_SPOT = re.compile(r'private|cater|event|various|varies|hired|\btbd\b|random|neighbo|nighborhood|harvard yard|^harvard$|'
                               r'university|^mit\b|cambridge ?port|central sq|kendall/third|danehy|^(yes|no)$')
# Spots of a seasonal program, while the permits themselves run all year: the first and last (month, day) it trades. Outside
# them the pins are marked closed for winter. From the 2026 seasons: the Cambridge Redevelopment Authority's Third & Binney lot
# (18 May to 20 November) and MIT Open Space's Wednesdays (May to October).
CAMBRIDGE_SEASONS = {
    'Third St at Binney St': ((5, 17), (11, 20)),
    '174 Binney St': ((5, 17), (11, 20)),  # the same lot
    '292 Main St': ((5, 1), (10, 31)),
}
WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


# Opening hours as typed on a permit ("11:00 am to 3:00pm", "11-130pm") as "11am–3pm", or None when they can't be told for sure.
def permit_hours(text):
    m = re.search(r'(?<![\d:])(\d{1,2})(?:\s?[:;]?(\d\d))?\s*([ap])?\.?(?:m\.?)?(?:\s*(?:-|–|to)\s*|(?<=m)\s+)(\d{1,2})(?:\s?[:;]?(\d\d))?\s*([ap])\.?(?:m\b\.?)?', (text or '').lower())
    if not m:
        return None
    h1, m1, a, h2, m2, b = m.groups()
    h1, h2 = int(h1), int(h2)
    if not (1 <= h1 <= 12 and 1 <= h2 <= 12):
        return None
    if not a:  # "4-8pm" is afternoon, "11-3pm" starts in the morning
        a = b if h1 == 12 or (b == 'p' and h1 < h2) else 'a'
    clock = lambda h, mins, half: f'{h}{":" + mins if mins and mins != "00" else ""}{half}m'
    return f'{clock(h1, m1, a)}–{clock(h2, m2, b)}'


# "Mon–Fri", "Tue, Thu" from weekday numbers (0 = Monday).
def day_names(days):
    runs = []
    for d in sorted(days):
        if runs and d == runs[-1][-1] + 1:
            runs[-1].append(d)
        else:
            runs.append([d])
    short = [w[:3].title() for w in WEEKDAYS]
    return ', '.join(f'{short[r[0]]}–{short[r[-1]]}' if len(r) > 2 else ', '.join(short[d] for d in r) for r in runs)


# One listing per truck per place, from the permits of the current year (issued in the last 400 days, so that last spring's
# stay until this spring's are all in). Fixed spots, like any city permit: the note carries the days, hours and food.
def from_cambridge():
    rows = fetch_json('https://data.cambridgema.gov/resource/qweb-m8r8.json?$limit=5000')
    since = (datetime.date.today() - datetime.timedelta(days=400)).isoformat()
    listed, unknown = {}, set()
    for r in sorted(rows, key=lambda r: r.get('issue_date') or ''):  # a truck's newer permit has the last word
        name = ' '.join((r.get('mobile_food_truck_name') or r.get('dba') or '').split())
        if not name or (r.get('issue_date') or '') < since:
            continue
        if name.isupper() or name.islower():
            name = re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: m.group().capitalize(), name)
        food = ' '.join((r.get('items_to_be_sold') or '').replace('??', ', ').split()).replace(' ,', ',').strip(' ,.')
        food = food.capitalize() if food.isupper() else food[:1].upper() + food[1:]
        for day, weekday in enumerate(WEEKDAYS):
            place = ' '.join((r.get(f'location_of_food_truck_{weekday}') or '').split()).lower()
            if not place or CAMBRIDGE_NO_SPOT.search(place):
                continue
            spot = next((s for s in CAMBRIDGE_SPOTS if re.search(s[0], place)), None)
            if not spot:
                unknown.add(place)
                continue
            _, street, lat, lon, approx = spot
            t = listed.setdefault((street, core(name) or norm(name)), {
                'id': f'cam/{norm(street)}/{norm(name)}', 'lat': lat, 'lon': lon, 'src': 'City of Cambridge', 'updated': TODAY,
                'fixed': True, 'city': 'Cambridge', 'street': street, '_days': {}})
            if approx:
                t.update(approx=True, _area='MA, US')
            t['name'], t['_food'] = name, food
            t['_days'][day] = permit_hours(r.get(f'hours_of_operation_{weekday}'))
    today = datetime.date.today()
    for t in listed.values():
        season = CAMBRIDGE_SEASONS.get(t['street'])
        if season and not season[0] <= (today.month, today.day) <= season[1]:
            year = today.year if (today.month, today.day) < season[0] else today.year + 1
            t['season'] = [datetime.date(year, *season[0]).isoformat(), datetime.date(year, *season[1]).isoformat()]
            t['days'] = sorted(t['_days'])
        hours = {}
        for day, at in t.pop('_days').items():
            hours.setdefault(at, []).append(day)
        note = ' · '.join(f'{day_names(days)} {at}' if at else day_names(days) for at, days in sorted(hours.items(), key=lambda x: min(x[1])))
        food = t.pop('_food')
        if re.search(r'\bvegan\b|plant.?based', food.lower()):
            t['options'] = True
        # A menu pasted without its line breaks runs words together: better left out than shown like that.
        if food and not re.search(r'attach', food.lower()) and not re.search(r'[^\s,/]{20,}|[a-z)][A-Z][a-z]', food):
            note = f'{note}. {food}'
        t['note'] = note if len(note) <= 140 else note[:139].rsplit(' ', 1)[0].rstrip(' ,.;(') + '…'
    got = {'trucks': list(listed.values()), 'size': len(rows)}  # permits come and go: the whole list is what is measured
    if unknown:
        got['note'] = f'spots not on the map yet: {"; ".join(sorted(unknown))}'[:300]
    return got


SOURCES = (('overture', from_overture), ('foursquare', from_foursquare), ('vancouver', from_vancouver), ('sf', from_san_francisco),
           ('brussels', from_brussels), ('ottawa', from_ottawa), ('cambridge', from_cambridge), ('boston', from_boston),
           ('saintmaur', from_saint_maur), ('brisbane', from_brisbane))
CITY_SPOTS, WORLDWIDE = ('vancouver', 'sf', 'brussels', 'ottawa', 'cambridge'), ('overture', 'foursquare')
# Visits with dates, added last so that they take over a worldwide listing of the same truck. For each: where its search-only
# vendors are filed, and whose list they are.
BOOKED = {'brisbane': (-27.4698, 153.0251, 'Brisbane City Council', 'Brisbane'),
          'boston': (42.3601, -71.0589, 'City of Boston', 'Boston'),
          'saintmaur': (48.7993, 2.4937, 'Ville de Saint-Maur-des-Fossés', 'Saint-Maur-des-Fossés')}


# Sources asked less often than every build: the days that must pass since the last try, failed or not. 12 with a build each
# Monday is every second week. Until then the saved copy is used; ACCEPT reads it at once.
EVERY = {'boston': 12}


# A source's fresh read, or else its saved last good one. "before": what the last build recorded for this source.
def read(name, fetch, results, good, before):
    saved = read_stored('trucks-build/', f'{name}.json.gz')
    saved = json.loads(gzip.decompress(saved)) if saved else None
    note = ''
    tried = before.get('tried') or before.get('from')
    if name in EVERY and saved and tried and name not in ACCEPT and (datetime.date.fromisoformat(TODAY) - datetime.date.fromisoformat(tried)).days < EVERY[name]:
        results[name] = {**before, 'count': len(saved['trucks']), 'tried': tried, 'waiting': True}  # an earlier failure stays on show
        print(f'{name}: not due, last tried {tried}')
        return saved
    for attempt in range(3):  # a short hiccup is over in a minute
        try:
            got = fetch()
            got.setdefault('size', len(got['trucks']))
            got['day'] = TODAY
            if not got['trucks']:
                raise ValueError('nothing came back')
            if saved and name not in ACCEPT and got['size'] < saved['size'] * 0.9:
                raise ValueError(f'only {got["size"]:,} came back, the last good read had {saved["size"]:,}')
            good[name] = gzip.compress(json.dumps(got, ensure_ascii=False).encode())  # before the merging below changes it
            results[name] = {'ok': True, 'count': len(got['trucks']), 'from': TODAY, 'tried': TODAY}
            if got.get('off_season'):
                results[name]['note'] = 'off season, shown as closed'
            if got.get('note'):
                results[name]['note'] = got['note']
            print(f'{name}: {len(got["trucks"]):,}')
            return got
        except Exception as e:
            note = plain(e)
            print(f'{name}: attempt {attempt + 1} failed: {note}')
            if attempt < 2:
                time.sleep(30)
    results[name] = {'ok': False, 'count': len(saved['trucks']) if saved else 0, 'from': saved['day'] if saved else None, 'note': note, 'tried': TODAY}
    return saved


trucks, grid, named = [], {}, {}


# A spot a city lists as its own (a permit or a set pitch): it always keeps its pin. A booking is not one: it comes and goes.
def permit(t):
    return t.get('fixed') and not t.get('booked')


def same_truck(o, t, wins):
    # o is already listed, t is new. City spots are added first, so a city's t only ever meets another city record.
    north, east = abs(o['lat'] - t['lat']), abs(o['lon'] - t['lon'])
    n, m = norm(t['name']), norm(o['name'])
    if not n or not m or (wins and o.get('booked')):
        return False
    if permit(o) and permit(t):  # one operator, or a plain name like "Hot Dogs", can hold several spots close by
        return n == m and north < 0.00005 and east < 0.00007  # the same spot listed twice (about 5 m)
    short, long = sorted((n, m), key=len)
    # Within 60 m with a similar name. In other alphabets a short name can be just a dish, so most of the name must match.
    if north < 0.0006 and east < 0.0008 and short in long and (not other_alphabet(long) or len(short) >= 0.6 * len(long)):
        return True
    # A city's entry and another listing that names the same truck differently, within 150 m.
    if (permit(o) or wins) and north < 0.0014 and east < 0.002 and core(o['name']) and core(o['name']) == core(t['name']):
        return True
    # The same telling words in another order or spelling, within about 100 m.
    words = core(o['name'], branch=True)
    if north < 0.0009 and east < 0.0013 and len(words) > 3 and words not in COMMON and words == core(t['name'], branch=True):
        return True
    if n != m:
        return False
    # Further apart only with exactly the same name: a listing that is off by a street corner...
    if north < 0.0018 and east < 0.002 and (permit(o) or wins or not t.get('fixed')):
        return True
    # ...or, up to 1.5 km, the same numbered address: one place that two listings put on different spots. Neither pin can be
    # trusted then, so the one kept is marked approximate and the app sends Directions to the address.
    if not o.get('fixed') and not t.get('fixed') and numbered(o.get('street')) and norm(o['street']) == norm(t.get('street')) and metres(o, t) < 1500:
        return 'far'
    return False


def metres(a, b):
    return math.hypot(a['lat'] - b['lat'], (a['lon'] - b['lon']) * math.cos(math.radians(a['lat']))) * 111320


def add(t, wins=False):
    # wins: a record that must not be lost to the merge (a council booking carries the dates): it takes over the older one.
    gy, gx = int(t['lat'] / 0.0005), int(t['lon'] / 0.0005)
    name = norm(t['name'])
    near = [o for dy in range(-4, 5) for dx in range(-4, 5) for o in grid.get((gy + dy, gx + dx), [])]
    for o in near + named.get(name, []):  # the second list reaches listings of the same name further away
        same = same_truck(o, t, wins)
        if same:
            if same == 'far':
                o['approx'] = True
            for k in ('website', 'phone', 'street', 'city', '_area', 'instagram', 'facebook'):
                if t.get(k) and not o.get(k):
                    o[k] = t[k]
            if wins:
                merged = {**o, **t}
                o.clear()
                o.update(merged)
            return
    grid.setdefault((gy, gx), []).append(t)
    named.setdefault(name, []).append(t)
    trucks.append(t)


# A truck with dated visits is wherever its city says: another listing of it within 1.5 km (usually its base address), or within
# 10 km with no street address at all, only lends its links and phone, and goes. A listing naming a branch ("... - Public
# Market") is a place of its own and stays.
def fold_into_visits():
    dated = {}
    for t in trucks:
        if t.get('booked') and core(t['name']):
            dated.setdefault(core(t['name']), []).append(t)
    keep = []
    for o in trucks:
        same = [] if o.get('fixed') else [t for t in dated.get(core(o['name'], branch=True), [])
                                          if math.hypot(t['lat'] - o['lat'], (t['lon'] - o['lon']) * math.cos(math.radians(o['lat']))) < (0.0135 if o.get('street') else 0.09)]
        for t in [t for t in dated.get(core(o['name'], branch=True), []) if same and t['src'] == same[0]['src']]:  # all its spots
            for k in ('website', 'phone', 'instagram', 'facebook'):
                if o.get(k) and not t.get(k):
                    t[k] = o[k]
        if not same:
            keep.append(o)
    trucks[:] = keep


# Two pins of one name are one operator's when they share a phone, a page or the street, or when a city lists the truck (a plain
# name like "Coffee" or "Hot Dogs" is no evidence).
def one_operator(a, b):
    phones = [re.sub(r'\D', '', t.get('phone') or '')[-9:] for t in (a, b)]
    if len(phones[0]) >= 7 and phones[0] == phones[1]:
        return True
    pages = [{page(t.get(k)) for k in ('website', 'instagram', 'facebook')} - {''} for t in (a, b)]
    if pages[0] & pages[1] or norm(a.get('street')) == norm(b.get('street')) != '':
        return True
    words = core(a['name'], branch=True)
    return bool((permit(a) or permit(b)) and words and words not in COMMON)


# Pins of one operator within 10 km get the same "group": search lists the truck once and its card shows the other spots.
# (A booked truck's spots are already tied together by its id.)
def group_spots():
    names = {}
    for t in trucks:
        if not t.get('booked') and norm(t['name']):
            names.setdefault(norm(t['name']), []).append(t)
    for same in names.values():
        if len(same) < 2:
            continue
        head = list(range(len(same)))
        def root(i):
            while head[i] != i:
                head[i] = head[head[i]]
                i = head[i]
            return i
        cells = {}
        for i, t in enumerate(same):
            y, x = math.floor(t['lat'] / 0.1), math.floor(t['lon'] / 0.15)  # about 11 km
            for dy in range(-1, 2):
                for dx in range(-2, 3):
                    for j in cells.get((y + dy, x + dx), []):
                        if root(i) != root(j) and metres(same[j], t) < 10000 and one_operator(same[j], t):
                            head[root(i)] = root(j)
            cells.setdefault((y, x), []).append(i)
        groups = {}
        for i, t in enumerate(same):
            groups.setdefault(root(i), []).append(t)
        for members in groups.values():
            if len(members) > 1:
                key = min(t['id'] for t in members)
                for t in members:
                    t['group'] = key


# Web pages for city-listed trucks (the permits carry none), looked up and checked by hand: (source, norm(name)). '' takes away
# a wrong one that a worldwide listing lent: the Little Blue Bakery at that address on the web is in New Jersey.
CITY_LINKS = {('City of Cambridge', name): links for name, links in {
    'bonme': {'website': 'https://www.bonmetruck.com', 'instagram': 'https://www.instagram.com/bonme',
              'facebook': 'https://www.facebook.com/bonmefoods'},
    'paisani': {'website': 'https://paisanifoodtruck.com', 'instagram': 'https://www.instagram.com/paisanifoodtruck',
                'facebook': 'https://www.facebook.com/PaisaniLLC'},
    'tenochmexican': {'website': 'https://www.tenochmexican.com', 'instagram': 'https://www.instagram.com/tenochmexican'},
    'jamaicamihungry': {'website': 'https://www.jamaicamihungry.com', 'instagram': 'https://www.instagram.com/jamaicamihungry'},
    'tandoorandcurryonwheels': {'website': 'https://tandoorcurry.com'},
    'zinnekens': {'facebook': 'https://www.facebook.com/zinnekens'},
    'thelittlebluebakery': {'website': ''},
}.items()}


# Worldwide listings checked by hand and found out of date: the truck no longer stands there.
GONE = {
    'ov/ba03ee72-f3de-4188-ac13-a08c3393f96d',  # Jamaica Mi Hungry, 182 Western Ave, Allston (Dec 2026)
    'fsq/5539138e498e7eb81262b554',  # Jamaica Mi Hungry, downtown Boston by their closed restaurant (Dec 2026)
}
# Restaurant and shop chains that the worldwide lists file as food trucks: norm(name). None of their listings is a truck.
NOT_TRUCKS = {'jasonsdeli', 'wildforkfoods'}


# A copy of the council's picture on our own storage (trucks/photos/), at most 2048 across, never cropped, so phones never have
# to contact the council. One that can't be fetched keeps the copy stored before.
def keep_photo(cover, folder, stored, fresh, warnings):
    name = f'{cover["id"]}.jpg'
    path = os.path.join(folder, name)
    if fresh and not os.path.exists(path):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(cover['url'], headers={'User-Agent': 'map-build/1.0'}), timeout=60).read()
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert('RGBA')
            im.thumbnail((2048, 2048))  # sharp enough to zoom into
            flat = Image.new('RGB', im.size, 'white')  # see-through logos get a white ground
            flat.paste(im, mask=im.getchannel('A'))
            flat.save(path, 'JPEG', quality=82)
        except Exception as e:
            warnings.append(f'photo {name} not fetched: {plain(e)}')
    return f'photos/{name}' if os.path.exists(path) or name in stored else None


def build(last):
    results, good, warnings = {}, {}, []
    got = {name: read(name, fetch, results, good, last.get('sources', {}).get(name, {})) for name, fetch in SOURCES}
    # A source still waiting for its next try does not fail this build again.
    failed = [n for n, r in results.items() if not r['ok'] and not r.get('waiting')]
    missing = [n for n in failed if got[n] is None]
    status = {'clean': last.get('clean', True) if missing else not failed, 'sources': results, 'warnings': warnings, 'built': last.get('built'), 'total': last.get('total')}
    if missing:
        # Only before a source has ever been saved: publishing would drop what is live from it.
        warnings.append(f'nothing published: no saved copy yet for {", ".join(missing)}')
        return status, failed

    trucks.clear()
    grid.clear()
    named.clear()
    # The cities' own spots go in first, so that the worldwide listings of the same truck fold into them.
    for name in CITY_SPOTS + WORLDWIDE:
        for t in got[name]['trucks']:
            add(t)

    photos = tempfile.mkdtemp()
    stored = names_under('trucks/photos/')
    fresh = results['brisbane']['ok']
    for t in got['brisbane']['trucks'] + got['brisbane']['vendors']:
        cover = t.pop('_photo', None)
        name = cover and keep_photo(cover, photos, stored, fresh, warnings)
        if name:
            t['photo'] = name
    for source in BOOKED:
        booked = got[source]['trucks']
        if not results[source]['ok'] or results[source].get('waiting'):  # from the saved copy: visits that are over are dropped
            for t in booked:
                t['when'] = [v for v in t['when'] if datetime.datetime.fromisoformat(v[1]) > NOW]
            booked = [t for t in booked if t['when'] or t.get('season')]
        for t in booked:
            add(t, wins=True)
    fold_into_visits()
    trucks[:] = [t for t in trucks if t['id'] not in GONE and norm(t['name']) not in NOT_TRUCKS]
    for t in trucks:
        for k, v in CITY_LINKS.get((t['src'], norm(t['name'])), {}).items():
            if v:
                t[k] = v
            else:
                t.pop(k, None)
    group_spots()
    # A hand-checked page holds for the truck's other pins too, where they have none of their own.
    shared = {t['group']: CITY_LINKS[t['src'], norm(t['name'])] for t in trucks
              if t.get('group') and (t['src'], norm(t['name'])) in CITY_LINKS}
    for t in trucks:
        for k, v in shared.get(t.get('group'), {}).items():
            if v and not t.get(k):
                t[k] = v
    # Pages the trucks' own websites link to (find_truck_links.py, weekly). Without them the list is still right, only barer.
    try:
        added = add_site_links(trucks, json.loads(read_stored('trucks-build/', 'links.json') or b'{}'))
        print(f'from the trucks\' websites: {added["instagram"]} Instagram and {added["facebook"]} Facebook pages')
    except Exception as e:
        warnings.append(f'website links not added: {plain(e)}')
    for t in trucks:
        rest = t.pop('_area', None)
        if t.get('approx'):
            t['address'] = ', '.join(x for x in (t['street'], t.get('city'), rest) if x)

    # Vendors with nothing booked have no place on the map. Where another source already lists one, that listing gets the
    # city's picture and links; the rest go in trucks/vendors.json, which the app only searches by name.
    vendors = []
    for source, (lat, lon, src, city) in BOOKED.items():
        for v in got[source]['vendors']:
            same = [t for t in trucks if same_name(t['name'], v['name']) and abs(t['lat'] - lat) < 0.6 and abs(t['lon'] - lon) < 0.6]
            extra = {k: v[k] for k in ('photo', 'website', 'instagram', 'facebook', 'options') if k in v}
            for t in same:
                for k, value in extra.items():
                    if not t.get(k):
                        t[k] = value
                        if k == 'photo':
                            t['photoBy'] = src
            if not same:
                vendors.append({**v, 'lat': lat, 'lon': lon, 'src': src, 'updated': got[source]['day'],
                                'city': city, 'noSpot': True, 'diet': bool(NAME_A.search(v['name'].lower()))})

    tiles = {}
    for t in trucks:
        t['diet'] = t.get('diet') or bool(NAME_A.search(t['name'].lower()))
        tiles.setdefault(f'{math.floor(t["lat"])}_{math.floor(t["lon"])}', []).append(t)
    print(f'kept {len(trucks)} trucks ({sum(t["diet"] for t in trucks)} with a matching name) in {len(tiles)} squares, {len(vendors)} search only; '
          f'{sum(bool(t.get("approx")) for t in trucks)} approximate pins, {len({t["group"] for t in trucks if t.get("group")})} trucks at several spots')

    out = tempfile.mkdtemp()
    for key, ts in tiles.items():
        with open(os.path.join(out, f'{key}.json'), 'wb') as f:
            f.write(gzip.compress(json.dumps({'trucks': ts}, ensure_ascii=False, separators=(',', ':')).encode(), 9))
    with open(os.path.join(out, 'vendors.json'), 'wb') as f:
        f.write(gzip.compress(json.dumps({'trucks': vendors}, ensure_ascii=False, separators=(',', ':')).encode(), 9))
    index = {'built': TODAY, 'overture': got['overture']['release'], 'foursquare': FSQ_RELEASE,
             'credit': 'Overture Maps Foundation; Foursquare Open Source Places (Apache 2.0)', 'tiles': {k: len(v) for k, v in tiles.items()}}

    # Keep the list being replaced, if it was a clean one.
    if last.get('clean', True) and 'index.json' in names_under('trucks/'):
        copy_list('trucks/', 'trucks-previous/')
    aws('sync', out, f's3://{BUCKET}/trucks/', '--delete', '--content-type', 'application/json', '--content-encoding', 'gzip',
        '--cache-control', 'max-age=3600', '--exclude', 'index.json', '--exclude', 'photos/*', '--only-show-errors')
    if os.listdir(photos):
        # Old pictures are only cleared away after a run where every one of the current ones was fetched.
        clear = ['--delete'] if fresh and not warnings else []
        aws('sync', photos, f's3://{BUCKET}/trucks/photos/', *clear, '--content-type', 'image/jpeg', '--cache-control', 'max-age=86400', '--only-show-errors')
    store(json.dumps(index).encode(), 'trucks/index.json', '--content-type', 'application/json', '--cache-control', 'max-age=3600')
    for name, data in good.items():
        store(data, f'trucks-build/{name}.json.gz')
    status.update(built=NOW.isoformat(timespec='seconds'), total=len(trucks))
    print('uploaded', len(tiles), 'squares')
    return status, failed


def main():
    if os.environ.get('TEST_FAIL') == 'true':
        sys.exit('Test failure, asked for by hand: nothing was read or changed.')
    last = json.loads(read_stored('trucks-build/', 'status.json') or b'{}')
    if os.environ.get('RESTORE') == 'true':
        if 'index.json' not in names_under('trucks-previous/'):
            sys.exit('There is no previous list to put back.')
        copy_list('trucks-previous/', 'trucks/')
        write_status({**last, 'passed': WEEK, 'warnings': [f'the previous list was put back on {TODAY}']})
        print('Previous list put back.')
        return
    if os.environ.get('SCHEDULED') == 'true' and last.get('passed') == WEEK:
        write_status(last)  # shows the schedule is still running
        print(f'The build for {WEEK} has already passed: nothing to do.')
        return
    try:
        status, failed = build(last)
    except BaseException as e:
        write_status({**{k: v for k, v in last.items() if k != 'passed'}, 'clean': False, 'crash': plain(e)})
        raise
    if not failed:
        status['passed'] = WEEK
    write_status(status)
    if failed:
        sys.exit(f'Not clean: {", ".join(failed)}. The other sources were published; this will be tried again.')


main()
