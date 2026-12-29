#!/usr/bin/env python3
"""Once a week: looks through the big open data catalogs for city lists of food trucks and street food stalls that we have not
looked at yet, and writes them to trucks-build/discover.json (the admin page shows it). It adds nothing to the map by itself:
a person reads each list's licence and contents first, then either a source is added to build_trucks.py or the list is noted
in REVIEWED below. A city that only promotes its trucks on a web page, with no open data, is not found this way.

  python3 pipeline/maps/find_truck_lists.py          (with the storage keys; DRY=true only prints what it would write)

Each catalog stands on its own: one that fails keeps what it showed last time, and the run ends as failed (GitHub emails that).
"""
import datetime, json, os, re, subprocess, sys, tempfile, time, urllib.parse, urllib.request

NOW = datetime.datetime.now(datetime.timezone.utc)
RUN = '{}/{}/actions/runs/{}'.format(*(os.environ.get(k, '') for k in ('GITHUB_SERVER_URL', 'GITHUB_REPOSITORY', 'GITHUB_RUN_ID')))
ABOUT = re.compile(r'food.?truck|food.?van|mobile.?(food|vend)|street.?(food|vend)|food.?vendor|commerces? ambulant|camions?.?(cantine|restaurant)', re.I)
NOT_A_LIST = re.compile(r'regulat|restrict|survey|violat|complaint|inspection|historic|proposed|crime|citation|buffer|zoning|classification|standard for|campus', re.I)
PICTURE = re.compile(r'photo|image|picture|logo|cover|avatar', re.I)
TERMS = ('food truck', 'foodtruck', 'mobile food', 'mobile food vendor', 'street food vendor', 'food vendor', 'food van', 'commerce ambulant')

