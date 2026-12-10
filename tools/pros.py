#!/usr/bin/env python3
"""Professionnels de la musique de l'annuaire JamHit (/professionnels-de-la-musique/) : magasins, luthiers et réparateurs,
location de matériel, son et lumière, studios d'enregistrement, production / labels / édition, tourneurs et management,
écoles de musique.

Sources ouvertes :
  - Sirene (INSEE, Licence Ouverte) par le service public « recherche-entreprises.api.gouv.fr » (sans clé) : établissements
    actifs par département et code d'activité (NAF) ; codes larges (commerce, location, spectacle, enseignement) filtrés
    sur des mots de la musique dans le nom ou l'enseigne. Fiche « p<siret> », source « sirene ». Entrepreneur individuel
    sans enseigne = « person » : son nom est publié (données publiques, retrait sur demande) mais jamais d'adresse e-mail
    gardée ni de prospection. Établissement dont la diffusion est restreinte (« [ND] », statut P) : ignoré.
  - OpenStreetMap (ODbL) : magasins d'instruments, disquaires, luthiers et accordeurs, écoles de musique.

Usage :
    python3 tools/pros.py               # Sirene puis OpenStreetMap (durée --minutes, 40 par défaut ; reprise au passage suivant)
    python3 tools/pros.py sirene|osm    # une seule source
    python3 tools/pros.py sonde         # affiche une réponse brute de chaque source (vérifier le format)
"""
import json, os, re, sys, time, unicodedata, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lieux as L

SIRENE = 'https://recherche-entreprises.api.gouv.fr/search'
REFRESH_DAYS = 30

def ascii_low(s):
    return unicodedata.normalize('NFD', str(s or '')).encode('ascii', 'ignore').decode().lower()

R = lambda p: re.compile(p)
MUSIC = R(r'musi|instrument|guitar|piano|batter|drum|violon|accordeon|saxo|cuivre|orgue|luth|sono\b|sonorisation|synth|ampli\b|amplis|percuss|harpe|ukul|partition|\bdj\b|vinyl|disqu|records?\b|rock|jazz|blues|metal\b')
INSTR = R(r'luth|guitar|piano|violon|instrument|orgue|accord|saxo|cuivre|batter|ampli|musi|archet|harpe|vent\b|bois et cuivres')
DISQ = R(r'disqu|vinyl|records?\b|musi|sillon|galette')
TECH = R(r'\bson\b|\bsons\b|sono|sound|audio|lumi|light|eclair|backline|regie|scene|stage|techni|event|spectacle|concert|musi|\bdj\b|\bled\b|video')
TECH_STRICT = R(r'\bson\b|\bsons\b|sono|sound|audio|lumi|light|eclair|backline|regie|\bdj\b')
DIFF = R(r'booking|tourneur|\btour\b|tournees?|management|\bmanag')
PROD = R(r'records?\b|label|music|musique|edition[s]? musical|phonograph|disques?')
DIFF_SOFT = R(r'diffusion|production|\bprod\b|prods\b|agence|artist')
SCHOOL = R(r'musi|conservatoire|piano|guitar|batter|chant|violon|rock|jazz|instrument|orchestre|harmonie|fanfare|chorale|solfege|accordeon|saxo|vocal|\bdrum')
STUDIO = R(r'studio|records?\b|recording|enregistr|\bmix|master')

