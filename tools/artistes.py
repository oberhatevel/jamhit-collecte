#!/usr/bin/env python3
"""Collecte des groupes et musiciens pour l'annuaire JamHit (lancé par .github/workflows/lieux.yml ; non mis en ligne).

    python3 tools/artistes.py wikidata                  # groupes (lieu de formation en France) et musiciens (résidence en France)
    python3 tools/artistes.py musicbrainz [--minutes 30] # groupes et musiciens de MusicBrainz basés dans une commune française
    python3 tools/artistes.py liens [--minutes 30]       # liens officiels (site, Bandcamp, réseaux) des fiches MusicBrainz
    python3 tools/artistes.py emails [--minutes 30]      # adresse de contact / booking publiée sur le site officiel des GROUPES

Sources ouvertes : Wikidata (CC0) et MusicBrainz (données principales CC0), interrogées avec retenue (MusicBrainz : une
requête par seconde au plus, comme le demandent ses règles ; Wikidata : 2 requêtes). Seules des informations publiques
d'artiste sont gardées : nom, commune, styles, instruments, liens officiels ; pour les groupes seulement, l'adresse de contact
publiée sur leur propre site (visite polie, robots.txt respecté, comme pour les lieux : tools/lieux.py check_site), jamais
affichée. Ni e-mail des musiciens, ni téléphone, ni date de naissance.
Seuls les artistes en activité (groupe non dissous, musicien vivant) et rattachés à une commune française sans homonyme.
Les résultats sont envoyés au serveur (api/artists.php, jeton JAMHIT_TOKEN = cron_token) ; rien n'est écrit dans le dépôt."""
import json, os, re, sys, time, unicodedata, urllib.parse, urllib.request

API = os.environ.get('JAMHIT_API', 'https://jamhit.fr/api/artists.php')
TOKEN = os.environ.get('JAMHIT_TOKEN', '')
UA = 'JamHitAnnuaire/1.0 (annuaire des groupes de musique ; +https://jamhit.fr/annuaire/)'
WDQS = 'https://query.wikidata.org/sparql'
MB = 'https://musicbrainz.org/ws/2/'
HERE = os.path.dirname(os.path.abspath(__file__))
# Musiciens professionnels publics (09/12/2026) : affichés dans l'annuaire /musiciens-et-chanteurs/ (sans aucun moyen de
# contact) ; collecte reprise (JAMHIT_MUSICIENS=0 pour la suspendre).
COLLECT_MUSICIANS = os.environ.get('JAMHIT_MUSICIENS', '1') != '0'

def http(url, data=None, timeout=90, headers=None):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': UA, 'Accept': 'application/json', **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def api(action, payload=None, extra='', tries=4):
    data = json.dumps(payload).encode() if payload is not None else None
    for t in range(tries):
        try:
            return json.loads(http(f'{API}?a={action}&k={urllib.parse.quote(TOKEN)}{extra}', data, 120, {'Content-Type': 'application/json'} if data else None))
        except Exception as e:
            if t == tries - 1: raise
            print(f'  serveur JamHit ({action}) : {e}, nouvel essai', flush=True); time.sleep(15 * (t + 1))

def send(artists):
    for i in range(0, len(artists), 1000):
        r = api('import', {'artists': artists[i:i + 1000]})
        print(f'  envoyé {len(artists[i:i + 1000])} fiche(s) : {r}', flush=True)

# ---------------------------------------------------------------- communes (index des noms sans homonyme, GeoNames)
def norm(s):
    s = unicodedata.normalize('NFD', (s or '').lower())
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    s = re.sub(r'\b(saint)\b', 'st', s); s = re.sub(r'\b(sainte)\b', 'ste', s)
    return re.sub(r'[^a-z0-9]+', '', s)
_COMMUNES = None
def commune(name):
    """Nom de commune → (code postal, lat, lon), ou None si inconnue ou portée par plusieurs communes de départements différents."""
    global _COMMUNES
    if _COMMUNES is None: _COMMUNES = json.load(open(os.path.join(HERE, 'data', 'communes.json'), encoding='utf-8'))
    n = norm(re.sub(r'\s*\(.*\)$', '', name or ''))
    return _COMMUNES.get(n)

