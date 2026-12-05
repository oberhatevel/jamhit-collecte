#!/usr/bin/env python3
"""Photos libres (Wikimedia Commons) des studios, salles et groupes de l'annuaire JamHit (02/12/2026 ; lancé par
.github/workflows/lieux.yml, mode « photos » ; non mis en ligne).

    python3 tools/photos.py [--minutes 40]

Pour chaque fiche sans photo (api/photos.php?a=todo), dans cet ordre :
  1. lieu venu d'OpenStreetMap : étiquettes `wikimedia_commons` (fichier ou catégorie), `image` (adresse de Commons seulement)
     et `wikidata` de l'objet (relues par l'API Overpass) ;
  2. élément Wikidata (étiquette du lieu, fiche Wikidata du groupe, ou identifiant MusicBrainz P434) : image principale P18 ;
  3. lieu : photos de Commons prises à moins de 200 m dont le titre cite le nom du lieu (prudence : nom d'au moins 5 lettres
     hors mots courants, tous ses mots présents dans le titre).
Puis auteur et licence de chaque fichier (mention obligatoire, affichée sous la photo) et vignette de 500 px.
Jamais de photo de Google, d'un annuaire ou d'un site tiers : seulement Commons, où tout fichier est sous licence libre.
Wikimedia : une requête à la fois, agent identifié, `maxlag`. Résultats envoyés au serveur ; rien n'est écrit dans le dépôt."""
import json, os, re, sys, time, unicodedata, urllib.parse, urllib.request

API = os.environ.get('JAMHIT_PHOTOS_API', 'https://jamhit.fr/api/photos.php')
TOKEN = os.environ.get('JAMHIT_TOKEN', '')
UA = 'JamHitPhotos/1.0 (annuaire des lieux et groupes de musique ; +https://jamhit.fr/annuaire/)'
COMMONS = 'https://commons.wikimedia.org/w/api.php'
WDQS = 'https://query.wikidata.org/sparql'
OVERPASS = ['https://overpass-api.de/api/interpreter', 'https://overpass.private.coffee/api/interpreter', 'https://overpass.kumi.systems/api/interpreter']
WIDTH = 500   # largeur standard des vignettes de Wikimedia

def http(url, data=None, timeout=90, headers=None):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def api(action, payload=None, extra='', tries=4):
    data = json.dumps(payload).encode() if payload is not None else None
    for t in range(tries):
        try:
            return json.loads(http(f'{API}?a={action}&k={urllib.parse.quote(TOKEN)}{extra}', data, 120, {'Content-Type': 'application/json'} if data else None))
        except Exception as e:
            if t == tries - 1: raise
            print(f'  serveur JamHit ({action}) : {e}, nouvel essai', flush=True); time.sleep(10 * (t + 1))

def get_json(url, params=None, tries=3, data=None, headers=None):
    for t in range(tries):
        try:
            return json.loads(http(url + ('?' + urllib.parse.urlencode(params) if params else ''), data, 120, headers))
        except Exception as e:
            if t == tries - 1: print(f'  {url.split("/")[2]} : {e}', flush=True); return None
            time.sleep(5 * (t + 1))

# ---- noms de fichiers ----
def clean_file(name, svg=False):
    """« File:Le 106.jpg » / « Fichier:… » / « Le_106.jpg » → « Le 106.jpg » (ou '' si ce n'est pas une image ; SVG seulement pour un logo)."""
    name = urllib.parse.unquote(str(name or '')).strip()
    name = re.sub(r'^(file|fichier|image)\s*:\s*', '', name, flags=re.I).replace('_', ' ').strip()
    ext = r'\.(jpe?g|png|webp|gif|tiff?|svg)$' if svg else r'\.(jpe?g|png|webp|gif|tiff?)$'
    return name if re.search(ext, name, re.I) and len(name) <= 240 else ''