def classify(code, text):
    """Métier JamHit d'un établissement d'après son code d'activité et son nom / enseigne ; '' = hors musique."""
    t = ascii_low(text)
    if code == '32.20Z': return 'luthier'
    if code == '59.20Z': return 'studio' if STUDIO.search(t) else 'production'
    if code in ('33.19Z', '95.29Z'): return 'luthier' if INSTR.search(t) and MUSIC.search(t) else ''
    if code in ('47.59B', '47.78C'): return 'magasin' if MUSIC.search(t) else ''
    if code == '47.63Z': return 'magasin' if DISQ.search(t) else ''
    if code in ('77.29Z', '77.39Z'): return 'location' if TECH_STRICT.search(t) or (TECH.search(t) and MUSIC.search(t)) else ''
    if code == '90.02Z':
        if TECH_STRICT.search(t): return 'technique'
        if DIFF.search(t) or (DIFF_SOFT.search(t) and MUSIC.search(t)): return 'diffusion'
        return ''
    if code == '90.01Z':
        if DIFF.search(t) or (DIFF_SOFT.search(t) and MUSIC.search(t)): return 'diffusion'
        if re.search(r'records?\b|label', t): return 'production'
        return ''
    if code == '74.90B': return 'diffusion' if DIFF.search(t) or (re.search(r'agen|artist', t) and MUSIC.search(t)) else ''
    if code == '85.52Z': return 'ecole' if SCHOOL.search(t) else ''
    return ''

CODES = ['32.20Z', '59.20Z', '47.59B', '47.78C', '47.63Z', '33.19Z', '95.29Z', '77.29Z', '77.39Z', '90.02Z', '90.01Z', '74.90B', '85.52Z']
LIB = {'32.20Z': "Fabrication d'instruments de musique", '59.20Z': 'Enregistrement sonore et édition musicale', '47.59B': 'Commerce de détail',
       '47.78C': 'Commerce de détail spécialisé', '47.63Z': 'Disquaire', '33.19Z': 'Réparation', '95.29Z': 'Réparation',
       '77.29Z': 'Location de matériel', '77.39Z': 'Location de matériel', '90.02Z': 'Soutien au spectacle vivant',
       '90.01Z': 'Arts du spectacle vivant', '74.90B': 'Agent artistique', '85.52Z': 'Enseignement culturel'}

SMALL = {'de', 'du', 'des', 'la', 'le', 'les', 'et', 'a', 'à', 'en', 'aux', 'au', 'sur', 'pour', 'par', 'd', 'l'}
def nice(s):
    s = re.sub(r'\s+', ' ', str(s or '')).strip()
    if not s or s != s.upper(): return s
    out = []
    for i, w in enumerate(s.lower().split(' ')):
        out.append(w if (i and w in SMALL) else re.sub(r"(^|[-'’])(\w)", lambda m: m.group(1) + m.group(2).upper(), w))
    return ' '.join(out)

def g(d, *keys):
    for k in keys:
        v = d.get(k) if isinstance(d, dict) else None
        if v not in (None, '', []): return v
    return None

def sirene_get(params, tries=6):
    url = SIRENE + '?' + urllib.parse.urlencode(params)
    for t in range(tries):
        try:
            body, _, _, _ = L.http(url, None, 60, {'Accept': 'application/json'})
            return json.loads(body)
        except Exception as e:
            code = getattr(e, 'code', 0)
            if code == 400: return {'results': [], 'total_pages': 0}
            wait = 20 * (t + 1) if code == 429 else 5 * (t + 1)
            print(f'  Sirene {params.get("activite_principale")} {params.get("departement")} p{params.get("page")} : {e}, attente {wait} s', flush=True)
            time.sleep(wait)
    raise RuntimeError('Sirene indisponible')