# Lists already looked at: catalog key -> what was decided. Anything here is not shown again.
REVIEWED = {
    'arcgis/437d8cb34b58481b9d7b07ea88912b0c': 'in the app',
    'socrata/qweb-m8r8': 'in the app',
    'arcgis/c19b504d5d654ad68c5678ce8610d250': 'one event only (Dunkerque tall ships festival, July 2025)',
    'arcgis/74cf6f11ee3b4f3899e268e39768cf96': 'good list (Geneva), but no licence stated: ask the city before using it',
    'arcgis/2fcecf320e8a4f198f5485a2719f4205': 'current list (Hermiston), but no licence stated',
    'open.canada.ca/49a62ebe-25da-4414-95b2-a2fc94100755': 'archive (Montreal): the live calendar returns nothing',
    'ods/les-food-trucks-a-evry-courcouronnes@courcouronnes-grandparissud': 'old list (2022), no licence stated',
    'arcgis/4c4a9414f60c4596a1461b0d385c6c2f': 'old list (Petit-Caux, 2023), no licence stated',
    'arcgis/e724b2cd33364bf88d7f44050f18af6e': 'old list (Buda, permits ran out in 2025), no licence stated',
    'arcgis/62b151889a9f45f09259b7f9c6513c8b': 'names of people, old (Baltimore, 2023), no licence stated',
    'arcgis/331876c8e15b4e608cbbfabdef2abce9': 'in the app',
    'ods/points-de-foodtrucks-hebdomadaires@saint-maur': 'in the app',
    'www.data.qld.gov.au/bne-food-trucks-vehicles': 'in the app',
    'www.data.qld.gov.au/bne-food-trucks-locations': 'in the app',
    'www.data.qld.gov.au/bne-food-trucks-bookings': 'in the app',
    'arcgis/70ee4d8523ce4ecfbd49438ee9fbabd8': 'all food shops, not trucks',
    'socrata/shq3-zfaz': 'business addresses, not where they sell',
    'europa/https-data-evrycourcouronnes-fr-explore-dataset-les-food-trucks-a-evry-courcouronnes-': 'copy of another listing',
    'europa/https-data-nantesmetropole-fr-explore-dataset-244400404_localisation-foodtrucks-nantes-': 'copy of another listing',
    'arcgis/b0acdcd6f96940338fff813967b1acf5': 'could not be read',
    'arcgis/1a8356816aa44550ad4b364ac34d6449': 'events or an older copy',
    'arcgis/5349fd26bc014c2c925c8b5e916af4cf': 'events or an older copy',
    'arcgis/86c3007f678148e99c76c33720603486': 'events or an older copy',
    'arcgis/c4d1a40875b94d44a1622b9ace02ff55': 'events or an older copy',
    'ods/bne-food-trucks-bookings@prod-brisbane-queensland': 'in the app',
    'ods/bne-food-trucks-locations@prod-brisbane-queensland': 'in the app',
    'ods/bne-food-trucks-vehicles@prod-brisbane-queensland': 'in the app',
    'ods/bxl_food_trucks_commerces_ambulants@bruxellesdata': 'in the app',
    'ods/food-vendors@vancouver': 'in the app',
    'arcgis/18e36984f3c043b2a9fed5cafd46d702': 'licences or permits, no place where they sell',
    'arcgis/78dab0e451ce46bf93905395eb791128': 'licences or permits, no place where they sell',
    'arcgis/aaba31fb92184ea3a93680e25abcc462': 'licences or permits, no place where they sell',
    'arcgis/c57b1edba41845d2a7b1ac94161d5ffe': 'licences or permits, no place where they sell',
    'arcgis/c61a44ccc10145e89d234131a67ac7c1': 'licences or permits, no place where they sell',
    'arcgis/f2d322e5796e422cb94fcd1cf3e08670': 'licences or permits, no place where they sell',
    'arcgis/f88f9c6e604d4d689a72de39d41318e2': 'licences or permits, no place where they sell',
    'ods/active-food-permits@analyzemorrisville': 'licences or permits, no place where they sell',
    'arcgis/246df10fc7c54cd883bd74606e8915c6': 'names of people or no usable truck names',
    'arcgis/51ce89da5cd946f6bfcf9397984cf042': 'names of people or no usable truck names',
    'arcgis/c31965f56e454aa4a424cd8ce184284f': 'names of people or no usable truck names',
    'ckan.publishing.service.gov.uk/babergh-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'ckan.publishing.service.gov.uk/forest-heath-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'ckan.publishing.service.gov.uk/ipswich-borough-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'ckan.publishing.service.gov.uk/mid-suffolk-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'ckan.publishing.service.gov.uk/mobile-food-vendors-street-traders-pcc': 'no file behind the listing',
    'ckan.publishing.service.gov.uk/peterborough-mobile-food-vendors-street-traders': 'no file behind the listing',
    'ckan.publishing.service.gov.uk/st-edmundsbury-borough-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'ckan.publishing.service.gov.uk/suffolk-costal-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'ckan.publishing.service.gov.uk/waveney-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'europa/babergh-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'europa/forest-heath-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'europa/ipswich-borough-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'europa/mid-suffolk-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'europa/mobile-food-vendors-street-traders-pcc': 'no file behind the listing',
    'europa/peterborough-mobile-food-vendors-street-traders': 'no file behind the listing',
    'europa/st-edmundsbury-borough-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'europa/suffolk-costal-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'europa/waveney-district-council-mobile-food-vendors-street-traders': 'no file behind the listing',
    'arcgis/01e6470aca0b417ebc8e60945dfd3511': 'not a city list (student, private, campus or event)',
    'arcgis/129dce3b4bc0410a8d3d160949b103cd': 'not a city list (student, private, campus or event)',
    'arcgis/1869350b9f864f4989222283f1979e03': 'not a city list (student, private, campus or event)',
    'arcgis/2caeafd3681543999329aa369c62bbd0': 'not a city list (student, private, campus or event)',
    'arcgis/2f7f3a1af5a74ea2b4d9cc690cd0061d': 'not a city list (student, private, campus or event)',
    'arcgis/305a5f4f04cf4f8384aedabda2a2c922': 'not a city list (student, private, campus or event)',
    'arcgis/31d9cce047414d1085f8f722bfae7702': 'not a city list (student, private, campus or event)',
    'arcgis/3620db9cc22c421989908c3e77a119c3': 'not a city list (student, private, campus or event)',
    'arcgis/38666519f27f44d1accf4439836be52f': 'not a city list (student, private, campus or event)',
    'arcgis/3bb1311f29f34f30bff212e39b6cadb7': 'not a city list (student, private, campus or event)',
    'arcgis/3dc63095c90746f49fff92d781c2bbc1': 'not a city list (student, private, campus or event)',
    'arcgis/472fccf45fac458bae4398a025bc91ac': 'not a city list (student, private, campus or event)',
    'arcgis/4933b273006d422f810134b21fb3b0c7': 'not a city list (student, private, campus or event)',
    'arcgis/4add9d566076418da7b10c2fd9673964': 'not a city list (student, private, campus or event)',
    'arcgis/521c6839b2e04d619ba67638e7d3de67': 'not a city list (student, private, campus or event)',
    'arcgis/57a029d7a7ff4ccfae3553c2adcc4346': 'not a city list (student, private, campus or event)',
    'arcgis/5e548d7cc949471aa1b49a27d62e256d': 'not a city list (student, private, campus or event)',
    'arcgis/6612121fb1934fda83352ba0f5987038': 'not a city list (student, private, campus or event)',
    'arcgis/6b76bc92c4f54ddabbd1d1d6ffc8a77c': 'not a city list (student, private, campus or event)',
    'arcgis/6e3520f12f5a48e4a6bd71a33654820a': 'not a city list (student, private, campus or event)',
    'arcgis/707bb31534844360a04f2bd936278dd4': 'not a city list (student, private, campus or event)',
    'arcgis/7a2db92610d84bf8aafc2766da0e25fa': 'not a city list (student, private, campus or event)',
    'arcgis/7f790f5890774c7e90e6e1091c444244': 'not a city list (student, private, campus or event)',
    'arcgis/823094cc9abf4862b231e54ac379584d': 'not a city list (student, private, campus or event)',
    'arcgis/85e0ac735e7c4a96a69b099b4586b37a': 'not a city list (student, private, campus or event)',
    'arcgis/911d4456fa9c494c89e9fabeb8b46a7e': 'not a city list (student, private, campus or event)',
    'arcgis/9892f42c678e48a9a537383ea75947bc': 'not a city list (student, private, campus or event)',
    'arcgis/9a3311ae659641db96f4e680afc77bd8': 'not a city list (student, private, campus or event)',
    'arcgis/a292ea5fbd5042c7afa561b8b8056439': 'not a city list (student, private, campus or event)',
    'arcgis/a6f0ca3b33dd4ecfb1670be9f539144c': 'not a city list (student, private, campus or event)',
    'arcgis/a8fa247ac08e498e92a048107d7f8cee': 'not a city list (student, private, campus or event)',
    'arcgis/b0bf2e5ee4bd42bfab526f1b0a23a5c6': 'not a city list (student, private, campus or event)',
    'arcgis/b12336b05ae646a7b40b729b3463c3eb': 'not a city list (student, private, campus or event)',
    'arcgis/d966b902c0764ec5aad123f726fefd98': 'not a city list (student, private, campus or event)',
    'arcgis/dc15c3d8a6314749a5f9ebad0850ac0d': 'not a city list (student, private, campus or event)',
    'arcgis/dd7739cdff73496e85ea737d91fc52af': 'not a city list (student, private, campus or event)',
    'arcgis/e25e74e3b976496d944a87d4b5092929': 'not a city list (student, private, campus or event)',
    'arcgis/e96c2093753047648df6292e942024a6': 'not a city list (student, private, campus or event)',
    'arcgis/f0b90ce1b36e4e098f0e46b320d9acb7': 'not a city list (student, private, campus or event)',
    'arcgis/f3d6a800f4c248a1bde34a72495e039c': 'not a city list (student, private, campus or event)',
    'arcgis/f551db70350041599565748459cc63d5': 'not a city list (student, private, campus or event)',
    'arcgis/f80c2d6675be4dc1978a64eb546e4312': 'not a city list (student, private, campus or event)',
    'europa/https-www-arcgis-com-home-item-html-id-f551db70350041599565748459cc63d5-sublayer-1~~1': 'not a city list (student, private, campus or event)',
    'arcgis/227b51f0a79b4360a0b7d9ca62bb447b': 'old copy',
    'arcgis/251639a667df42089f914b64c924ffbd': 'old copy',
    'arcgis/4c409bc819b14bc0bffbb0258cfaa1ff': 'old copy',
    'arcgis/61161df7b51440da800aa61a37b34fbb': 'old copy',
    'arcgis/647c5681078b421ebe8072077d4e578c': 'old copy',
    'arcgis/86b20cc5180240f1943e9d401202e590': 'old copy',
    'arcgis/89614c7cd266456cb876af2a1e13e1e2': 'old copy',
    'socrata/u7ik-g787': 'old licence list, no map positions',
    'arcgis/4f4171831370446ebdfd25a92266aee0': 'old list',
    'arcgis/bb19bbe9dcee418b9fdc8852b7bba41f': 'old list',
    'socrata/gebe-5qkn': 'old list, no map positions',
    'arcgis/7581c7e58451418eae9b1b8c0f15a324': 'one unnamed point',
    'arcgis/c3fe57b3515e46788c32ba4b73e2fad5': 'only three entries',
    'arcgis/06fb250a23ab463698cb3d99ee0f381d': 'spots only, no truck names',
    'arcgis/16753f9a6082491c9f9f163d5ec50f8f': 'spots only, no truck names',
    'arcgis/47d74f8776b34006940dd494654415f6': 'spots only, no truck names',
    'arcgis/4b1cf7e6cf3846bc84d380f48fb1a5fd': 'spots only, no truck names',
    'arcgis/4f181330b2464dd6935d26c0df990c25': 'spots only, no truck names',
    'arcgis/50f7038ccd8146bbbc2da7dfc3e8e61c': 'spots only, no truck names',
    'arcgis/5a7b708805644d8abbbbb18f21a2930d': 'spots only, no truck names',
    'arcgis/8971dfe21710484cb6d74499a61b896b': 'spots only, no truck names',
    'arcgis/c300303f14e3421380e2d88246c1f6af': 'spots only, no truck names',
    'arcgis/d3e1ec235e204b2bbfa25fada6bedbf0': 'spots only, no truck names',
    'arcgis/f91762c24d434656ba3e7647a62c5be4': 'spots only, no truck names',
    'arcgis/fc740e74ad3e4498866607722c39cc5e': 'spots only, no truck names',
    'ods/244400404_localisation-foodtrucks-nantes@nantesmetropole': 'spots only, no truck names',
    'socrata/pc49-tvcw': 'spots only, no truck names',
    'ckan.publishing.service.gov.uk/number-of-take-away-food-shops-and-mobile-food-stands1': 'statistics',
    'europa/exygl': 'statistics',
    'europa/number-of-take-away-food-shops-and-mobile-food-stands1': 'statistics',
    'arcgis/2af54b87c76e490b8a2942cca3830a91': 'zones or spots, no truck names',
    'arcgis/4510873bde6f47dab3af0c78280a2347': 'zones or spots, no truck names',
    'arcgis/4d45bfb84a9b42cba95f665b1faa07c6': 'zones or spots, no truck names',
    'arcgis/56b6332368f34915b182df65693b1036': 'zones or spots, no truck names',
    'arcgis/5ae3b2b491be47d6b388b907d4643c18': 'zones or spots, no truck names',
    'arcgis/664ee6ec5d1a47bdb920521b32033c12': 'zones or spots, no truck names',
    'arcgis/67a32efa2ca5480190e51b81a39d1cdd': 'zones or spots, no truck names',
    'arcgis/6c57da2c255d497697c9d56368ac4abf': 'zones or spots, no truck names',
    'arcgis/7a2ad14361914370bc326fcf28befd00': 'zones or spots, no truck names',
    'arcgis/83767f66be1f4cf3931fa92c11f04d7c': 'zones or spots, no truck names',
    'arcgis/883c7248a6144d66bf30ac657a327d21': 'zones or spots, no truck names',
    'arcgis/8a45deb773294e0ba50284c7a069bba8': 'zones or spots, no truck names',
    'arcgis/9042b4537b3748c09186521e38aaf63e': 'zones or spots, no truck names',
    'arcgis/a4e50a0fee92402ba5609fa1746788ad': 'zones or spots, no truck names',
    'arcgis/ab8be2caa318451fb1fef8ecdb268963': 'zones or spots, no truck names',
    'arcgis/b6c7a3ae9360431c9e1d04a11d3b01f3': 'zones or spots, no truck names',
    'arcgis/bf7f0649cf1d4da6960aafafef583379': 'zones or spots, no truck names',
    'arcgis/c0222d0d62b14487a80945cceaa4a351': 'zones or spots, no truck names',
    'arcgis/c3c479049d394b8e85a6089cf75e0dba': 'zones or spots, no truck names',
    'arcgis/d99fef6597c84c1ca5e2844ff1ad408f': 'zones or spots, no truck names',
    'arcgis/e05b93650d0a47ab846db46d2ba08b05': 'zones or spots, no truck names',
    'arcgis/fe20e14552864f5f943273004b216da0': 'zones or spots, no truck names',
    'socrata/uxum-hzga': 'zones or spots, no truck names',
}