def file_from_url(u, svg=False):
    """Adresse d'une image de Commons (page du fichier, Special:FilePath ou upload.wikimedia.org, vignette comprise) → nom du fichier."""
    u = str(u or '').strip()
    m = re.match(r'https?://commons\.(?:m\.)?wikimedia\.org/wiki/(?:Special:FilePath/|File:|Fichier:)([^?#]+)', u, re.I)
    if m: return clean_file(m.group(1), svg)
    m = re.match(r'https?://upload\.wikimedia\.org/wikipedia/commons/thumb/[0-9a-f]/[0-9a-f]{2}/([^/?#]+)/', u)
    if m: return clean_file(m.group(1), svg)
    m = re.match(r'https?://upload\.wikimedia\.org/wikipedia/commons/[0-9a-f]/[0-9a-f]{2}/([^/?#]+)$', u)
    return clean_file(m.group(1), svg) if m else ''

def file_from_tags(tags):
    """Étiquettes OpenStreetMap → (fichier, catégorie, élément Wikidata)."""
    f, cat = '', ''
    wc = str(tags.get('wikimedia_commons', '')).split(';')[0].strip()
    if re.match(r'^category:', wc, re.I): cat = wc.split(':', 1)[1].strip()
    elif wc: f = clean_file(wc)
    if not f:
        img = str(tags.get('image', '')).split(';')[0].strip()
        f = clean_file(img) if re.match(r'^(file|fichier):', img, re.I) else file_from_url(img)
    wd = str(tags.get('wikidata', '')).strip()
    return f, cat, wd if re.match(r'^Q\d{1,12}$', wd) else ''

# ---- noms des lieux ----
STOP = set('''le la les l de du des d et a au aux en un une the of and sur sous chez
salle salles studio studios bar cafe restaurant theatre espace centre center club pub cave lieu maison local locaux
repetition repetitions musique musiques music concert concerts live scene association asso son sons'''.split())
def words(s):
    s = unicodedata.normalize('NFKD', str(s or '').lower()); s = ''.join(c for c in s if not unicodedata.combining(c))
    return re.findall(r'[a-z0-9]+', s)
def key_words(name):
    return [w for w in words(name) if w not in STOP and (len(w) >= 3 or w.isdigit())]
def title_matches(name, title):
    """Le titre d'une photo de Commons cite-t-il le lieu ? Tous les mots marquants du nom, dont un d'au moins 5 lettres
    (ou au moins 2 mots marquants), doivent figurer dans le titre."""
    k = key_words(name)
    if not k or (len(k) < 2 and len(k[0]) < 5): return False
    t = set(words(re.sub(r'\.[a-z]+$', '', str(title), flags=re.I)))
    return all(w in t for w in k)

# ---- sources ----
def osm_tags(ids):
    """({id JamHit (n123/w45/r6) : étiquettes}, ids non lus) relues par Overpass (400 objets par requête).
    Lot en échec (serveurs saturés, réponse avec « remark » d'erreur) : ses lieux ne sont pas marqués comme cherchés."""
    out, failed = {}, set()
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]; q = '[out:json][timeout:120];('
        for t, typ in (('n', 'node'), ('w', 'way'), ('r', 'rel')):
            nums = [x[1:] for x in part if x[0] == t and x[1:].isdigit()]
            if nums: q += f'{typ}(id:{",".join(nums)});'
        q += ');out tags;'
        d = None
        for srv in OVERPASS:
            d = get_json(srv, data=urllib.parse.urlencode({'data': q}).encode(), tries=2)
            if d is not None and re.search(r'error|timed out|runtime', str(d.get('remark', '')), re.I):
                print(f'  {srv.split("/")[2]} : {d.get("remark")}', flush=True); d = None
            if d is not None: break
        if d is None: failed.update(part); continue
        for el in d.get('elements', []):
            out[{'node': 'n', 'way': 'w', 'relation': 'r'}.get(el.get('type'), '?') + str(el.get('id'))] = el.get('tags', {})
        time.sleep(2)
    return out, failed

