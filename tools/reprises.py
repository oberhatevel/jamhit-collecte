#!/usr/bin/env python3
"""Agent des groupes de reprises et des tribute bands (13/12/2026, demande de l'utilisateur : « base de prospection
opérationnelle de 100 groupes français de reprises et tribute bands »). Lancé par .github/workflows/lieux.yml du dépôt
public jamhit-collecte (mode « reprises », et chaque nuit dans « tout ») ; non mis en ligne.

    python3 tools/reprises.py [--minutes 30]

1. Recherche Brave (brave.py, plafond du jour commun à tous les agents) : alternance de recherches « tribute <artiste> »
   (artistes souvent repris en France) et « groupe de reprises <ville> » ; annuaires, réseaux sociaux, presse, plateformes
   d'agences et pages déjà connues écartés.
2. Site du groupe lu par nos scripts (robots.txt respecté, accueil + 3 pages « contact / booking / le groupe / dates ») :
   adresses e-mail publiées (génériques seulement ; une adresse prénom.nom n'est jamais envoyée), liens vers les réseaux
   sociaux (gardés comme liens, jamais lus).
3. Gemini « lite », sans recherche : est-ce un groupe de reprises ou un tribute band basé en France, nom, ville, code postal,
   styles, artiste honoré, et une phrase d'accroche tirée du site (rien d'inventé).
4. Envoi au serveur (api/reprises.php bp-import) : fiche ajoutée à l'annuaire des groupes si absente, ligne de prospection
   à relire dans Administration → Prospection → Groupes. Arrêt quand l'objectif (100 groupes avec une adresse) est atteint.
Rien n'est écrit dans le dépôt. Clés BRAVE_API_KEY et GEMINI_API_KEY, jeton JAMHIT_TOKEN."""
import json, os, re, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lieux as L
import brave as B
import studios as S

API = os.environ.get('JAMHIT_REPRISES_API', '') or re.sub(r'venues\.php$', 'reprises.php', L.API)
WORKERS = 5

# Artistes les plus souvent honorés par des tribute bands en France (une recherche chacun, puis nouveau tour)
TRIBUTES = ['Queen', 'AC/DC', 'Téléphone', 'Indochine', 'Johnny Hallyday', 'Jean-Jacques Goldman', 'Pink Floyd', 'U2', 'The Beatles', 'Muse',
    'Noir Désir', 'Dire Straits', 'Coldplay', 'Metallica', 'ABBA', 'Michael Jackson', 'Elvis Presley', 'The Rolling Stones', 'Led Zeppelin', 'Supertramp',
    'Mylène Farmer', 'Daniel Balavoine', 'Michel Sardou', 'France Gall', 'Renaud', 'Linkin Park', 'Nirvana', 'Red Hot Chili Peppers', 'Bon Jovi', 'Scorpions',
    'Iron Maiden', 'The Police', 'The Cure', 'Depeche Mode', 'Serge Gainsbourg', 'Claude François', 'Amy Winehouse', 'Santana', 'Eagles', 'Toto', 'Genesis',
    'Oasis', 'Tina Turner', 'Deep Purple', 'Pink', 'Calogero', 'Bruce Springsteen', 'Eric Clapton', 'Simple Minds', 'Earth Wind & Fire']
REPRISE_Q = ['groupe de reprises {z}', 'groupe de reprises pop rock mariage soirée {z}', 'cover band reprises {z}']

BAD = re.compile(r'(^|\.)(facebook|instagram|youtube|tiktok|twitter|x|linkedin|spotify|deezer|soundcloud|bandcamp|wikipedia|leboncoin|pagesjaunes|'
                 r'mariages?|mariage|zankyou|1001|weddingpark|starofservice|animafac|groupe-musique|annuaire|agence|booking|kiwi|eventbrite|billetreduc|'
                 r'fnacspectacles|ticketmaster|seetickets|songkick|bandsintown|ouest-france|lefigaro|leparisien|actu|francebleu|20minutes|ladepeche|'
                 r'sudouest|letelegramme|lavoixdunord|estrepublicain|dna|midilibre|nicematin|varmatin|google|apple|amazon|discogs|allmusic|setlist|'
                 r'musicme|universal|warner|sony|nostalgie|rtl|cherie|rfm|europe1|wix|jimdo)\.', re.I)
SOCIAL = re.compile(r'https?://(?:www\.|m\.)?(facebook\.com|instagram\.com|youtube\.com|tiktok\.com|soundcloud\.com|bandcamp\.com)/[^\s"\'<>]{2,120}', re.I)
PAGES = re.compile(r'contact|booking|groupe|le-groupe|qui-sommes|bio|dates|concerts|agenda|mentions', re.I)
TAG_RE = re.compile(r'<(script|style|noscript)\b.*?</\1>|<[^>]+>', re.S | re.I)