# ---------------------------------------------------------------- Wikidata
BAND_TYPES = 'wd:Q215380 wd:Q5741069 wd:Q2088357 wd:Q9212979 wd:Q56816954 wd:Q105543609 wd:Q1344396'   # groupe, groupe de rock, ensemble, duo, groupe de hip-hop…
OCCUPATIONS = 'wd:Q639669 wd:Q177220 wd:Q855091 wd:Q386854 wd:Q584301 wd:Q486748 wd:Q1075651 wd:Q488205 wd:Q2252262 wd:Q130857 wd:Q12800682 wd:Q1259917 wd:Q12377274 wd:Q753110'
def q_bands():
    return f'''SELECT ?a ?aLabel ?locLabel ?insee ?coord ?site ?mbid (GROUP_CONCAT(DISTINCT ?genreLabel; separator="|") AS ?genres) WHERE {{
  VALUES ?t {{ {BAND_TYPES} }}
  ?a wdt:P31 ?t ; wdt:P740 ?loc .
  ?loc wdt:P17 wd:Q142 ; wdt:P625 ?coord .
  OPTIONAL {{ ?loc wdt:P374 ?insee }}
  FILTER NOT EXISTS {{ ?a wdt:P576 ?fin }}
  OPTIONAL {{ ?a wdt:P856 ?site }}
  OPTIONAL {{ ?a wdt:P434 ?mbid }}
  OPTIONAL {{ ?a wdt:P136 ?genre . ?genre rdfs:label ?genreLabel . FILTER(LANG(?genreLabel) = "fr") }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "fr,en". ?a rdfs:label ?aLabel . ?loc rdfs:label ?locLabel . }}
}} GROUP BY ?a ?aLabel ?locLabel ?insee ?coord ?site ?mbid'''
def q_musicians(occ=None):
    occs = occ or OCCUPATIONS
    return f'''SELECT ?a ?aLabel ?locLabel ?insee ?coord ?site ?mbid (GROUP_CONCAT(DISTINCT ?instLabel; separator="|") AS ?instruments) (GROUP_CONCAT(DISTINCT ?genreLabel; separator="|") AS ?genres) WHERE {{
  VALUES ?o {{ {occs} }}
  ?a wdt:P31 wd:Q5 ; wdt:P106 ?o .
  {{ ?a wdt:P551 ?loc }} UNION {{ ?a wdt:P937 ?loc }}   # résidence, ou lieu de travail (jamais le lieu de naissance)
  ?loc wdt:P17 wd:Q142 ; wdt:P625 ?coord .
  OPTIONAL {{ ?loc wdt:P374 ?insee }}
  FILTER NOT EXISTS {{ ?a wdt:P570 ?deces }}
  OPTIONAL {{ ?a wdt:P856 ?site }}
  OPTIONAL {{ ?a wdt:P434 ?mbid }}
  OPTIONAL {{ ?a wdt:P1303 ?inst . ?inst rdfs:label ?instLabel . FILTER(LANG(?instLabel) = "fr") }}
  OPTIONAL {{ ?a wdt:P136 ?genre . ?genre rdfs:label ?genreLabel . FILTER(LANG(?genreLabel) = "fr") }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "fr,en". ?a rdfs:label ?aLabel . ?loc rdfs:label ?locLabel . }}
}} GROUP BY ?a ?aLabel ?locLabel ?insee ?coord ?site ?mbid'''

def wd_rows(data, kind):
    """Réponse SPARQL (JSON) → fiches ; une fiche par artiste (premières valeurs gardées)."""
    out = {}
    for b in data.get('results', {}).get('bindings', []):
        v = lambda k: (b.get(k) or {}).get('value', '')
        qid = v('a').rsplit('/', 1)[-1]
        name = v('aLabel')
        if not re.fullmatch(r'Q\d+', qid) or not name or name == qid: continue
        m = re.match(r'Point\(([-\d.]+) ([-\d.]+)\)', v('coord'))
        if not m or qid in out: continue
        lon, lat = float(m.group(1)), float(m.group(2))
        if not (-63 <= lon <= 56 and -22 <= lat <= 52): continue   # France métropolitaine et outre-mer
        c = commune(v('locLabel'))
        site = v('site')
        out[qid] = {'id': 'wd:' + qid, 'kind': kind, 'name': name, 'city': v('locLabel'), 'zip': c[0] if c else '', 'insee': v('insee'),
                    'lat': lat, 'lon': lon, 'genres': [g for g in v('genres').split('|') if g][:5], 'instruments': [g for g in v('instruments').split('|') if g][:5],
                    'links': [site] if site.startswith('http') else [], 'mbid': v('mbid'), 'src': 'wikidata'}
    return list(out.values())