def fetch(url):
    for attempt in range(3):
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'map-build/1.0'}), timeout=60))
        except Exception:
            if attempt == 2:
                raise
            time.sleep(10)


def quote(text):
    return urllib.parse.quote(text)


def plain_text(html):
    return ' '.join(re.sub(r'<[^>]+>', ' ', str(html or '')).split())[:90]


def item(key, title, by='', url='', rows=None, updated='', licence='', photos=None):
    return {'key': key, 'title': plain_text(title), 'by': plain_text(by), 'url': url, 'rows': rows,
            'updated': str(updated or '')[:10], 'licence': plain_text(licence), 'photos': photos}


# ===== The catalogs. Each returns every list it has that is about food trucks, or raises. =====

def opendatasoft():
    for term in TERMS:
        for r in fetch(f'https://data.opendatasoft.com/api/explore/v2.1/catalog/datasets?limit=100&where={quote(chr(34) + term + chr(34))}')['results']:
            m = r.get('metas', {}).get('default', {})
            yield item(f'ods/{r["dataset_id"]}', m.get('title'), m.get('publisher'), f'https://data.opendatasoft.com/explore/dataset/{r["dataset_id"]}/',
                       m.get('records_count'), m.get('modified'), m.get('license'),
                       any(f.get('type') == 'file' or PICTURE.search(f['name']) for f in r.get('fields', [])))


