#!/usr/bin/env python3
"""Collecte des lieux de musique pour l'annuaire JamHit (lancé par .github/workflows/lieux.yml ; non mis en ligne).

    python3 tools/lieux.py osm [--depts 44,85] [--minutes 150]   # lieux d'OpenStreetMap (Overpass), départements les plus anciens d'abord
    python3 tools/lieux.py emails [--minutes 45]     # adresses e-mail publiques relevées sur le site de chaque lieu
    python3 tools/lieux.py repetition [--minutes 40]  # passage léger : seulement les lieux de répétition, toute la France
    python3 tools/lieux.py fichiers [liste.json…]    # listes fournies (tools/data/*.json, ex. adhérents de la FEDELIMA)

Les résultats sont envoyés au serveur (api/venues.php, jeton JAMHIT_TOKEN = cron_token) ; rien n'est écrit dans le dépôt.
Règles : API Overpass utilisée avec retenue (une requête à la fois, pause entre départements) ; sites visités poliment
(robots.txt respecté, 4 pages au plus par site : accueil, contact, mentions légales, une seconde à 10 s de délai max) ;
seules les adresses affichées publiquement sont relevées, avec la page où elles figurent.
Données OpenStreetMap © les contributeurs d'OpenStreetMap, licence ODbL."""
import html, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request, urllib.robotparser
from concurrent.futures import ThreadPoolExecutor

API = os.environ.get('JAMHIT_API', 'https://jamhit.fr/api/venues.php')
TOKEN = os.environ.get('JAMHIT_TOKEN', '')
UA = 'JamHitBot/1.0 (annuaire des lieux de musique ; +https://jamhit.fr/annuaire/)'
OVERPASS = ['https://overpass-api.de/api/interpreter', 'https://overpass.private.coffee/api/interpreter', 'https://overpass.kumi.systems/api/interpreter']
DEPTS = [f'{i:02d}' for i in range(1, 96) if i != 20] + ['2A', '2B', '971', '972', '973', '974', '976']

# ---------------------------------------------------------------- OpenStreetMap
# Lieux de répétition (26/11/2026) : l'étiquette amenity=music_rehearsal_place est rare dans OpenStreetMap ; on prend aussi
# les studios marqués « répétition » et tout lieu dont le nom cite la répétition (studio de répétition, salle de répét…),
# sauf les rues et arrêts.
REHEARSAL = '''  nwr["amenity"="music_rehearsal_place"](area.a);
  nwr["studio"~"^(rehearsal|music_rehearsal|rehearsal_room)$"](area.a);
  nwr["music_rehearsal"="yes"](area.a);
  nwr["name"~"r[eé]p[eé]t|repet",i][!"highway"][!"public_transport"][!"railway"](area.a);'''
REHEARSAL_RE = re.compile(r'r[eé]p[eé]t|\brepet', re.I)

def overpass_query(dept, rehearsal_only=False):
    body = REHEARSAL if rehearsal_only else '''  nwr["amenity"~"^(theatre|music_venue|concert_hall|events_venue|arts_centre|music_rehearsal_place)$"](area.a);
  nwr["amenity"~"^(bar|pub|cafe|restaurant|nightclub)$"]["live_music"="yes"](area.a);
  nwr["amenity"="studio"]["studio"~"^(audio|recording|music)$"](area.a);
''' + REHEARSAL
    return f'''[out:json][timeout:180];
area["ISO3166-2"="FR-{dept}"]->.a;
(
{body}
);
out center tags;'''

def kind_of(t):
    a = t.get('amenity', '')
    if a == 'music_rehearsal_place' or t.get('music_rehearsal') == 'yes' or t.get('studio') in ('rehearsal', 'music_rehearsal', 'rehearsal_room') \
            or (REHEARSAL_RE.search(t.get('name') or '') and a not in ('theatre', 'concert_hall', 'music_venue') and not t.get('highway')):
        return 'repetition'
    if a == 'theatre': return 'theatre'
    if a in ('music_venue', 'concert_hall', 'events_venue'): return 'salle'
    if a == 'arts_centre': return 'culture'
    if a == 'music_rehearsal_place': return 'repetition'
    if a == 'studio': return 'studio'
    if t.get('live_music') == 'yes': return 'bar'
    return ''