def sparql_images(values, prop=None, logo=False, pr='P18'):
    """Image P18 : {clé : fichier} pour des éléments Wikidata (prop=None, valeurs « Q… ») ou une propriété (ex. P434 = MusicBrainz).
    logo=True (groupes) : sinon le logo P154 → {clé : (fichier, True)} pour les logos."""
    if logo:
        out = {}
        for k, f in sparql_images(values, prop).items(): out[k] = f
        rest = [v for v in values if v not in out]
        for k, f in (sparql_images(rest, prop, pr='P154') if rest else {}).items(): out[k] = (f, True)
        return out
    out = {}
    for i in range(0, len(values), 150):
        part = values[i:i + 150]
        if prop: q = 'SELECT ?k ?img WHERE { VALUES ?k { ' + ' '.join(json.dumps(v) for v in part) + ' } ?item wdt:' + prop + ' ?k ; wdt:' + pr + ' ?img . }'
        else: q = 'SELECT ?item ?img WHERE { VALUES ?item { ' + ' '.join('wd:' + v for v in part) + ' } ?item wdt:' + pr + ' ?img . }'
        d = get_json(WDQS, {'query': q, 'format': 'json'}, headers={'Accept': 'application/sparql-results+json'})
        for b in (d or {}).get('results', {}).get('bindings', []):
            k = b['k']['value'] if prop else b['item']['value'].rsplit('/', 1)[-1]
            f = file_from_url(b.get('img', {}).get('value', ''), svg=(pr == 'P154'))
            if f and k not in out: out[k] = f
        time.sleep(1)
    return out

def category_file(cat):
    d = get_json(COMMONS, {'action': 'query', 'format': 'json', 'list': 'categorymembers', 'cmtitle': 'Category:' + cat, 'cmtype': 'file', 'cmlimit': 10, 'maxlag': 5})
    for m in (d or {}).get('query', {}).get('categorymembers', []):
        f = clean_file(m.get('title', ''))
        if f: return f
    return ''

def geo_file(name, lat, lon):
    if not lat or not lon or not key_words(name): return ''
    d = get_json(COMMONS, {'action': 'query', 'format': 'json', 'list': 'geosearch', 'gscoord': f'{lat}|{lon}', 'gsradius': 200, 'gsnamespace': 6, 'gslimit': 50, 'maxlag': 5})
    for g in (d or {}).get('query', {}).get('geosearch', []):
        f = clean_file(g.get('title', ''))
        if f and title_matches(name, f): return f
    return ''

def strip_html(s):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', str(s or ''))).strip()

def image_infos(files):
    """{fichier : {thumb, author, license}} (50 fichiers par requête) ; fichiers introuvables ou non images écartés."""
    out = {}
    for i in range(0, len(files), 50):
        part = files[i:i + 50]
        d = get_json(COMMONS, {'action': 'query', 'format': 'json', 'prop': 'imageinfo', 'iiprop': 'url|mime|extmetadata', 'iiurlwidth': WIDTH,
                               'iiextmetadatafilter': 'Artist|LicenseShortName|Credit', 'titles': '|'.join('File:' + f for f in part), 'maxlag': 5})
        q = (d or {}).get('query', {})
        back = {n['to']: n['from'] for n in q.get('normalized', [])}
        for p in q.get('pages', {}).values():
            ii = (p.get('imageinfo') or [None])[0]
            if not ii or not str(ii.get('mime', '')).startswith('image/'): continue
            meta = ii.get('extmetadata', {})
            author = strip_html(meta.get('Artist', {}).get('value', '')) or strip_html(meta.get('Credit', {}).get('value', '')) or 'Wikimedia Commons'
            lic = strip_html(meta.get('LicenseShortName', {}).get('value', ''))
            thumb = ii.get('thumburl') or ii.get('url') or ''
            if not thumb.startswith('https://upload.wikimedia.org/'): continue
            f = clean_file(back.get(p.get('title', ''), p.get('title', '')), svg=True)
            if f: out[f] = {'thumb': thumb, 'author': author[:160], 'license': lic[:60]}
        time.sleep(1)
    return out

