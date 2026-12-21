#!/usr/bin/env python3
"""Pilote SEO de JamHit (14/12/2026) : collecte des données de référencement, envoyées à https://jamhit.fr/api/seo.php.

  python3 tools/seo.py gsc       Search Console : requêtes × pages des 28 derniers jours (chaque semaine)
  python3 tools/seo.py suggest   suggestions de Google sur ~60 expressions de départ (une fois par mois)
  python3 tools/seo.py classer   classement par Gemini « lite » des requêtes nouvelles (intention, proximité avec JamHit)
  python3 tools/seo.py index     état d'indexation de chaque page des plans du site (inspection d'URL, lundi et jeudi)
  python3 tools/seo.py tout      les quatre (suggestions seulement si la dernière date de plus de 25 jours)

Search Console : compte de service Google Cloud (secret GSC_KEY = fichier JSON de la clé, ajouté comme utilisateur
« restreint » de la propriété), propriété GSC_SITE (défaut « sc-domain:jamhit.fr », puis « https://jamhit.fr/ »).
Jeton signé avec openssl (aucune bibliothèque à installer). Aucune donnée personnelle : requêtes agrégées par Google.
Coût : API Search Console et suggestions gratuites ; Gemini lite ≈ quelques centimes par mois (plafond du jour commun)."""
import base64, datetime, hashlib, json, os, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lieux as L      # noqa: E402  (appel du serveur avec le jeton de la collecte : L.TOKEN)

API = os.environ.get('JAMHIT_SEO_API', 'https://jamhit.fr/api/seo.php')
UA = 'JamHit-SEO/1.0 (+https://jamhit.fr/contact/)'

# Expressions de départ : les fonctions de JamHit et les besoins des musiciens qui jouent en live (≈ 60)
SEEDS = ['application groupe de musique', 'logiciel gestion groupe musique', 'application musicien', 'gérer un groupe de musique', 'organiser une répétition',
    'planning répétition groupe', 'sondage date répétition', 'setlist', 'créer une setlist', 'durée setlist concert', 'application setlist', 'prompteur paroles',
    'prompteur concert', 'prompteur chanteur', 'tablette sur scène paroles', 'pédale tourne page', 'paroles et accords', 'chordpro', 'transposer accords',
    'grille d\'accords', 'plan de scène', 'stage plot', 'fiche technique groupe', 'fiche technique concert', 'patch son concert', 'rider technique',
    'feuille de route concert', 'planning plateau concert', 'contrat de cession', 'devis concert', 'facture concert musicien', 'cachet musicien',
    'partager cachet groupe', 'caisse commune groupe', 'association groupe de musique', 'statuts association musique', 'guso', 'intermittent du spectacle musicien',
    'studio de répétition', 'local de répétition', 'louer studio répétition', 'salle de concert', 'bar concert groupe', 'trouver des dates de concert',
    'démarcher salles de concert', 'festival de musique', 'proposer son groupe festival', 'groupe de reprises', 'tribute band', 'répertoire groupe de reprises',
    'backing tracks', 'jouer avec des backing tracks', 'métronome en ligne', 'boîte à rythmes en ligne', 'sonomètre en ligne', 'accordeur en ligne',
    'trouver un musicien', 'recruter un batteur', 'musicien remplaçant', 'chanteur cherche groupe']
MODIFS = ['', 'gratuit', 'application', 'comment', 'pdf', 'exemple', 'en ligne', 'logiciel']


def server(action, payload=None, extra=''):
    data = json.dumps(payload).encode() if payload is not None else None
    for t in range(4):
        try:
            body, _, _, _ = L.http(f'{API}?a={action}{extra}', data, 120, {'X-Cron-Token': L.TOKEN, **({'Content-Type': 'application/json'} if data else {})})
            return json.loads(body)
        except Exception as e:
            if t == 3: raise
            print(f'  serveur : {str(e)[:120]}, nouvel essai', flush=True); time.sleep(10 * (t + 1))


# ---------- Search Console ----------
def b64(b): return base64.urlsafe_b64encode(b).rstrip(b'=').decode()