def api(action, payload=None, tries=4):
    data = json.dumps(payload).encode() if payload is not None else None
    for t in range(tries):
        try:
            body, _, _, _ = L.http(f'{API}?a={action}&k={urllib.parse.quote(L.TOKEN)}', data, 120, {'Content-Type': 'application/json'} if data else None)
            return json.loads(body)
        except Exception as e:
            if t == tries - 1: raise
            print(f'  serveur JamHit ({action}) : {e}, nouvel essai', flush=True); time.sleep(15 * (t + 1))

def host(u):
    return (urllib.parse.urlsplit(u).hostname or '').lower().removeprefix('www.')

def cands(q, known):
    """Résultats Brave d'une recherche → sites de groupes possibles (un par domaine, domaines connus écartés)."""
    out = []
    for r in B.search(q, 20):
        u = r['url']; h = host(u)
        if not h or BAD.search(h) or h in known: continue
        if not re.search(r'reprise|cover|tribute|hommage|groupe|band|live|concert|orchestre|bal', r['title'] + ' ' + r['description'], re.I): continue
        known.add(h)
        out.append({'url': u, 'title': r['title'], 'desc': r['description']})
        if len(out) >= 10: break
    return out

def read_site(url):
    """Accueil + 3 pages utiles du même site → (texte, adresses e-mail {email: page}, réseaux sociaux, adresse finale)."""
    page, final = L.fetch_page(url)
    if not page: return '', {}, [], final
    texts = [page]; emails = {}; socials = []
    for e in L.emails_in(page): emails.setdefault(e, final)
    links = []
    for href, label in L.LINK_RE.findall(page):
        try: u = urllib.parse.urljoin(final, href.strip())
        except ValueError: continue
        if u.startswith('http') and L.same_site(u, final) and (PAGES.search(href) or PAGES.search(re.sub('<[^>]+>', '', label))) and u not in links and u != final: links.append(u)
    for u in links[:3]:
        try:
            time.sleep(1); p, f = L.fetch_page(u)
            texts.append(p)
            for e in L.emails_in(p): emails.setdefault(e, f)
        except Exception: pass
    for t in texts:
        for m in SOCIAL.finditer(t):
            s = m.group(0).split('?')[0].rstrip('/.')
            if s not in socials and not re.search(r'/(sharer|share|intent|plugins|dialog|watch\?)', s): socials.append(s)
    import html as _h
    text = re.sub(r'\s+', ' ', _h.unescape(' '.join(TAG_RE.sub(' ', t) for t in texts))).strip()
    return text, emails, socials[:4], final

def prompt(text, title):
    return ("Voici le texte du site web « " + title[:120] + " ». Réponds uniquement par un objet JSON :\n"
            "{\"est_groupe\": true/false (c'est le site d'UN groupe de musique qui joue en public des reprises ou un tribute band, basé en France ;"
            " false pour une agence, un annuaire, une salle, un article, un DJ seul, une école),"
            " \"type\": \"reprises\" ou \"tribute\", \"artiste_honore\": \"pour un tribute band, l'artiste ou le groupe repris, sinon vide\","
            " \"nom\": \"nom du groupe\", \"ville\": \"ville où le groupe est basé\", \"code_postal\": \"5 chiffres si le texte le donne, sinon vide\","
            " \"departement\": \"numéro du département si le texte le donne, sinon vide\", \"styles\": [\"2 à 3 styles\"],"
            " \"accroche\": \"UNE phrase courte et chaleureuse pour commencer un e-mail au groupe, qui cite un fait précis tiré du texte"
            " (formation, répertoire, type de soirées, ancienneté) ; vouvoiement ; jamais de compliment inventé ; 200 caractères au plus\"}\n"
            "N'invente rien d'absent du texte (laisse vide).\n\nTexte :\n" + text[:12000])

def place(info):
    """Code postal : celui du texte, sinon la commune (fichier des communes, sans homonyme), sinon rien."""
    z = re.sub(r'\D', '', str(info.get('code_postal') or ''))[:5]
    city = str(info.get('ville') or '').strip()[:80]
    if len(z) == 5: return z, city
    try:
        c = COMMUNES.get(S_norm(city))
        if c and isinstance(c, dict) and re.fullmatch(r'\d{5}', str(c.get('zip', ''))): return c['zip'], city
        if c and isinstance(c, (list, tuple)) and c and re.fullmatch(r'\d{5}', str(c[0])): return str(c[0]), city
    except Exception: pass
    return '', city

def S_norm(s):
    """Même clé que tools/data/communes.json (tools/geo_cp.py norm)."""
    import unicodedata
    s = unicodedata.normalize('NFD', (s or '').lower()); s = ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn')
    s = re.sub(r'\b(saint|sainte)\b', lambda m: 'st' if m.group(1) == 'saint' else 'ste', s)
    return re.sub(r'[^a-z0-9]', '', s)

def load_communes():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'communes.json')
    try:
        d = json.load(open(p, encoding='utf-8'))
        if isinstance(d, dict): return d
    except Exception: pass
    return {}
COMMUNES = {}