# ---- lieux de Wikidata situés au même endroit (photo P18) ----
# Classes Wikidata des lieux de musique (sous-classes directes comprises) : salle de spectacle, de concert, opéra, boîte de nuit,
# bar, centre culturel, lieu d'événements, studio d'enregistrement, aréna, théâtre, café-concert.
WD_CLASSES = ['Q24354', 'Q1060829', 'Q8719053', 'Q153562', 'Q622425', 'Q187456', 'Q1329623', 'Q18674739', 'Q746628', 'Q641226', 'Q24699794', 'Q57660343']
_WD_PLACES = None

def wd_places():
    """[(lat, lon, nom, fichier)] des lieux de musique français de Wikidata ayant une image (lu une fois par passage)."""
    global _WD_PLACES
    if _WD_PLACES is not None: return _WD_PLACES
    out = []
    for c in WD_CLASSES:
        q = ('SELECT ?item ?label ?coord ?img WHERE { ?item wdt:P31/wdt:P279? wd:' + c + ' ; wdt:P17 wd:Q142 ; wdt:P625 ?coord ; wdt:P18 ?img . '
             '?item rdfs:label ?label . FILTER(LANG(?label) = "fr") }')
        d = get_json(WDQS, {'query': q, 'format': 'json'}, headers={'Accept': 'application/sparql-results+json'})
        for b in (d or {}).get('results', {}).get('bindings', []):
            m = re.match(r'Point\(([-0-9.]+) ([-0-9.]+)\)', b.get('coord', {}).get('value', ''))
            f = file_from_url(b.get('img', {}).get('value', ''))
            if m and f: out.append((float(m.group(2)), float(m.group(1)), b.get('label', {}).get('value', ''), f))
        time.sleep(1)
    print(f'Wikidata : {len(out)} lieux avec image', flush=True)
    _WD_PLACES = out
    return out

def dist_m(a, b, c, d):
    import math
    x = math.radians(d - b) * math.cos(math.radians((a + c) / 2)); y = math.radians(c - a)
    return 6371000 * math.hypot(x, y)

def wd_near(venues, places):
    """{id : fichier} : lieu de Wikidata à moins de 200 m dont le nom correspond (tous les mots marquants, dans un sens ou l'autre),
    ou à moins de 80 m avec un mot marquant d'au moins 4 lettres en commun."""
    grid = {}
    for p in places: grid.setdefault((round(p[0] * 100), round(p[1] * 100)), []).append(p)
    out = {}
    for v in venues:
        lat, lon = v.get('lat') or 0, v.get('lon') or 0
        if not lat or not lon or not key_words(v['name']): continue
        gx, gy = round(lat * 100), round(lon * 100); best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for p in grid.get((gx + dx, gy + dy), []):
                    dd = dist_m(lat, lon, p[0], p[1])
                    if dd > 200: continue
                    ok = title_matches(v['name'], p[2]) or title_matches(p[2], v['name'])
                    if not ok and dd <= 80:
                        ok = any(len(w) >= 4 for w in set(key_words(v['name'])) & set(key_words(p[2])))
                    if ok and (best is None or dd < best[0]): best = (dd, p[3])
        if best: out[v['id']] = best[1]
    return out