# Métier Wikidata → instrument affiché quand la fiche n'en indique aucun
OCC_INST = {'Q177220': 'Chant', 'Q2252262': 'Chant', 'Q855091': 'Guitare', 'Q386854': 'Batterie', 'Q584301': 'Basse', 'Q486748': 'Piano',
            'Q1075651': 'Claviers', 'Q12800682': 'Saxophone', 'Q1259917': 'Trompette', 'Q12377274': 'Violon'}

def run_wikidata():
    total = 0
    queries = [('band', q_bands(), '')]
    if COLLECT_MUSICIANS: queries += [('musician', q_musicians('wd:' + o), o) for o in OCCUPATIONS.replace('wd:', '').split()]   # un métier par requête
    seen = set()
    for kind, q, occ in queries:
        try:
            data = json.loads(http(WDQS + '?' + urllib.parse.urlencode({'query': q, 'format': 'json'}), timeout=120, headers={'Accept': 'application/sparql-results+json'}))
        except Exception as e:
            print(f'Wikidata ({kind} {occ}) : {e}', flush=True); continue
        rows = [r for r in wd_rows(data, kind) if r['id'] not in seen]
        for r in rows:
            seen.add(r['id'])
            if kind == 'musician' and not r['instruments'] and occ in OCC_INST: r['instruments'] = [OCC_INST[occ]]
        total += len(rows)
        print(f'Wikidata : {len(rows)} {"groupes" if kind == "band" else "musiciens (" + occ + ")"}', flush=True)
        for i in range(0, len(rows), 500): send(rows[i:i + 500])
        time.sleep(2)
    return total

# ---------------------------------------------------------------- MusicBrainz
def mb_get(path, params):
    """Une requête toutes les 1,5 s ; « 503 » = débit limité par MusicBrainz (adresses des serveurs GitHub partagées) :
    attente croissante (20 s, 40 s… jusqu'à 2 min) avant de réessayer, 6 essais au plus."""
    time.sleep(1.5)
    for t in range(6):
        try:
            return json.loads(http(MB + path + '?' + urllib.parse.urlencode({**params, 'fmt': 'json'}), timeout=60))
        except Exception as e:
            if t == 5: raise
            print(f'  MusicBrainz : {e}, nouvel essai', flush=True); time.sleep(min(120, 20 * (t + 1)))

CITY_TYPES = ('City', 'Municipality', 'District')
def mb_artist(a, kind):
    """Artiste MusicBrainz → fiche, ou None : en activité, rattaché à une commune française connue
    (groupe : commune du groupe, sinon commune de formation ; musicien : commune où il est basé, jamais son lieu de naissance)."""
    if (a.get('life-span') or {}).get('ended'): return None
    place = None
    area = a.get('area') or {}
    if area.get('type') in CITY_TYPES: place = area.get('name')
    elif kind == 'band' and (a.get('begin-area') or {}).get('type') in CITY_TYPES: place = a['begin-area'].get('name')
    c = commune(place) if place else None
    if not c: return None
    tags = sorted(a.get('tags') or [], key=lambda t: -t.get('count', 0))
    return {'id': 'mb:' + a['id'], 'kind': kind, 'name': a.get('name', ''), 'city': place, 'zip': c[0], 'lat': c[1], 'lon': c[2],
            'genres': [t['name'] for t in tags if t.get('count', 0) >= 0][:5], 'mbid': a['id'], 'src': 'musicbrainz'}

# La recherche de MusicBrainz refuse de lire au-delà du 500e résultat (« 400 Bad Request » à partir de offset=500) :
# la liste est découpée par début du nom de tri (une lettre ou un chiffre, puis deux lettres si une tranche dépasse 500).
MB_MAX = 500
MB_SLICES = list('abcdefghijklmnopqrstuvwxyz0123456789')