def etab_fiche(res, e, code, dept):
    """Fiche JamHit d'un établissement (résultat d'entreprise + établissement) ou None."""
    if str(g(e, 'etat_administratif') or 'A') != 'A': return None
    siret = re.sub(r'\D', '', str(g(e, 'siret') or ''))
    if len(siret) != 14: return None
    if str(g(res, 'statut_diffusion') or g(e, 'statut_diffusion') or 'O') == 'P': return None
    ens = g(e, 'liste_enseignes') or []
    ens = [x for x in ens if isinstance(x, str) and x.strip()] if isinstance(ens, list) else [str(ens)]
    com = g(e, 'nom_commercial') or ''
    legal = g(res, 'nom_raison_sociale') or g(res, 'nom_complet') or ''
    name = nice(ens[0] if ens else (com or legal))
    if not name or '[ND]' in name or '[ND]' in legal: return None
    ecode = str(g(e, 'activite_principale') or code)
    if ecode != code: return None
    kind = classify(code, ' '.join([name, com, legal] + ens))
    if not kind: return None
    nj = str(g(res, 'nature_juridique') or '')
    comp = res.get('complements') or {}
    person = (nj == '1000' or comp.get('est_entrepreneur_individuel') is True) and not ens and not com
    zip_ = str(g(e, 'code_postal') or '')[:5]
    city = nice(g(e, 'libelle_commune') or '')
    adr = str(g(e, 'adresse') or '')
    street = nice(re.split(r'\s\d{5}\s', ' ' + adr + ' ')[0].strip()) if adr else ''
    try: lat, lon = float(g(e, 'latitude') or 0), float(g(e, 'longitude') or 0)
    except (TypeError, ValueError): lat = lon = 0
    created = str(g(e, 'date_creation') or g(res, 'date_creation') or '')[:4]
    info = LIB.get(code, '') + (f' · depuis {created}' if re.match(r'^(19|20)\d\d$', created) else '')
    return {'id': 'p' + siret, 'kind': kind, 'name': name[:160], 'street': street[:160], 'zip': zip_, 'city': city, 'dept': dept,
            'lat': lat, 'lon': lon, 'website': '', 'phone': '', 'src': 'sirene', 'info': info, 'person': bool(person)}

def sirene_dept(code, dept, end):
    vs, page, pages = [], 1, 1
    while page <= pages and page <= 400:
        if time.time() > end: return None
        j = sirene_get({'activite_principale': code, 'departement': dept, 'etat_administratif': 'A', 'per_page': 25, 'page': page})
        pages = int(j.get('total_pages') or 0)
        for res in j.get('results') or []:
            ets = res.get('matching_etablissements') or [res.get('siege') or {}]
            for e in ets:
                cp = str(g(e, 'code_postal') or '')
                if cp and L_dept(cp) and L_dept(cp) != dept: continue
                v = etab_fiche(res, e, code, dept)
                if v: vs.append(v)
        page += 1; time.sleep(0.2)
    return vs

def L_dept(cp):
    if not re.match(r'^\d{5}$', cp): return ''
    if cp.startswith('97'): return cp[:3]
    if cp.startswith('20'): return '2A' if int(cp) < 20200 else '2B'
    return cp[:2]

def send(vs):
    n = 0
    for i in range(0, len(vs), 500): n += L.api('import', {'venues': vs[i:i + 500]}).get('saved', 0)
    return n

def state(key):
    v = L.api('kv-get', extra='&key=' + key).get('value')
    return v if isinstance(v, dict) else {}

def run_sirene(minutes):
    end = time.time() + minutes * 60
    done = state('pros:sirene'); limit = (time.time() - REFRESH_DAYS * 86400) * 1000
    todo = sorted(((c, d) for c in CODES for d in L.DEPTS if done.get(f'{c}|{d}', 0) < limit), key=lambda x: done.get(f'{x[0]}|{x[1]}', 0))
    print(f'Sirene : {len(todo)} couple(s) activité × département à collecter', flush=True)
    total = 0
    for code, dept in todo:
        if time.time() > end: print('Durée atteinte : la suite au prochain passage.', flush=True); break
        try: vs = sirene_dept(code, dept, end)
        except Exception as e: print(f'{code} {dept} : {e}', flush=True); continue
        if vs is None: print('Durée atteinte : la suite au prochain passage.', flush=True); break
        try: send(vs)
        except Exception as e: print(f'{code} {dept} : envoi impossible ({e})', flush=True); continue
        done[f'{code}|{dept}'] = int(time.time() * 1000); total += len(vs)
        if vs: print(f'{code} {dept} : {len(vs)} professionnel(s) ({sum(1 for v in vs if v["person"])} en nom propre)', flush=True)
        if len(done) % 20 == 0: L.api('kv-set', {'key': 'pros:sirene', 'value': done})
    L.api('kv-set', {'key': 'pros:sirene', 'value': done})
    print(f'Sirene : {total} fiches envoyées', flush=True)