def gsc_token(key, scope='https://www.googleapis.com/auth/webmasters.readonly'):
    """Jeton d'accès OAuth du compte de service (JWT RS256 signé par openssl), lecture seule."""
    now = int(time.time())
    head = b64(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode())
    claim = b64(json.dumps({'iss': key['client_email'], 'scope': scope,
        'aud': key.get('token_uri', 'https://oauth2.googleapis.com/token'), 'iat': now, 'exp': now + 3600}).encode())
    with tempfile.NamedTemporaryFile('w', suffix='.pem', delete=False) as f:
        f.write(key['private_key']); pem = f.name
    try:
        sig = subprocess.run(['openssl', 'dgst', '-sha256', '-sign', pem], input=f'{head}.{claim}'.encode(), capture_output=True, check=True).stdout
    finally:
        os.unlink(pem)
    jwt = f'{head}.{claim}.{b64(sig)}'
    data = urllib.parse.urlencode({'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer', 'assertion': jwt}).encode()
    req = urllib.request.Request(key.get('token_uri', 'https://oauth2.googleapis.com/token'), data=data, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())['access_token']

def gsc_query(tok, site, start, end, start_row):
    url = 'https://www.googleapis.com/webmasters/v3/sites/' + urllib.parse.quote(site, safe='') + '/searchAnalytics/query'
    body = {'startDate': start, 'endDate': end, 'dimensions': ['query', 'page'], 'rowLimit': 25000, 'startRow': start_row, 'dataState': 'final'}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json', 'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read()).get('rows', [])