def venue_of(el, dept):
    t = el.get('tags') or {}
    name, kind = (t.get('name') or '').strip(), kind_of(t)
    if not name or not kind: return None
    c = el.get('center') or el
    street = ' '.join(x for x in (t.get('addr:housenumber', ''), t.get('addr:street', '') or t.get('addr:place', '')) if x).strip()
    return {'id': el['type'][0] + str(el['id']), 'kind': kind, 'name': name, 'street': street,
            'zip': (t.get('addr:postcode') or '').strip()[:5], 'city': (t.get('addr:city') or '').strip(), 'dept': dept,
            'lat': c.get('lat', 0), 'lon': c.get('lon', 0),
            'website': (t.get('website') or t.get('contact:website') or t.get('url') or '').strip(),
            'phone': (t.get('phone') or t.get('contact:phone') or '').split(';')[0].strip(),
            'email': (t.get('email') or t.get('contact:email') or '').split(';')[0].strip()}

def http(url, data=None, timeout=60, headers=None):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers.get_content_charset() or 'utf-8', r.geturl(), r.headers.get_content_type()

def api(action, payload=None, extra='', tries=4):
    """Appel du serveur JamHit ; erreurs réseau passagères réessayées (jamais d'arrêt de toute la collecte pour une)."""
    data = json.dumps(payload).encode() if payload is not None else None
    for t in range(tries):
        try:
            body, _, _, _ = http(f'{API}?a={action}&k={urllib.parse.quote(TOKEN)}{extra}', data, 120, {'Content-Type': 'application/json'} if data else None)
            return json.loads(body)
        except Exception as e:
            if t == tries - 1: raise
            print(f'  serveur JamHit ({action}) : {e}, nouvel essai', flush=True); time.sleep(15 * (t + 1))

def run_osm(depts, minutes=150, fresh_days=25):
    """Départements collectés depuis plus de fresh_days jours (ou jamais), les plus anciens d'abord, dans la limite de
    `minutes` : une collecte interrompue reprend où elle s'était arrêtée au passage suivant (la tâche tourne chaque nuit)."""
    end = time.time() + minutes * 60
    ages = api('depts').get('depts') or {}   # département → date de la dernière collecte (ms) ; liste vide = aucun
    if not isinstance(ages, dict): ages = {}
    limit = (time.time() - fresh_days * 86400) * 1000
    todo = sorted((d for d in depts if ages.get(d, 0) < limit), key=lambda d: ages.get(d, 0))
    print(f'{len(todo)} département(s) à collecter sur {len(depts)}', flush=True)
    total = done = 0
    for d in todo:
        if time.time() > end: print('Durée atteinte : la suite au prochain passage.', flush=True); break
        q = urllib.parse.urlencode({'data': overpass_query(d)}).encode()
        res = None
        for attempt in range(len(OVERPASS) * 2):
            url = OVERPASS[attempt % len(OVERPASS)]
            try:
                body, _, _, _ = http(url, q, 200); res = json.loads(body); break
            except Exception as e:   # serveur occupé (429, 502, 504) ou trop lent : serveur suivant
                print(f'  {d} : {url} indisponible ({e}), nouvel essai', flush=True); time.sleep(10)
        if res is None: print(f'{d} : ÉCHEC Overpass, repris au prochain passage', flush=True); continue
        vs = [v for v in (venue_of(el, d) for el in res.get('elements', [])) if v]
        try:
            for i in range(0, len(vs), 800): api('import', {'venues': vs[i:i + 800]})
            api('dept-done', {'dept': d})
        except Exception as e:
            print(f'{d} : envoi au serveur impossible ({e}), repris au prochain passage', flush=True); continue
        total += len(vs); done += 1
        print(f'{d} : {len(vs)} lieux ({sum(1 for v in vs if v["website"])} avec site)', flush=True)
        time.sleep(5)
    print(f'Total : {total} lieux envoyés ({done} départements)', flush=True)
    ages = api('depts').get('depts', {})
    if len(depts) == len(DEPTS) and all(ages.get(d, 0) >= limit for d in DEPTS):   # toute la France à jour : ménage
        print('Ménage :', json.dumps(api('cleanup'), ensure_ascii=False), flush=True)
    print('Base :', json.dumps(api('stats'), ensure_ascii=False), flush=True)