OSM_Q = '''[out:json][timeout:180];
area["ISO3166-2"="FR-{d}"]->.a;
(
  nwr["shop"~"^(musical_instrument|music)$"](area.a);
  nwr["craft"~"^(luthier|musical_instrument|piano_tuner|organ_builder|instrument_maker)$"](area.a);
  nwr["amenity"="music_school"](area.a);
);
out center tags;'''

def osm_fiche(el, dept):
    t = el.get('tags') or {}
    name = (t.get('name') or '').strip()
    if not name: return None
    kind = 'magasin' if t.get('shop') in ('musical_instrument', 'music') else 'ecole' if t.get('amenity') == 'music_school' else 'luthier' if t.get('craft') else ''
    if not kind: return None
    v = L.venue_of({**el, 'tags': {**t, 'amenity': 'theatre'}}, dept)   # mêmes champs que les lieux (adresse, site, téléphone, e-mail publié)
    if not v: return None
    v['kind'] = kind; v['info'] = 'Disquaire' if t.get('shop') == 'music' else ''
    return v

def run_osm(minutes):
    end = time.time() + minutes * 60
    done = state('pros:osm'); limit = (time.time() - REFRESH_DAYS * 86400) * 1000
    todo = sorted((d for d in L.DEPTS if done.get(d, 0) < limit), key=lambda d: done.get(d, 0))
    print(f'OpenStreetMap : {len(todo)} département(s) à collecter', flush=True)
    total = 0
    for d in todo:
        if time.time() > end: print('Durée atteinte : la suite au prochain passage.', flush=True); break
        q = urllib.parse.urlencode({'data': OSM_Q.replace('{d}', d)}).encode(); res = None
        for attempt in range(len(L.OVERPASS) * 2):
            url = L.OVERPASS[attempt % len(L.OVERPASS)]
            try: body, _, _, _ = L.http(url, q, 200); res = json.loads(body); break
            except Exception as e: print(f'  {d} : {url} indisponible ({e})', flush=True); time.sleep(10)
        if res is None: continue
        vs = [v for v in (osm_fiche(el, d) for el in res.get('elements', [])) if v]
        try: send(vs)
        except Exception as e: print(f'{d} : envoi impossible ({e})', flush=True); continue
        done[d] = int(time.time() * 1000); total += len(vs)
        print(f'{d} : {len(vs)} professionnel(s) OpenStreetMap', flush=True); time.sleep(3)
        L.api('kv-set', {'key': 'pros:osm', 'value': done})
    print(f'OpenStreetMap : {total} fiches envoyées', flush=True)

def sonde():
    j = sirene_get({'activite_principale': '32.20Z', 'departement': '44', 'etat_administratif': 'A', 'per_page': 2, 'page': 1})
    print(json.dumps(j, ensure_ascii=False, indent=1)[:5000])
    for code in ('32.20Z', '47.59B', '90.02Z'):
        vs = sirene_dept(code, '44', time.time() + 600) or []
        print(f'{code} 44 : {len(vs)} retenus ; exemples :', json.dumps(vs[:4], ensure_ascii=False))

if __name__ == '__main__':
    args = sys.argv[1:]
    minutes = int(args[args.index('--minutes') + 1]) if '--minutes' in args else 40
    mode = next((a for a in args if a in ('sirene', 'osm', 'sonde')), '')
    if mode == 'sonde': sonde()
    elif mode == 'sirene': run_sirene(minutes)
    elif mode == 'osm': run_osm(minutes)
    else:
        run_osm(min(15, minutes)); run_sirene(minutes)