# ---------- Vérification du site par le compte de service (14/12/2026) ----------
# Quand Search Console refuse d'ajouter l'adresse du compte de service (« e-mail introuvable »), le compte prouve lui-même
# qu'il gère https://jamhit.fr/ par l'API Site Verification (méthode « fichier ») : verif-token donne le nom du fichier
# googleXXXX.html à mettre en ligne à la racine du site, verif le fait vérifier ; le compte devient propriétaire de la
# propriété https://jamhit.fr/ et lit ensuite ses données (lecture seule pour le relevé). API « Site Verification » à activer.
SV = 'https://www.googleapis.com/siteVerification/v1/'
def run_verif(step):
    key = json.loads(os.environ.get('GSC_KEY', '') or '{}')
    if not key: print('GSC_KEY absent.'); return 1
    tok = gsc_token(key, 'https://www.googleapis.com/auth/siteverification')
    dns = step.startswith('verif-dns')   # propriété « Domaine » (sc-domain:jamhit.fr) : enregistrement TXT chez OVH (15/12/2026)
    site = {'type': 'INET_DOMAIN', 'identifier': 'jamhit.fr'} if dns else {'type': 'SITE', 'identifier': os.environ.get('GSC_VERIF_SITE', 'https://jamhit.fr/')}
    meth = 'DNS_TXT' if dns else 'FILE'
    def call(url, body):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json', 'User-Agent': UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e: return e.code, e.read().decode('utf-8', 'replace')[:400]
    if step in ('verif-token', 'verif-dns-token'):
        st, r = call(SV + 'token', {'site': site, 'verificationMethod': meth})
        if dns: print('Vérification, enregistrement DNS TXT à ajouter sur jamhit.fr :', st, r if st != 200 else f"TXT={r.get('token')}")
        else: print('Vérification, fichier à mettre en ligne :', st, r if st != 200 else f"FICHIER={r.get('token')} (contenu : « google-site-verification: {r.get('token')} »)")
        return 0 if st == 200 else 1
    st, r = call(SV + 'webResource?verificationMethod=' + meth, {'site': site})
    print('Vérification du site par le compte de service :', st, r if st != 200 else 'réussie, propriétaires : ' + ', '.join(r.get('owners', [])))
    if st != 200: return 1
    # propriété ajoutée à la liste Search Console du compte (sites.add) : sans elle, la propriété vérifiée n'y apparaît pas
    tok2 = gsc_token(key, 'https://www.googleapis.com/auth/webmasters')
    url = 'https://www.googleapis.com/webmasters/v3/sites/' + urllib.parse.quote('sc-domain:jamhit.fr' if dns else site['identifier'], safe='')
    req = urllib.request.Request(url, data=b'', method='PUT', headers={'Authorization': 'Bearer ' + tok2, 'User-Agent': UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r2: print('Search Console : propriété ajoutée au compte :', r2.status)
    except urllib.error.HTTPError as e: print('Search Console : ajout de la propriété :', e.code, e.read().decode('utf-8', 'replace')[:300]); return 1
    return 0

def run_gsc():
    raw = os.environ.get('GSC_KEY', '').strip()
    if not raw:
        print('Search Console : secret GSC_KEY absent (compte de service Google Cloud) : relevé ignoré. Voir Administration → Référencement.'); return False
    try: key = json.loads(raw)
    except ValueError: print('Search Console : GSC_KEY n\'est pas un fichier JSON de clé de compte de service.'); return False
    tok = gsc_token(key)
    end = datetime.date.today() - datetime.timedelta(days=3); start = end - datetime.timedelta(days=27)
    sites = [os.environ['GSC_SITE']] if os.environ.get('GSC_SITE') else ['sc-domain:jamhit.fr', 'https://jamhit.fr/']
    rows, site, err = None, '', ''
    for s in sites:
        try:
            rows = []; n = 0
            while True:
                part = gsc_query(tok, s, start.isoformat(), end.isoformat(), n)
                rows += part; n += len(part)
                if len(part) < 25000: break
            site = s; break
        except urllib.error.HTTPError as e:
            err += f' {s} : HTTP {e.code} ;'; rows = None
    if rows is None:
        # propriétés auxquelles le compte de service a vraiment accès (diagnostic)
        try:
            req = urllib.request.Request('https://www.googleapis.com/webmasters/v3/sites', headers={'Authorization': 'Bearer ' + tok, 'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                acc = [f"{x.get('siteUrl')} ({x.get('permissionLevel')})" for x in json.loads(r.read()).get('siteEntry', [])]
            print('Search Console : propriétés accessibles à ce compte de service :', ', '.join(acc) or 'aucune', '· adresse du compte :', key.get('client_email', '?'))
        except Exception as e:
            print('Search Console : liste des propriétés illisible :', str(e)[:120])
        print('Search Console : accès refusé.', err, '— vérifiez que l\'adresse du compte de service est ajoutée dans Search Console (Paramètres → Utilisateurs et autorisations).'); return False
    out = [{'q': r['keys'][0], 'page': r['keys'][1], 'clicks': int(r.get('clicks', 0)), 'impr': int(r.get('impressions', 0)), 'pos': round(float(r.get('position', 0)), 2)} for r in rows]
    for i in range(0, max(1, len(out)), 2000):
        server('gsc-import', {'snap': end.isoformat(), 'rows': out[i:i + 2000], 'first': i == 0})
    tot_i = sum(r['impr'] for r in out); tot_c = sum(r['clicks'] for r in out)
    print(f'Search Console ({site}) du {start} au {end} : {len(out)} lignes requête × page, {tot_i} impressions, {tot_c} clics.')
    return True


# ---------- Indexation : inspection d'URL de chaque page des plans du site (21/12/2026) ----------
# API URL Inspection de Search Console (2 000 pages par jour et par propriété, 600 par minute) : état d'indexation,
# raison (« Détectée, actuellement non indexée »…), dernière visite de Google, adresse canonique retenue. Ordre : pages
# jamais relevées, puis non indexées relevées il y a plus de 3 jours, puis indexées depuis plus de 25 jours.
IDX_MAX = int(os.environ.get('IDX_MAX', '600'))
SITEMAPS = ['https://jamhit.fr/sitemap.xml', 'https://jamhit.fr/sitemap-lieux.xml']

def sitemap_urls():
    out = []
    for sm in SITEMAPS:
        try:
            req = urllib.request.Request(sm, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=60) as r: xml = r.read().decode('utf-8', 'replace')
            out += [u.strip() for u in __import__('re').findall(r'<loc>([^<]+)</loc>', xml)]
        except Exception as e: print(f'Plan du site {sm} illisible : {str(e)[:120]}')
    seen = set(); return [u for u in out if u.startswith('https://jamhit.fr/') and not (u in seen or seen.add(u))]

def inspect(tok, site, url):
    body = {'inspectionUrl': url, 'siteUrl': site, 'languageCode': 'fr-FR'}
    req = urllib.request.Request('https://searchconsole.googleapis.com/v1/urlInspection/index:inspect', data=json.dumps(body).encode(),
        headers={'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json', 'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        x = json.loads(r.read()).get('inspectionResult', {}).get('indexStatusResult', {})
    return {'url': url, 'verdict': x.get('verdict', ''), 'state': x.get('coverageState', ''), 'crawl': x.get('lastCrawlTime', ''),
        'fetch': x.get('pageFetchState', ''), 'robots': x.get('robotsTxtState', ''), 'canon': x.get('googleCanonical', '')}

def run_index():
    raw = os.environ.get('GSC_KEY', '').strip()
    if not raw: print('Indexation : secret GSC_KEY absent : relevé ignoré.'); return False
    try: key = json.loads(raw)
    except ValueError: print('Indexation : GSC_KEY illisible.'); return False
    urls = sitemap_urls()
    if not urls: print('Indexation : aucune adresse dans les plans du site.'); return False
    known = server('idx-known').get('items') or {}; now = time.time() * 1000
    if not isinstance(known, dict): known = {}
    def prio(u):
        v = known.get(u)
        if not v: return (0, 0)
        verdict, at = v[0], v[1]
        if verdict != 'PASS' and now - at > 3 * 86400000: return (1, at)
        if verdict == 'PASS' and now - at > 25 * 86400000: return (2, at)
        return (9, at)
    todo = [u for u in sorted(urls, key=prio) if prio(u)[0] < 9][:IDX_MAX]
    if not todo:
        server('idx-import', {'items': [], 'all': urls}); print(f'Indexation : {len(urls)} pages, toutes relevées récemment.'); return True
    tok = gsc_token(key); t0 = time.time()
    sites = [os.environ['GSC_SITE']] if os.environ.get('GSC_SITE') else ['sc-domain:jamhit.fr', 'https://jamhit.fr/']
    site = ''; first = None
    for s in sites:
        try: first = inspect(tok, s, todo[0]); site = s; break
        except urllib.error.HTTPError as e: print(f'Indexation : {s} : HTTP {e.code} {e.read().decode("utf-8", "replace")[:160]}')
    if not site: print('Indexation : inspection refusée sur toutes les propriétés.'); return False
    # 8 pages à la fois (Google en accepte 600 par minute), 25 minutes au plus, envoi au serveur toutes les 100 pages
    import concurrent.futures as cf
    items, errs, stop = [first], [0], [False]
    def one(u):
        if stop[0] or time.time() - t0 > 1500: return None
        for k in range(3):
            try: return inspect(tok, site, u)
            except urllib.error.HTTPError as e:
                msg = e.read().decode('utf-8', 'replace')[:160]
                if e.code == 429 or 'quota' in msg.lower(): stop[0] = True; print('Indexation : quota atteint, suite au prochain passage.', flush=True); return None
                if e.code >= 500 and k < 2: time.sleep(3); continue
                errs[0] += 1; return None
            except Exception:
                if k < 2: time.sleep(3); continue
                errs[0] += 1; return None
    with cf.ThreadPoolExecutor(8) as ex:
        for k, r in enumerate(ex.map(one, todo[1:])):
            if r: items.append(r)
            if len(items) >= 100: server('idx-import', {'items': items}); items = []; print(f'  … {k + 2} / {len(todo)} pages inspectées', flush=True)
    errs = errs[0]
    server('idx-import', {'items': items, 'all': urls})
    st = server('idx-known').get('items') or {}; st = st if isinstance(st, dict) else {}; ok = sum(1 for v in st.values() if v[0] == 'PASS')
    print(f'Indexation ({site}) : {len(todo)} page(s) inspectée(s), {errs} erreur(s) ; {ok} / {len(urls)} pages des plans du site indexées.')
    return True


# ---------- Suggestions de Google ----------
def suggest(q):
    url = 'https://suggestqueries.google.com/complete/search?client=firefox&hl=fr&gl=fr&q=' + urllib.parse.quote(q)
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        j = json.loads(r.read().decode(r.headers.get_content_charset() or 'utf-8', 'replace'))
    return [s for s in (j[1] if isinstance(j, list) and len(j) > 1 else []) if isinstance(s, str)]

def run_suggest(force=False):
    st = server('state', extra='&k2=suggest') or {}
    last = (st.get('v') or {}).get('at', 0)
    if not force and time.time() - last < 25 * 86400:
        print(f'Suggestions : dernier passage il y a {int((time.time() - last) / 86400)} jours (une fois par mois) : ignoré.'); return []
    found = {}
    for seed in SEEDS:
        base = set(w for w in seed.lower().split() if len(w) > 3)
        for m in MODIFS:
            q = (m + ' ' + seed).strip() if m in ('comment',) else (seed + ' ' + m).strip()
            try:
                for s in suggest(q):
                    s = ' '.join(s.lower().split())
                    if s not in found and (not base or base & set(s.split())): found[s] = seed
            except Exception as e:
                print(f'  suggestion « {q} » : {str(e)[:100]}', flush=True)
            time.sleep(1.2)   # poli : une requête par seconde environ
    print(f'Suggestions : {len(found)} expressions trouvées depuis {len(SEEDS)} expressions de départ.')
    server('state-set', {'k': 'suggest', 'v': {'at': int(time.time()), 'n': len(found)}})
    return [{'q': q, 'seed': s, 'src': 'suggest'} for q, s in found.items()]


# ---------- Classement par Gemini lite ----------
PROMPT = """Tu classes des recherches Google pour JamHit, application française pour musiciens et groupes qui jouent en live :
répétitions (agenda, sondages), répertoire (paroles et accords, ChordPro, transposition), setlists, prompteur de scène, backing tracks,
plan de scène et fiche technique, caisse commune et cachets, devis, contrats et factures, annuaires des studios de répétition, salles de concert,
festivals, groupes, musiciens et professionnels, outils gratuits (métronome, boîte à rythmes, sonomètre, accordeur, plan de scène, fiche technique,
setlist, transposeur, feuille de route, planning de plateau, statuts d'association).
Pour chaque recherche donne :
- "intent" : "info" (question, conseil), "outil" (veut un outil gratuit), "produit" (cherche une application ou un logiciel), "local" (cherche un lieu près de chez lui), "autre" ;
- "rel" : 0 à 10, utilité d'une page de JamHit pour cette personne (10 = une fonction de JamHit y répond exactement ; 0 = sans rapport, ex. paroles d'une chanson précise, marque, personne célèbre).
Réponds UNIQUEMENT par une liste JSON : [{"q": "…", "intent": "…", "rel": 7}, …], dans le même ordre.
Recherches :
"""

def run_classer(extra):
    import studios as S   # appel de Gemini lite, plafond du jour commun (brave.Budget)
    known = server('kw-known')
    done = set(known.get('known', []))
    import hashlib
    h = lambda q: hashlib.sha1(' '.join(q.lower().split())[:190].encode()).hexdigest()
    todo = [x for x in extra if h(x['q']) not in done] + [{'q': q, 'src': 'gsc', 'seed': ''} for q in known.get('gsc', [])]
    seen = set(); items = []
    for x in todo:
        if x['q'] in seen: continue
        seen.add(x['q']); items.append(x)
    print(f'Classement : {len(items)} recherches nouvelles à classer.')
    out = []
    for i in range(0, len(items), 80):
        lot = items[i:i + 80]
        try:
            j = S.json_in(S.gemini(PROMPT + '\n'.join('- ' + x['q'] for x in lot)))
        except Exception as e:
            print(f'  Gemini : {str(e)[:150]} : arrêt du classement pour aujourd\'hui.'); break
        by = {str(r.get('q', '')).lower().strip(): r for r in (j or []) if isinstance(r, dict)}
        for k, x in enumerate(lot):
            r = by.get(x['q']) or ((j or [None] * len(lot))[k] if j and len(j) == len(lot) else None)
            if isinstance(r, dict): out.append({'q': x['q'], 'seed': x.get('seed', ''), 'src': x.get('src', 'suggest'), 'intent': r.get('intent', 'autre'), 'rel': r.get('rel', 0)})
        if len(out) >= 400: server('kw-import', {'items': out}); out = []
    if out: server('kw-import', {'items': out})
    print('Classement terminé.')


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'tout'
    if mode in ('verif-token', 'verif', 'verif-dns-token', 'verif-dns'): return run_verif(mode)
    if not L.TOKEN: print('JAMHIT_TOKEN absent : rien envoyé.'); return 1
    sug = []
    if mode in ('gsc', 'tout'): run_gsc()
    if mode in ('index', 'tout'): run_index()
    if mode in ('suggest', 'tout'): sug = run_suggest(force=(mode == 'suggest'))
    if mode in ('classer', 'tout', 'suggest'): run_classer(sug)
    stats = server('stats')
    print('Bilan :', json.dumps({k: stats.get(k) for k in ('snap', 'kw')}, ensure_ascii=False), '· relevés :', len(stats.get('trend', [])))
    return 0


if __name__ == '__main__':
    sys.exit(main())