def run_rehearsal(depts, minutes=40):
    """Passage léger : seulement les lieux de répétition, tous les départements (dans un ordre au hasard : des passages
    interrompus finissent par tout couvrir), sans toucher à la date de collecte complète des départements."""
    import random
    end = time.time() + minutes * 60; total = 0; order = list(depts); random.shuffle(order)
    for d in order:
        if time.time() > end: print('Durée atteinte : la suite au prochain passage.', flush=True); break
        q = urllib.parse.urlencode({'data': overpass_query(d, True)}).encode(); res = None
        for attempt in range(len(OVERPASS) * 2):
            url = OVERPASS[attempt % len(OVERPASS)]
            try: body, _, _, _ = http(url, q, 200); res = json.loads(body); break
            except Exception as e: print(f'  {d} : {url} indisponible ({e}), nouvel essai', flush=True); time.sleep(10)
        if res is None: continue
        vs = [v for v in (venue_of(el, d) for el in res.get('elements', [])) if v]
        if vs:
            try: api('import', {'venues': vs})
            except Exception as e: print(f'{d} : envoi impossible ({e})', flush=True); continue
        total += len(vs); print(f'{d} : {len(vs)} lieu(x) de répétition', flush=True); time.sleep(2)
    print(f'Total : {total} lieux de répétition envoyés', flush=True)
    print('Base :', json.dumps(api('stats'), ensure_ascii=False), flush=True)

def run_files(paths):
    """Listes de lieux fournies (ex. tools/data/fedelima.json, adhérents de la FEDELIMA) : importées à chaque passage ;
    une salle déjà présente dans OpenStreetMap est fusionnée avec sa fiche par le serveur (même site ou même nom)."""
    for p in paths:
        vs = json.load(open(p, encoding='utf-8'))
        if not isinstance(vs, list): continue          # tools/data contient aussi des tables (communes.json) : seules les listes de lieux sont importées
        merged = 0
        for i in range(0, len(vs), 500): merged += api('import', {'venues': vs[i:i + 500]}).get('merged', 0)
        print(f'{os.path.basename(p)} : {len(vs)} lieux envoyés, {merged} fusionnés avec une fiche OpenStreetMap', flush=True)

# ---------------------------------------------------------------- Adresses e-mail publiques
ROLES = set('''contact contacts info infos information informations accueil bonjour hello hola salut billetterie billeterie
reservation reservations resa booking bookings programmation prog programmateur direction administration admin secretariat
secretaire communication com presse press media production prod technique regie studio studios office mail courrier
association asso culture culturel mairie festival jeunesse mediation publics public location locations evenement evenements
event events commercial vente ventes service benevoles benevolat rp management label diffusion artistique concerts concert
salle theatre musique music repetition repetitions inscription inscriptions ecole tourisme'''.split())
BAD_NAMES = {'example', 'exemple', 'domain', 'domaine', 'test', 'yourdomain', 'votredomaine', 'monsite', 'votresite', 'email', 'mail'}   # domaines de démonstration
BAD_HOSTS = ('sentry.io', 'sentry-next.wixpress.com', 'wixpress.com', 'sentry.wixpress.com')
BAD_LOCAL = ('noreply', 'no-reply', 'nepasrepondre', 'ne-pas-repondre', 'donotreply', 'votre', 'your', 'nom', 'prenom', 'name', 'user', 'email', 'adresse', 'xxx', 'exemple', 'example')
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,180}\.[A-Za-z]{2,12}')
LINK_RE = re.compile(r'<a\b[^>]*href\s*=\s*["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', re.I | re.S)
PAGE_WORDS = re.compile(r'contact|nous-?(?:joindre|[ée]crire|contacter)|mentions|legal|l[ée]gales|impressum|infos-?pratiques|acc[eè]s|coordonn|booking|r[ée]servation|programmation', re.I)

def deobfuscate(text):
    t = html.unescape(text)
    t = re.sub(r'\s*[\[\(\{]\s*(?:at|arobase|@)\s*[\]\)\}]\s*', '@', t, flags=re.I)
    t = re.sub(r'\s+(?:arobase)\s+', '@', t, flags=re.I)
    t = re.sub(r'\s*[\[\(\{]\s*(?:dot|point)\s*[\]\)\}]\s*', '.', t, flags=re.I)
    return t

def cf_decode(hexstr):   # protection d'adresses de Cloudflare (data-cfemail)
    try:
        b = bytes.fromhex(hexstr); k = b[0]
        return ''.join(chr(x ^ k) for x in b[1:])
    except Exception: return ''

def email_type(addr):
    local = addr.split('@')[0].lower()
    parts = [p for p in re.split(r'[._-]', local) if p]
    if local in ROLES or any(p in ROLES for p in parts): return 'generique'
    if len(parts) == 2 and all(re.fullmatch(r'[a-zà-ÿ]{2,}', p) for p in parts): return 'nominative'
    return 'generique'