def socrata():
    for term in TERMS:
        for r in fetch(f'https://api.us.socrata.com/api/catalog/v1?limit=100&only=datasets&q={quote(term)}')['results']:
            x, m = r['resource'], r['metadata']
            yield item(f'socrata/{x["id"]}', x['name'], m['domain'], r.get('permalink') or r.get('link'), None, x.get('data_updated_at'),
                       m.get('license'), any(PICTURE.search(c) for c in x.get('columns_field_name') or []))


def arcgis():
    for term in TERMS:
        for f in fetch(f'https://hub.arcgis.com/api/search/v1/collections/all/items?limit=100&q={quote(term)}')['features']:
            p = f['properties']
            if p.get('type') not in ('Feature Service', 'Feature Layer'):
                continue
            day = datetime.date.fromtimestamp(p['modified'] / 1000).isoformat() if p.get('modified') else ''
            yield item(f'arcgis/{f["id"]}', p.get('title'), p.get('source') or p.get('owner'), f'https://hub.arcgis.com/datasets/{f["id"]}',
                       None, day, p.get('licenseInfo'))


def ckan(site, page):
    def search():
        for term in TERMS:
            for r in fetch(f'{site}/api/3/action/package_search?rows=100&q={quote(chr(34) + term + chr(34))}')['result']['results']:
                title = r.get('title_translated', {}).get('en') or r.get('title')
                by = (r.get('organization') or {}).get('title')
                yield item(f'{urllib.parse.urlparse(site).netloc}/{r["name"]}', title, by, f'{page}/{r["name"]}', None,
                           r.get('metadata_modified'), r.get('license_title'))
    return search