def run_musicbrainz(minutes=30):
    """Recherche « pays : France » tranche par tranche (début du nom), page par page (100 artistes), reprise là où la
    collecte précédente s'est arrêtée (état gardé sur le serveur : tranches restantes et position dans la tranche)."""
    end = time.time() + minutes * 60
    state = api('state').get('state') or {}
    month = time.strftime('%Y-%m')
    if state.get('month') != month or 'mb_band_todo' not in state:   # un passage complet par mois
        state = {'month': month, 'mb_band_todo': list(MB_SLICES), 'mb_band_off': 0, 'mb_musician_todo': list(MB_SLICES), 'mb_musician_off': 0}
    total = 0
    if not COLLECT_MUSICIANS: state['mb_musician_todo'] = []   # musiciens : collecte suspendue
    save = lambda: api('state-set', {'state': state})
    for kind, typ in (('band', 'group'), ('musician', 'person')):
        todo, okey = 'mb_' + kind + '_todo', 'mb_' + kind + '_off'
        while state[todo] and time.time() < end:
            pre, off = state[todo][0], int(state.get(okey, 0))
            try:
                r = mb_get('artist/', {'query': f'country:FR AND type:{typ} AND ended:false AND sortname:{pre}*', 'limit': 100, 'offset': off})
            except Exception as e:   # MusicBrainz indisponible : on garde la position, suite au prochain passage
                print(f'MusicBrainz {kind} « {pre}… » : arrêt à {off} ({e}), reprise au prochain passage', flush=True)
                save(); return total
            count = int(r.get('count', 0))
            if count > MB_MAX and off == 0 and len(pre) == 1:   # tranche trop grande : découpée en deux lettres
                state[todo] = [pre + c for c in MB_SLICES] + state[todo][1:]; save(); continue
            arts = r.get('artists') or []
            rows = [x for x in (mb_artist(a, kind) for a in arts) if x]
            if rows: send(rows); total += len(rows)
            off += len(arts)
            print(f'MusicBrainz {kind} « {pre}… » : {min(off, count)} / {count} lus, {len(rows)} gardés', flush=True)
            if not arts or off >= min(count, MB_MAX): state[todo] = state[todo][1:]; off = 0   # tranche suivante
            state[okey] = off; save()
    # les deux passages du mois terminés : fiches disparues des sources (plus vues depuis 60 jours) retirées, une fois
    if not state['mb_band_todo'] and not state['mb_musician_todo'] and not state.get('cleaned'):
        print('Ménage :', api('cleanup'), flush=True)
        state['cleaned'] = True; save()
    return total

LINK_HOSTS = re.compile(r'(^|\.)(bandcamp\.com|soundcloud\.com|youtube\.com|youtu\.be|facebook\.com|instagram\.com|tiktok\.com|spotify\.com|deezer\.com|music\.apple\.com)$')
def mb_links(data):
    """Relations d'URL d'un artiste MusicBrainz → liens officiels utiles (site d'abord), styles."""
    site, other = [], []
    for rel in data.get('relations') or []:
        u = ((rel.get('url') or {}).get('resource') or '').strip()
        if not u.startswith('http') or rel.get('ended'): continue
        host = urllib.parse.urlparse(u).hostname or ''
        if rel.get('type') == 'official homepage': site.append(u)
        elif LINK_HOSTS.search(host): other.append(u)
    genres = [g['name'] for g in sorted(data.get('genres') or [], key=lambda g: -g.get('count', 0))][:5]
    return list(dict.fromkeys(site + other))[:8], genres

def run_links(minutes=30):
    end = time.time() + minutes * 60; n = 0; batch = []
    todo = api('todo', extra='&n=2000').get('artists') or []
    for a in todo:
        if time.time() > end: break
        try:
            links, genres = mb_links(mb_get('artist/' + a['mbid'], {'inc': 'url-rels+genres'}))
        except Exception as e:
            print(f'  {a["id"]} : {e}', flush=True); links, genres = [], []
        batch.append({'id': a['id'], 'links': links, 'genres': genres}); n += 1
        if len(batch) >= 100: api('links', {'results': batch}); batch = []
    if batch: api('links', {'results': batch})
    print(f'{n} fiches relues pour leurs liens', flush=True)
    return n