def emails_in(page_html):
    found = []
    for h in re.findall(r'data-cfemail\s*=\s*["\']([0-9a-fA-F]+)["\']', page_html): found.append(cf_decode(h))
    for m in re.findall(r'mailto:([^"\'?>\s]+)', page_html, re.I): found.append(urllib.parse.unquote(m))
    text = deobfuscate(re.sub(r'<(script|style)\b.*?</\1>', ' ', page_html, flags=re.I | re.S))
    found += EMAIL_RE.findall(text)
    out = []
    for e in found:
        e = e.strip().strip('.').lower()
        if not EMAIL_RE.fullmatch(e): continue
        local, dom = e.split('@', 1)
        if re.search(r'\.(png|jpe?g|gif|svg|webp|css|js|ico)$', e) or re.search(r'@\d+x\.', e): continue
        if dom.split('.')[0] in BAD_NAMES or any(dom == h or dom.endswith('.' + h) for h in BAD_HOSTS) or any(local == b or local.startswith(b + '.') for b in BAD_LOCAL): continue
        if e not in out: out.append(e)
    return out

def same_site(a, b):
    ha, hb = urllib.parse.urlsplit(a).hostname or '', urllib.parse.urlsplit(b).hostname or ''
    strip = lambda h: h[4:] if h.startswith('www.') else h
    return strip(ha) == strip(hb)

ROBOTS = {}
def allowed(url):
    p = urllib.parse.urlsplit(url); base = f'{p.scheme}://{p.netloc}'
    if base not in ROBOTS:
        rp = urllib.robotparser.RobotFileParser()
        try:
            body, cs, _, _ = http(base + '/robots.txt', timeout=10)
            rp.parse(body.decode(cs, 'replace').splitlines())
        except Exception: rp.parse([])   # pas de robots.txt : tout est permis
        ROBOTS[base] = rp
    return ROBOTS[base].can_fetch(UA, url)

def fetch_page(url):
    if not allowed(url): return '', url
    body, cs, final, ctype = http(url, timeout=10)
    if ctype not in ('text/html', 'application/xhtml+xml'): return '', final
    return body[:1_500_000].decode(cs, 'replace'), final

# ---- Santé d'un site (06/12/2026) : page d'erreur, site en construction, domaine à vendre ou parqué → lien masqué sur l'annuaire
PARK_HOSTS = re.compile(r'(^|\.)(sedo\.com|sedoparking\.com|afternic\.com|dan\.com|parkingcrew\.net|bodis\.com|above\.com|hugedomains\.com|godaddy\.com|domainmarket\.com|undeveloped\.com|parklogic\.com|uniregistry\.com)$', re.I)
BAD_TITLE = re.compile(r'\b(?:404|410|500|502|503)\b|page (?:non trouv[ée]e|introuvable)|not found|introuvable|^(?:erreur|error)\b|\b(?:erreur|error)\s*:?\s*\d{3}|suspendu|suspended|en construction|under construction|coming soon|bient[oô]t (?:disponible|en ligne)|site en (?:cours|maintenance)|maintenance mode|for sale|[àa] vendre|parked|index of /|welcome to nginx|default (?:web )?(?:site )?page|apache2? .*default|^it works|domaine? (?:r[ée]serv[ée]|en vente)|site d[ée]sactiv[ée]|account suspended', re.I)
BAD_TEXT = re.compile(r'(?:site|page)s? (?:est |actuellement |internet )?(?:en (?:cours de )?construction|en maintenance)|under construction|coming soon|domain(?: name)? (?:is )?(?:for sale|parked)|this domain (?:has been registered|is parked|may be for sale|is for sale)|buy this domain|achetez ce (?:nom de )?domaine|ce (?:nom de )?domaine (?:est )?(?:[àa] vendre|en vente|r[ée]serv[ée]|a [ée]t[ée] (?:enregistr|r[ée]serv)[ée])|account (?:has been )?suspended|compte (?:a [ée]t[ée] )?suspendu|site (?:a [ée]t[ée] |est )?(?:suspendu|d[ée]sactiv[ée]|ferm[ée] d[ée]finitivement)|f[ée]licitations ?! votre (?:site|domaine)|votre site (?:est en ligne|sera bient[oô]t)|page (?:par d[ée]faut|d.attente)', re.I)