def europe():
    for term in TERMS:
        found = fetch(f'https://data.europa.eu/api/hub/search/search?filters=dataset&limit=100&q={quote(chr(34) + term + chr(34))}')
        for r in found['result']['results']:
            title = r.get('title') or {}
            catalog = (r.get('catalog') or {}).get('title') or {}
            yield item(f'europa/{r["id"]}', title.get('en') or next(iter(title.values()), ''), catalog.get('en') or next(iter(catalog.values()), ''),
                       f'https://data.europa.eu/data/datasets/{r["id"]}', None, r.get('modified'))


CATALOGS = (
    ('Opendatasoft', opendatasoft),
    ('Socrata (mostly US)', socrata),
    ('ArcGIS Hub', arcgis),
    ('data.europa.eu', europe),
    ('open.canada.ca', ckan('https://open.canada.ca/data', 'https://open.canada.ca/data/en/dataset')),
    ('data.gov.uk', ckan('https://ckan.publishing.service.gov.uk', 'https://www.data.gov.uk/dataset')),
    # Australia state by state (the national catalog answers automated searches with an error).
    ('data.qld.gov.au', ckan('https://www.data.qld.gov.au', 'https://www.data.qld.gov.au/dataset')),
    ('data.nsw.gov.au', ckan('https://data.nsw.gov.au/data', 'https://data.nsw.gov.au/data/dataset')),
    ('data.vic.gov.au', ckan('https://discover.data.vic.gov.au', 'https://discover.data.vic.gov.au/dataset')),
    ('data.sa.gov.au', ckan('https://data.sa.gov.au/data', 'https://data.sa.gov.au/data/dataset')),
    ('data.wa.gov.au', ckan('https://catalogue.data.wa.gov.au', 'https://catalogue.data.wa.gov.au/dataset')),
)