def band_of(info, cand, emails, socials, site):
    """Réponse de Gemini → groupe pour l'import (ou None)."""
    if not isinstance(info, dict) or info.get('est_groupe') is not True: return None
    name = str(info.get('nom') or '').strip()[:160]
    if len(name) < 2: return None
    z, city = place(info)
    if not z: return None
    kind = 'tribute' if str(info.get('type') or '') == 'tribute' else 'reprises'
    gen = [e for e in emails if L.email_type(e) == 'generique' and not re.search(r'noreply|no-reply|webmaster|wix|sentry|rgpd|privacy', e)]
    email = {'email': gen[0], 'page': emails[gen[0]], 'type': 'generique'} if gen else None
    styles = [str(x)[:40] for x in (info.get('styles') or []) if isinstance(x, str)][:3]
    hook = re.sub(r'\s+', ' ', str(info.get('accroche') or '')).strip()[:300]
    return {'name': name, 'kind': kind, 'tribute': str(info.get('artiste_honore') or '').strip()[:120] if kind == 'tribute' else '', 'city': city, 'zip': z,
            'site': site, 'socials': socials, 'styles': styles, 'hook': hook, 'email': email}

def visit(c):
    try:
        text, emails, socials, final = read_site(c['url'])
        if len(text) < 200: return None
        info = S.json_in(S.gemini(prompt(text, c['title'])))
    except B.Stop: raise
    except Exception as e:
        print(f"  {host(c['url'])} : {str(e)[:100]}", flush=True); return None
    root = final if final.startswith('http') else c['url']
    p = urllib.parse.urlsplit(root); root = f'{p.scheme}://{p.netloc}/'
    return band_of(info, c, emails, socials, root)

def queries(done):
    """Recherches dans l'ordre : un tribute, une ville, un tribute… (jamais deux fois la même avant un nouveau tour)."""
    t = [('t', a, f'tribute {a} groupe france concert') for a in TRIBUTES]
    v = [('v', z, REPRISE_Q[i % len(REPRISE_Q)].format(z=z)) for i, z in enumerate(S.VILLES)]
    out = []
    for i in range(max(len(t), len(v))):
        if i < len(t): out.append(t[i])
        if i < len(v): out.append(v[i])
    todo = [q for q in out if f'{q[0]}|{q[1]}' not in done]
    return todo or out, not todo

def run(minutes=30):
    if not B.KEY: print('::warning::BRAVE_API_KEY absente : agent des groupes de reprises arrêté.'); return
    if not S.GEMINI_KEY: print('::warning::GEMINI_API_KEY absente : agent des groupes de reprises arrêté.'); return
    global COMMUNES; COMMUNES = load_communes()
    from concurrent.futures import ThreadPoolExecutor
    end = time.time() + minutes * 60
    cfg = api('bp-config') or {}
    target = int(cfg.get('target') or 100); have = int(cfg.get('with_email') or 0)
    if have >= target: print(f'Objectif atteint ({have} groupes avec une adresse sur {target}) : rien à faire.', flush=True); return
    known = set(cfg.get('hosts') or [])
    done = set((L.api('kv-get', extra='&key=reprises:done') or {}).get('value') or [])
    todo, fresh = queries(done)
    if fresh: done = set()
    print(f'{len(todo)} recherches à faire ; {have} groupes avec une adresse sur un objectif de {target}', flush=True)
    pool = ThreadPoolExecutor(WORKERS); added = mails = 0
    try:
        for kind, z, q in todo:
            if time.time() > end: print('Durée atteinte : la suite au prochain passage.', flush=True); break
            if have >= target: print('Objectif atteint.', flush=True); break
            try: cs = cands(q, known)
            except B.Stop: raise
            except Exception as e: print(f'{q} : recherche impossible ({str(e)[:100]})', flush=True); continue
            rows = [r for r in pool.map(visit, cs) if r]
            if rows:
                try:
                    res = api('bp-import', {'bands': rows}) or {}
                    added += int(res.get('added') or 0)
                except Exception as e: print(f'{q} : envoi impossible ({e})', flush=True); continue
            n_mail = sum(1 for r in rows if r.get('email')); mails += n_mail; have += n_mail
            done.add(f'{kind}|{z}')
            L.api('kv-set', {'key': 'reprises:done', 'value': sorted(done)})
            print(f'{q} : {len(cs)} sites lus, {len(rows)} groupes ({n_mail} avec une adresse)', flush=True)
    except B.Stop as e:
        print(f'Arrêt : {e}. Reprise au prochain passage.', flush=True)
    pool.shutdown(wait=True)
    print(f'Total : {added} groupes ajoutés à la base, {mails} adresses ; {B.budget().report()}', flush=True)
    try: print('Base :', json.dumps(api('bp-stats'), ensure_ascii=False), flush=True)
    except Exception: pass

if __name__ == '__main__':
    if not L.TOKEN: sys.exit('JAMHIT_TOKEN manquant')
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    run(float(args.get('--minutes', 30)))
