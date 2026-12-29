#!/usr/bin/env python3
"""Instagram and Facebook pages from the trucks' own websites.

Run weekly: opens the websites of trucks that miss one of the two, once each (robots.txt obeyed), and writes every Instagram and
Facebook address found to trucks-build/links.json. It decides nothing: build_trucks.py picks, with add_site_links(), the ones
that carry the truck's name. A page is read again after 90 days, one that failed after 30; a failed read keeps what was found.

On a computer, without the storage: find_truck_links.py --trucks trucks.json --out links.json [--sample 300]
"""
import argparse, collections, concurrent.futures, datetime, gzip, html, ipaddress, json, os, random, re, subprocess, sys, tempfile
import time, unicodedata, urllib.error, urllib.parse, urllib.request, urllib.robotparser

AGENT = 'Mozilla/5.0 (compatible; map-build/1.0)'
# Sites that are not the truck's own: platforms, directories, review and ordering pages.
NOT_OWN = re.compile(r'(^|\.)(facebook|fb|instagram|twitter|x|tiktok|youtube|google|yelp|tripadvisor|foursquare|yellowpages|wikipedia|'
                     r'doordash|ubereats|grubhub|deliveroo|justeat|just-eat)\.[a-z.]+$|(^|\.)goo\.gl$')


# A web or social address as written by anyone: no "https://www.", tracking or closing slash. A bare platform says nothing.
def page(url):
    u = re.sub(r'^https?://(www\.)?', '', (url or '').strip().lower()).split('#')[0]
    if 'profile.php' not in u:
        u = u.split('?')[0]
    u = u.rstrip('/')
    return '' if re.fullmatch(r'(facebook|instagram|twitter|x|fb)\.com|linktr\.ee', u) else u


def host(url):
    try:
        return (urllib.parse.urlsplit(url if '//' in url else f'http://{url}').hostname or '').removeprefix('www.')
    except ValueError:
        return ''


# A website worth opening: the truck's own, by name (no bare numbers, no platform).
def own_site(url):
    h = host(url or '')
    if '.' not in h or h.endswith(('.local', '.internal')) or NOT_OWN.search(h):
        return False
    try:
        ipaddress.ip_address(h)
        return False
    except ValueError:
        return True


# ---- what a page says -----------------------------------------------------------------------------------------------------------

INSTAGRAM = re.compile(r'instagram\.com/([a-z0-9_.]{2,30})(?![a-z0-9_.])', re.I)
FACEBOOK = re.compile(r'facebook\.com/((?:(?:p|pages|people)/)?[a-z0-9_.\-%]{3,80}(?:/\d{5,})?)', re.I)
# Parts of the platforms themselves, and the accounts of website builders that their templates link to.
NOT_ACCOUNT = {'p', 'reel', 'reels', 'explore', 'accounts', 'embed', 'embed.js', 'stories', 'tv', 'share', 'about', 'developer', 'directory',
               'legal', 'web', 'sharer', 'sharer.php', 'share.php', 'dialog', 'plugins', 'tr', 'profile.php', 'login', 'login.php', 'home.php',
               'groups', 'events', 'hashtag', 'watch', 'photo', 'photo.php', 'story.php', 'permalink.php', 'help', 'policies', 'privacy',
               'business', 'wix', 'squarespace', 'wordpress', 'wordpressdotcom', 'godaddy', 'shopify', 'weebly', 'webflow', 'jimdo',
               'webnode', 'webnode_ag', 'eatbu',
               'instagram', 'facebook', 'your', 'yourpage', 'username'}


def accounts(pattern, text):
    found = collections.Counter()
    for m in pattern.finditer(text):
        name = m.group(1).rstrip('.')
        if name.lower().split('/')[0] not in NOT_ACCOUNT - {'p'} and name.lower() not in NOT_ACCOUNT:
            found[name] += 1
    return [name for name, _ in found.most_common(12)]


def extract(text):
    text = html.unescape(text).replace('\\/', '/').replace('%2F', '/').replace('%2f', '/')
    return accounts(INSTAGRAM, text), accounts(FACEBOOK, text)


# ---- which of them is the truck's ----------------------------------------------------------------------------------------------

# Words that describe a truck rather than name it, and words too common to tell one truck from another.
FILLER = set('the a an and of by on at la le les de des du el los las il di da und der die das food foods foodtruck foodtrucks truck trucks '
             'cart van wagon stand mobile kitchen catering company co llc inc ltd gmbh street'.split())