def look(search):
    found = {}
    for x in search():
        if ABOUT.search(x['title']) and not NOT_A_LIST.search(x['title']):
            found[x['key']] = x
    return found


# ===== Storage =====

def aws(*args, **kw):
    return subprocess.run(['aws', 's3', *args, '--endpoint-url', os.environ['S3_ENDPOINT']], **kw)


def last_report():
    where = f's3://{os.environ["S3_BUCKET"]}/trucks-build/'
    listed = aws('ls', where, capture_output=True, text=True, check=True).stdout
    if not any(line.split()[-1] == 'discover.json' for line in listed.splitlines() if line.strip()):
        return {}
    return json.loads(aws('cp', f'{where}discover.json', '-', capture_output=True, check=True).stdout)


def store(report):
    with tempfile.NamedTemporaryFile() as f:
        f.write(json.dumps(report, ensure_ascii=False).encode())
        f.flush()
        aws('cp', f.name, f's3://{os.environ["S3_BUCKET"]}/trucks-build/discover.json', '--only-show-errors',
            '--content-type', 'application/json', '--cache-control', 'max-age=60', check=True)


def main():
    dry = os.environ.get('DRY') == 'true'
    last = {} if dry else last_report()
    before = {x['key']: x for x in last.get('lists', [])}
    catalogs, lists, same = {}, [], set()
    for name, search in CATALOGS:
        try:
            found = look(search)
            catalogs[name] = {'ok': True, 'found': len(found)}
        except Exception as e:
            found = {k: x for k, x in before.items() if x.get('catalog') == name}
            catalogs[name] = {'ok': False, 'found': len(found), 'note': f'{type(e).__name__}: {e}'[:200]}
        print(f'{name}: {catalogs[name]}')
        for key, x in found.items():
            title = re.sub(r'[^a-z0-9]', '', (x['title'] + x['by']).lower())
            if key in REVIEWED or title in same:
                continue
            same.add(title)
            x['catalog'] = name
            x['first_seen'] = before.get(key, {}).get('first_seen') or NOW.date().isoformat()
            lists.append(x)
    lists.sort(key=lambda x: (x['first_seen'], x['title']), reverse=True)
    report = {'checked': NOW.isoformat(timespec='seconds'), 'run': RUN, 'catalogs': catalogs, 'lists': lists}
    print(f'{len(lists)} list(s) waiting for a look')
    if dry:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        store(report)
    failed = [n for n, c in catalogs.items() if not c['ok']]
    if failed:
        sys.exit(f'Could not search: {", ".join(failed)}. The other catalogs were searched.')


if __name__ == '__main__':
    main()