def page_problem(page, final):
    """Raison si la page n'est pas une vraie page du site (erreur affichée, construction, domaine parqué), sinon ''."""
    host = urllib.parse.urlsplit(final).hostname or ''
    if PARK_HOSTS.search(host): return 'domaine à vendre ou parqué'
    m = re.search(r'<title[^>]*>(.*?)</title>', page, re.I | re.S)
    title = re.sub(r'\s+', ' ', html.unescape(m.group(1))).strip() if m else ''
    if title and BAD_TITLE.search(title): return 'titre : ' + title[:80]
    text = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', re.sub(r'<(script|style|noscript)\b.*?</\1>', ' ', page, flags=re.I | re.S)))).strip()
    if len(text) < 2500:   # petite page d'attente seulement (un vrai site peut citer « en construction » ailleurs)
        m = BAD_TEXT.search(text)
        if m: return 'page : ' + m.group(0)[:80]
    return ''

def error_problem(e):
    """Erreur sûre (page absente, serveur en panne, nom de domaine inconnu, certificat refusé) ou '' si passagère / douteuse."""
    code = getattr(e, 'code', None)
    if isinstance(code, int):   # HTTPError : 401 / 403 / 429 = souvent un blocage des robots, le site marche pour les visiteurs
        return f'erreur HTTP {code}' if code in (404, 410) or code >= 500 else ''
    t = str(getattr(e, 'reason', e))
    if re.search(r'Name or service not known|nodename nor servname|getaddrinfo failed|No address associated|Temporary failure in name resolution', t): return 'nom de domaine introuvable'
    if re.search(r'CERTIFICATE_VERIFY_FAILED|certificate|SSL', t, re.I): return 'certificat HTTPS refusé'
    if re.search(r'Connection refused', t): return 'connexion refusée'
    return ''

def check_site(site):
    """Visite d'un site : une erreur imprévue sur un site ne doit jamais arrêter toute la visite."""
    try: return _check_site(site)
    except Exception as e:
        return {'id': site['id'], 'emails': [], 'url': site.get('website'), 'error': ('erreur : ' + str(e))[:120]}

def _check_site(site):
    url = site['website']; res = {'id': site['id'], 'emails': [], 'url': url}
    try:
        page, final = fetch_page(url)
    except Exception as e:
        res['error'] = str(e)[:120]
        why = error_problem(e)
        if why: res['site'] = 'bad'; res['why'] = why
        return res
    if page:
        why = page_problem(page, final)
        if why: res['site'] = 'bad'; res['why'] = why; return res
        res['site'] = 'ok'
    seen = {}
    for e in emails_in(page): seen.setdefault(e, final)
    links = []
    for href, label in LINK_RE.findall(page):
        try: u = urllib.parse.urljoin(final, href.strip())
        except ValueError: continue   # lien mal formé (ex. « Invalid IPv6 URL »)
        if u.startswith('http') and same_site(u, final) and (PAGE_WORDS.search(href) or PAGE_WORDS.search(re.sub('<[^>]+>', '', label))) and u not in links: links.append(u)
    for u in links[:3]:
        try:
            time.sleep(1)
            p, f = fetch_page(u)
            for e in emails_in(p): seen.setdefault(e, f)
        except Exception: pass
    res['emails'] = [{'email': e, 'page': p, 'type': email_type(e)} for e, p in list(seen.items())[:8]]
    return res

def run_emails(minutes, batch=300):
    end = time.time() + minutes * 60; done = found = 0
    while time.time() < end:
        sites = api('todo', extra=f'&n={batch}').get('sites', [])
        if not sites: break
        results = []
        with ThreadPoolExecutor(max_workers=8) as ex:   # 8 sites différents à la fois, chaque site visité page après page
            for r in ex.map(check_site, sites):
                results.append(r); done += 1; found += bool(r['emails'])
                if time.time() > end: break
        for i in range(0, len(results), 100): api('emails', {'results': results[i:i + 100]})
        print(f'{done} sites visités, {found} avec au moins une adresse', flush=True)
    print('Base :', json.dumps(api('stats'), ensure_ascii=False), flush=True)

if __name__ == '__main__':
    if not TOKEN: sys.exit('JAMHIT_TOKEN manquant')
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    args = dict(zip(sys.argv[2::2], sys.argv[3::2]))
    if mode == 'osm':
        sel = [d.strip().upper() for d in args.get('--depts', '').split(',') if d.strip()]
        run_osm(sel or DEPTS, float(args.get('--minutes', 150)), 0 if sel else 25)   # départements choisis : toujours recollectés
    elif mode == 'emails': run_emails(float(args.get('--minutes', 45)))
    elif mode == 'repetition': run_rehearsal([d.strip().upper() for d in args.get('--depts', '').split(',') if d.strip()] or DEPTS, float(args.get('--minutes', 40)))
    elif mode == 'fichiers': run_files(sys.argv[2:] or sorted(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', f) for f in os.listdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')) if f.endswith('.json')))
    else: sys.exit(__doc__)