COMMON = set('pizza pizzas burger burgers coffee cafe bbq barbecue grill taco tacos ice cream gelato donut donuts crepe crepes kebab hot dog dogs '
             'sushi bar shop house express king original best good fresh mr mrs chez casa fries chips sandwich sandwiches waffle waffles '
             'bakery juice smoothie noodle thai mexican indian chicken vegan'.split())


def words(name):
    s = unicodedata.normalize('NFKD', (name or '').split(' - ')[0].casefold().replace('&', ' and '))
    return re.findall(r'[a-z0-9]+', re.sub(r"['’`´\u0300-\u036f]", '', s))


def squash(s):
    return re.sub(r'[^a-z0-9]', '', s.lower())


# Is this account name (letters and digits) the truck's name?
def carries(account, name):
    w = words(name)
    full, telling = ''.join(w), ''.join(x for x in w if x not in FILLER)
    strong = [x for x in w if x not in FILLER | COMMON]
    if not strong or len(telling) < 4:  # "Pizza Truck", "Coffee Cart": too little to go by
        return False
    bare = re.sub(r'foodtrucks?|truck|official', '', account)
    return (telling in account or telling in bare or full in account
            or (len(bare) >= 5 and len(bare) * 2 >= len(telling) and (full.startswith(bare) or telling.startswith(bare))))


# Sites made with a builder carry their own name before the builder's.
BUILDERS = {'wixsite', 'square', 'squarespace', 'wordpress', 'blogspot', 'weebly', 'webnode', 'eatbu', 'jimdofree', 'godaddysites',
            'tumblr', 'canva'}


# A website's own name: "paisanifoodtruck" of paisanifoodtruck.com.
def label(url):
    parts = host(url).split('.')
    if len(parts) > 2 and (len(parts[-2]) <= 3 or parts[-2] in BUILDERS or parts[-1] == 'site'):
        parts = parts[:-1]
    return squash(parts[-2]) if len(parts) > 1 else ''


def alike(a, b):
    return min(len(a), len(b)) >= 5 and (a in b or b in a)


# The account and the website share a name, and it starts with the truck's first telling word ("beaversdonuts" both times, of
# "Beavers Coffee & Donuts").
def matches_site(account, domain, name):
    first = next((w for w in words(name) if w not in FILLER | COMMON), '')
    return len(first) >= 4 and first in domain and alike(account, domain)


def pick(name, site, found, kind):
    named = []
    for account in found:
        part = account
        if kind == 'facebook':  # "p/Name-1000123" and "pages/Name/123" carry the name inside
            bits = account.split('/')
            part = re.sub(r'-\d{5,}$', '', bits[1]) if bits[0].lower() in ('p', 'pages', 'people') and len(bits) > 1 else bits[0]
        key = squash(part)
        if not key or key.isdigit():
            continue
        domain = label(site)
        if words(name):
            ok = carries(key, name) or (carries(domain, name) and alike(key, domain)) or matches_site(key, domain, name)
        else:  # a name in another alphabet: only the one account that matches the website's own name
            ok = len(found) == 1 and alike(key, domain)
        if ok:
            named.append(account)
    return min(named, key=lambda a: (len(a), found.index(a))) if named else None  # a chain's main account is the shortest


# Fills in the Instagram and Facebook pages trucks are missing, from what their own websites link to. A website shared by many
# trucks of different names (a food truck park, a festival, a directory) speaks for none of them.
def add_site_links(trucks, found):
    names = collections.defaultdict(set)
    for t in trucks:
        if t.get('website'):
            names[page(t['website'])].add(''.join(x for x in words(t['name']) if x not in FILLER) or t['name'])
    added = collections.Counter()
    for t in trucks:
        site = t.get('website')
        read = found.get(page(site)) if site else None
        if not read or len(names[page(site)]) > 3 or not own_site(site):
            continue
        for kind, key, base in (('instagram', 'ig', 'https://www.instagram.com/'), ('facebook', 'fb', 'https://www.facebook.com/')):
            account = None if t.get(kind) else pick(t['name'], site, read.get(key, []), kind)
            if account:
                t[kind] = base + account
                added[kind] += 1
    return added


# ---- reading the websites ------------------------------------------------------------------------------------------------------

