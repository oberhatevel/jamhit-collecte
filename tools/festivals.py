#!/usr/bin/env python3
"""Festivals de musique de l'annuaire JamHit : « Panorama des festivals » du ministère de la Culture (Licence Ouverte /
Etalab 2.0, data.culture.gouv.fr), filtré sur la musique. Champs lus de façon tolérante (noms de colonnes cherchés par
mots), une fiche par festival :
  id « e<crc32> », type festival, nom, adresse, code postal, commune, position, site, adresse e-mail publiée dans le jeu
  de données (jamais affichée : prospection et relais des messages seulement), info = période · musiques · création.
Usage :
    python3 tools/festivals.py            # téléchargement, filtre, import (par lots de 500)
    python3 tools/festivals.py sonde      # affiche les champs d'un enregistrement (vérifier le format)
    python3 tools/festivals.py fichier.json  # lit un export déjà téléchargé (tests)
"""
import csv, io, json, os, re, sys, unicodedata, urllib.error, urllib.parse, urllib.request, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lieux as L

BASE = 'https://data.culture.gouv.fr/api/explore/v2.1/catalog/datasets'
IDS = ['festivals-global-festivals-_-pl', 'panorama-des-festivals']   # identifiants connus du jeu de données (le premier qui répond)

def norm(s):
    s = unicodedata.normalize('NFD', str(s or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '_', s).strip('_')

def get(url, timeout=300):
    """Corps de la réponse ; un navigateur ordinaire est annoncé (certains portails refusent les robots inconnus)."""
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; JamHitBot/1.0; +https://jamhit.fr/annuaire/)', 'Accept': 'application/json, text/csv, */*'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def as_rows(body):
    """JSON (liste) ou CSV (séparateur deviné) → liste de dictionnaires ; sinon erreur avec le début de la réponse."""
    txt = body.decode('utf-8-sig', 'replace')
    t = txt.lstrip()
    if t.startswith('['): return json.loads(t)
    if t.startswith('{'):
        j = json.loads(t); return j.get('results') or j.get('records') or []
    head = t.split('\n', 1)[0]
    if head.count(';') + head.count(',') >= 5:
        sep = ';' if head.count(';') >= head.count(',') else ','
        return list(csv.DictReader(io.StringIO(t), delimiter=sep))
    raise ValueError('réponse inattendue : ' + re.sub(r'\s+', ' ', t[:160]))

def download():
    """Export complet du ministère (data.culture.gouv.fr) ; sinon fichier CSV publié sur data.gouv.fr."""
    urls = [f'{BASE}/{i}/exports/{f}' for i in IDS for f in ('json', 'csv')] + [f'https://data.culture.gouv.fr/api/records/1.0/download/?dataset={i}&format=json' for i in IDS]
    try:
        q = urllib.parse.quote('search("festivals")')
        cat = json.loads(get(f'{BASE}?where={q}&limit=50', 60))
        urls += [f'{BASE}/{d["dataset_id"]}/exports/json' for d in cat.get('results', []) if 'festival' in d.get('dataset_id', '')]
    except Exception as e:
        print(f'catalogue de data.culture.gouv.fr indisponible : {e}', flush=True)
    try:   # même jeu de données référencé sur data.gouv.fr : ressources CSV / JSON
        cat = json.loads(get('https://www.data.gouv.fr/api/1/datasets/?q=panorama+des+festivals&page_size=10', 60))
        for d in cat.get('data', []):
            if 'festival' not in (d.get('title', '') + d.get('slug', '')).lower(): continue
            urls += [r['url'] for r in d.get('resources', []) if r.get('url') and (r.get('format') or '').lower() in ('csv', 'json')]
    except Exception as e:
        print(f'catalogue de data.gouv.fr indisponible : {e}', flush=True)
    for u in dict.fromkeys(urls):
        try:
            rows = as_rows(get(u))
            if isinstance(rows, list) and len(rows) > 100:
                print(f'source : {u} ({len(rows)} festivals)', flush=True)
                return rows
            print(f'{u} : {len(rows)} lignes seulement', flush=True)
        except urllib.error.HTTPError as e:
            print(f'{u} : HTTP {e.code}', flush=True)
        except Exception as e:
            print(f'{u} : {e}', flush=True)
    raise SystemExit('Panorama des festivals introuvable (aucune source ne répond).')

def pick(row, *words, avoid=()):
    """Première valeur non vide dont le nom de colonne contient tous les mots (et aucun mot à éviter)."""
    for k, v in row.items():
        nk = norm(k)
        if all(w in nk for w in words) and not any(a in nk for a in avoid) and v not in (None, '', [], {}):
            return v
    return ''

def text(v):
    if isinstance(v, list): v = ', '.join(str(x) for x in v if x)
    return re.sub(r'\s+', ' ', str(v or '')).strip()

SMALL = {'de', 'du', 'des', 'la', 'le', 'les', 'et', 'à', 'a', 'en', 'aux', 'au', 'sur', 'sous', 'pour', 'par', 'dans', 'un', 'une', 'd', 'l'}
def nice(s):
    """Texte tout en majuscules (ancien format) → casse habituelle : « JAZZ À VIENNE » → « Jazz à Vienne »."""
    if not s or not s.isupper(): return s
    out = []
    for i, w in enumerate(re.split(r"([\s'’-]+)", s.lower())):
        out.append(w if (i and w in SMALL) or not w[:1].isalpha() else w[:1].upper() + w[1:])
    return ''.join(out)

def position(row):
    """Position du festival ; jamais le centre de la commune (coordonnees_insee) : le serveur le calcule d'après le code
    postal et le signale comme approximatif."""
    g = pick(row, 'geo', avoid=('insee',)) or pick(row, 'xy')
    try:
        if isinstance(g, dict): return float(g.get('lat')), float(g.get('lon'))
        if isinstance(g, str) and ',' in g:
            a, b = (float(x) for x in g.split(',')[:2]); return a, b
    except (TypeError, ValueError):
        pass
    return 0.0, 0.0

MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre']
def period(p, month=''):
    """Période principale du jeu de données (ou mois habituel de début, ancien format) → libellé court (filtres de la page :
    été, printemps, automne)."""
    m = re.match(r'\s*(\d{1,2})', str(month or ''))
    if m and 1 <= int(m.group(1)) <= 12:
        k = int(m.group(1)); name = MOIS[k - 1]
        return ('été' if 6 <= k <= 9 else 'printemps' if k <= 5 else 'automne') + f' (en {name})'
    n = norm(p)
    if not n: return ''
    if 'avant' in n: return 'printemps (janvier à juin)'
    if 'apres' in n: return 'automne (septembre à décembre)'
    if 'saison' in n or 'juin' in n or 'juillet' in n or 'aout' in n: return 'été (juin à septembre)'
    return text(p)[:60]

def is_music(row):
    d = norm(pick(row, 'discipline', 'dominante') or pick(row, 'domaine', avoid=('complement',)))
    return 'musique' in d or bool(text(pick(row, 'sous_categorie', 'musique')))

def festival_of(row):
    name = text(pick(row, 'nom', 'festival') or pick(row, 'nom'))
    if not name or not is_music(row): return None
    zip_ = re.sub(r'\D', '', text(pick(row, 'code_postal')))[:5]
    city = text(pick(row, 'commune', 'principale') or pick(row, 'commune'))
    city = nice(city); name = nice(name)
    if len(zip_) != 5 and not city: return None
    street = text(pick(row, 'adresse_postale'))
    if not street:
        street = ' '.join(x for x in (text(pick(row, 'numero', 'voie')), text(pick(row, 'type', 'voie')), text(pick(row, 'nom', 'voie'))) if x)
    site = text(pick(row, 'site_internet') or pick(row, 'site', 'web'))
    if site and not re.match(r'https?://', site, re.I): site = 'https://' + site.lstrip('/')
    mail = text(pick(row, 'mail')).lower()
    if not L.EMAIL_RE.fullmatch(mail or '-'): mail = ''
    lat, lon = position(row)
    genre = text(pick(row, 'sous_categorie', 'musique', avoid=('cnm',)) or pick(row, 'sous_categorie', 'musique') or pick(row, 'complement', 'domaine'))
    dom = text(pick(row, 'domaine', avoid=('complement',)))
    if dom and norm(dom) not in norm(genre): genre = ', '.join(x for x in (dom, genre) if x)
    year = re.sub(r'\D', '', text(pick(row, 'annee', 'creation') or pick(row, 'date', 'creation')))[:4]
    per = period(pick(row, 'periode', 'principale') or pick(row, 'periode'), pick(row, 'mois', 'debut'))
    scope = text(pick(row, 'envergure'))
    info = ' · '.join(x for x in (per and 'Période : ' + per, genre and 'Musiques : ' + genre, year and 'Créé en ' + year, scope and 'Envergure : ' + scope.lower()) if x)
    key = text(pick(row, 'identifiant', avoid=('epci', 'insee')) or pick(row, 'identification')) or f'{name}|{zip_}'
    v = {'id': 'e' + str(zlib.crc32(key.encode('utf-8'))), 'kind': 'festival', 'name': name[:160], 'street': street[:160], 'zip': zip_ if len(zip_) == 5 else '',
         'city': city[:80], 'lat': lat, 'lon': lon, 'website': site[:300], 'phone': '', 'src': 'festivals', 'info': info[:400]}
    if mail and L.email_type(mail) == 'generique':   # adresse générique seulement (jamais une adresse nominative)
        v['email'] = mail; v['emailPage'] = 'Panorama des festivals (ministère de la Culture)'
    return v

def run(rows):
    vs, seen = [], set()
    for r in rows:
        v = festival_of(r)
        if v and v['id'] not in seen: seen.add(v['id']); vs.append(v)
    print(f'{len(vs)} festivals de musique sur {len(rows)} (avec site : {sum(1 for v in vs if v["website"])}, adresse générique : {sum(1 for v in vs if v.get("email"))})', flush=True)
    saved = 0
    for i in range(0, len(vs), 500): saved += L.api('import', {'venues': vs[i:i + 500]}).get('saved', 0)
    print(f'{saved} fiches enregistrées', flush=True)
    return vs

if __name__ == '__main__':
    arg = sys.argv[1] if len(sys.argv) > 1 else ''
    if arg == 'sonde':
        rows = download(); print(json.dumps(rows[0], ensure_ascii=False, indent=1)[:4000])
        print('musique :', sum(1 for r in rows if is_music(r)), 'sur', len(rows))
    elif arg.endswith('.json'):
        run(json.load(open(arg, encoding='utf-8')))
    else:
        run(download())