# ---- un lot ----
def find(venues, artists, geo=True, deadline=None):
    """Fichier trouvé pour chaque fiche : {id : (fichier, méthode)} et les ids qui n'ont pas pu être cherchés (OpenStreetMap injoignable)."""
    found = {}
    osm_ids = [v['id'] for v in venues if re.match(r'^[nwr]\d+$', v['id'])]
    tags, failed = osm_tags(osm_ids) if osm_ids else ({}, set())
    wd_of = {}
    for vid, t in tags.items():
        f, cat, wd = file_from_tags(t)
        if not f and cat: f = category_file(cat)
        if f: found[vid] = (f, 'osm')
        elif wd: wd_of[vid] = wd
    imgs = sparql_images(sorted(set(wd_of.values()))) if wd_of else {}
    for k, q in wd_of.items():
        if q in imgs: found[k] = (imgs[q], 'wikidata')
    # lieux de Wikidata au même endroit
    rest = [v for v in venues if v['id'] not in found and v['id'] not in failed]
    if rest:
        for k, f in wd_near(rest, wd_places()).items(): found[k] = (f, 'wdpos')
    # groupes : photo P18, sinon logo P154
    def put(k, f, how):
        if isinstance(f, tuple): found[k] = (f[0], 'logo')
        else: found[k] = (f, how)
    wa = {a['id']: a['id'][3:] for a in artists if a['id'].startswith('wd:')}
    aimg = sparql_images(sorted(set(wa.values())), logo=True) if wa else {}
    for k, q in wa.items():
        if q in aimg: put(k, aimg[q], 'wikidata')
    mb = {a['mbid']: a['id'] for a in artists if a.get('mbid') and a['id'] not in found}
    for m, f in (sparql_images(sorted(mb), 'P434', logo=True) if mb else {}).items():
        put(mb[m], f, 'musicbrainz')
    if geo:
        for v in venues:
            if v['id'] in found or v['id'] in failed: continue
            if deadline and time.time() > deadline: break
            f = geo_file(v['name'], v.get('lat'), v.get('lon'))
            if f: found[v['id']] = (f, 'proximite')
            v['_geo'] = True
            time.sleep(0.3)
    return found, failed

def run(minutes=40, batch=400):
    end = time.time() + minutes * 60; total = 0; ok = 0
    while time.time() < end - 60:
        todo = api('todo', extra=f'&n={batch}')
        venues, artists = todo.get('venues', []), todo.get('artists', [])
        if not venues and not artists: print('Toutes les fiches ont été cherchées.'); break
        found, failed = find(venues, artists, deadline=end - 30)
        if failed: print(f'  OpenStreetMap injoignable pour {len(failed)} lieux : cherchés de nouveau au prochain passage', flush=True)
        infos = image_infos(sorted({f for f, _ in found.values()}))
        res = []
        for v in venues:
            if v['id'] not in found and (not v.get('_geo') or v['id'] in failed): continue   # pas encore cherché (temps écoulé, OSM injoignable)
            f, how = found.get(v['id'], ('', ''))
            i = infos.get(f)
            res.append({'id': v['id'], 'file': f if i else '', 'how': how, **(i or {})})
        for a in artists:
            f, how = found.get(a['id'], ('', ''))
            i = infos.get(f)
            res.append({'id': a['id'], 'file': f if i else '', 'how': how, **(i or {})})
        r = api('save', {'results': res})
        total += len(res); ok += r.get('found', 0)
        print(f'{len(res)} fiches traitées, {r.get("found", 0)} photos (total {ok} / {total})', flush=True)
        if len(res) == 0:
            if failed: time.sleep(60); continue   # serveurs OpenStreetMap saturés : on réessaie un peu plus tard
            break
    print('Bilan :', json.dumps(api('stats'), ensure_ascii=False))

if __name__ == '__main__':
    if not TOKEN: sys.exit('JAMHIT_TOKEN manquant')
    m = 40
    if '--minutes' in sys.argv: m = float(sys.argv[sys.argv.index('--minutes') + 1])
    if '--reset' in sys.argv: print('Remise à zéro des fiches sans photo :', json.dumps(api('reset-empty', {}), ensure_ascii=False), flush=True)
    run(m)