def get(url, limit, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': AGENT, 'Accept': 'text/html,*/*;q=0.5'}), timeout=timeout) as r:
        data = r.read(limit)
        if r.headers.get('Content-Encoding') == 'gzip':
            data = gzip.decompress(data)
        return data.decode(r.headers.get_content_charset() or 'utf-8', 'replace')


def allowed(url):
    parts = urllib.parse.urlsplit(url)
    try:
        text = get(f'{parts.scheme}://{parts.netloc}/robots.txt', 200_000, timeout=10)
    except Exception:
        return True  # no rules to read
    rules = urllib.robotparser.RobotFileParser()
    rules.parse(text.splitlines())
    return rules.can_fetch(AGENT, url)


def read_site(url):
    url = url.strip() if '//' in url else f'http://{url.strip()}'
    try:
        if urllib.parse.urlsplit(url).scheme not in ('http', 'https') or not allowed(url):
            return None
        ig, fb = extract(get(url, 1_500_000))
        return {'ok': True, 'ig': ig, 'fb': fb}
    except Exception:  # dead, blocked, slow or broken: tried again another time
        return None


# The websites to open now: those of trucks missing a page, not read lately.
def due(trucks, links, today):
    sites = {}
    for t in trucks:
        site = t.get('website')
        if site and own_site(site) and page(site) and not (t.get('instagram') and t.get('facebook')):
            sites.setdefault(page(site), site)
    age = lambda entry: (today - datetime.date.fromisoformat(entry['day'])).days
    return {k: url for k, url in sites.items() if k not in links or age(links[k]) >= (90 if links[k]['ok'] else 30)}


def crawl(sites, links, today, save):
    done = ok = 0
    saved = time.time()
    with concurrent.futures.ThreadPoolExecutor(20) as pool:
        jobs = {pool.submit(read_site, url): key for key, url in sites.items()}
        for job in concurrent.futures.as_completed(jobs):
            key, result = jobs[job], job.result()
            ok += bool(result)
            done += 1
            links[key] = {**links.get(key, {'ig': [], 'fb': []}), **(result or {'ok': False}), 'day': today.isoformat()}
            if time.time() - saved > 600:  # a run cut short keeps what it has read
                save()
                saved = time.time()
                print(f'{done} of {len(sites)} read, {ok} opened', flush=True)
    return ok


def main():
    args = argparse.ArgumentParser()
    args.add_argument('--trucks', help='a JSON list of trucks, instead of the published list')
    args.add_argument('--out', help='where to keep the links, instead of the storage')
    args.add_argument('--sample', type=int, help='open only this many, picked at random')
    args = args.parse_args()
    today = datetime.date.today()

    def aws(*a):
        return subprocess.run(['aws', 's3', *a, '--endpoint-url', os.environ['S3_ENDPOINT']], check=True, capture_output=True, text=True)

    if args.trucks:
        with open(args.trucks) as f:
            trucks = json.load(f)
        links = {}
        if os.path.exists(args.out):
            with open(args.out) as f:
                links = json.load(f)
        path = args.out
    else:
        bucket = f's3://{os.environ["S3_BUCKET"]}'
        work = tempfile.mkdtemp()
        aws('cp', f'{bucket}/trucks/', f'{work}/trucks/', '--recursive', '--exclude', 'photos/*', '--only-show-errors')
        trucks = []
        for name in os.listdir(f'{work}/trucks'):
            if re.fullmatch(r'-?\d+_-?\d+\.json', name):
                with open(f'{work}/trucks/{name}', 'rb') as f:
                    data = f.read()
                trucks += json.loads(gzip.decompress(data) if data[:2] == b'\x1f\x8b' else data)['trucks']
        if not trucks:
            sys.exit('The published truck list could not be read.')
        path = f'{work}/links.json'
        if aws('ls', f'{bucket}/trucks-build/').stdout.split().count('links.json'):
            aws('cp', f'{bucket}/trucks-build/links.json', path, '--only-show-errors')
        links = {}
        if os.path.exists(path):
            with open(path) as f:
                links = json.load(f)

    def save():
        with open(path, 'w') as f:
            json.dump(links, f, separators=(',', ':'))
        if not args.trucks:
            aws('cp', path, f'{bucket}/trucks-build/links.json', '--content-type', 'application/json', '--cache-control', 'max-age=60',
                '--only-show-errors')

    listed = {page(t['website']) for t in trucks if t.get('website')}
    links = {k: v for k, v in links.items() if k in listed}
    sites = due(trucks, links, today)
    if args.sample:
        sites = {k: sites[k] for k in random.Random(1).sample(sorted(sites), min(args.sample, len(sites)))}
    print(f'{len(trucks)} trucks, {len(sites)} websites to read', flush=True)
    ok = crawl(sites, links, today, save)
    save()
    print(f'read {len(sites)} websites, {ok} opened; {sum(bool(v["ig"]) for v in links.values())} link an Instagram page and '
          f'{sum(bool(v["fb"]) for v in links.values())} a Facebook page')
    if len(sites) >= 50 and ok < len(sites) * 0.2:
        sys.exit('Very few websites opened: something is wrong with the run, not the sites.')


if __name__ == '__main__':
    main()