def run_emails(minutes=30, batch=200):
    """Sites officiels des groupes : page d'accueil + pages contact / booking / mentions du même site (tools/lieux.py)."""
    import lieux
    from concurrent.futures import ThreadPoolExecutor
    end = time.time() + minutes * 60; done = found = 0
    while time.time() < end:
        sites = api('mailtodo', extra=f'&n={batch}').get('sites', [])
        if not sites: break
        results = []
        with ThreadPoolExecutor(max_workers=8) as ex:
            for r in ex.map(lieux.check_site, sites):
                results.append(r); done += 1; found += bool(r['emails'])
                if time.time() > end: break
        for i in range(0, len(results), 100): api('emails', {'results': results[i:i + 100]})
        print(f'{done} sites de groupes visités, {found} avec une adresse', flush=True)
    return done

YT_KEY = os.environ.get('YOUTUBE_API_KEY', '')
def yt_match(title, name):
    """Chaîne retenue seulement si son nom est celui de l'artiste (« officiel », « official », « - Topic » tolérés)."""
    t = re.sub(r'\b(officiel(le)?|official|music|musique|band|groupe)\b|-\s*topic$', ' ', (title or '').lower())
    return norm(t) == norm(name) and len(norm(name)) >= 3

def run_youtube(per_run=90):
    """Chaîne YouTube officielle des artistes publics sans lien YouTube : API YouTube Data v3 (clé YOUTUBE_API_KEY,
    10 000 unités par jour ; une recherche = 100 unités → 90 artistes par passage). Seul un nom de chaîne identique est
    retenu (jamais une chaîne approchante) ; un artiste sans résultat n'est recherché de nouveau qu'au bout de 90 jours."""
    if not YT_KEY: print('YOUTUBE_API_KEY absente : recherche YouTube ignorée', flush=True); return 0
    todo = api('yttodo', extra=f'&n={per_run}').get('artists', [])
    out, found = [], 0
    for a in todo:
        q = urllib.parse.urlencode({'part': 'snippet', 'type': 'channel', 'maxResults': 5, 'regionCode': 'FR', 'relevanceLanguage': 'fr',
                                    'q': a['name'] + (' groupe' if a['kind'] == 'band' else ' musique'), 'key': YT_KEY})
        try:
            with urllib.request.urlopen(urllib.request.Request('https://www.googleapis.com/youtube/v3/search?' + q, headers={'User-Agent': UA}), timeout=30) as r:
                items = json.loads(r.read()).get('items') or []
        except Exception as e:
            code = getattr(e, 'code', 0)
            print(f'  YouTube : {e}', flush=True)
            if code in (403, 429): break   # quota du jour atteint ou clé refusée : la suite au prochain passage
            continue
        url = ''
        for it in items:
            cid = (it.get('id') or {}).get('channelId') or (it.get('snippet') or {}).get('channelId') or ''
            if re.match(r'^UC[\w-]{22}$', cid) and yt_match((it.get('snippet') or {}).get('title') or (it.get('snippet') or {}).get('channelTitle'), a['name']):
                url = 'https://www.youtube.com/channel/' + cid; break
        found += bool(url); out.append({'id': a['id'], 'url': url})
        time.sleep(0.3)
    if out: api('ytadd', {'results': out})
    print(f'YouTube : {len(out)} artistes cherchés, {found} chaîne(s) officielle(s) ajoutée(s)', flush=True)
    return found

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    args = dict(zip(sys.argv[2::2], sys.argv[3::2]))
    if not TOKEN: sys.exit('JAMHIT_TOKEN manquant')
    if mode == 'wikidata': run_wikidata()
    elif mode == 'musicbrainz': run_musicbrainz(float(args.get('--minutes', 30)))
    elif mode == 'liens': run_links(float(args.get('--minutes', 30)))
    elif mode == 'emails': run_emails(float(args.get('--minutes', 30)))
    elif mode == 'youtube': run_youtube(int(args.get('--n', 90)))
    else: sys.exit(__doc__)
    print('Base :', json.dumps(api('stats'), ensure_ascii=False), flush=True)
