#!/usr/bin/env python3
"""Agent des actualités musicales (16/12/2026, demande de l'utilisateur : « newsletters et actualités musicales alimentées
automatiquement »). Lancé par .github/workflows/lieux.yml du dépôt public jamhit-collecte (mode « actus », et chaque nuit
dans « tout ») ; copie dans tools/ du dépôt du site, non mise en ligne.

    python3 tools/actus.py [--minutes 12] [--sonde]

1. Pistes : flux RSS de sources publiques (SOURCES : organismes de la musique, presse spécialisée) et recherches d'actualités
   Brave de la semaine (QUERIES, plafond du jour commun à tous les agents, brave.py).
2. Pour chaque piste nouvelle (identifiant = 16 premiers caractères du SHA-1 de l'adresse, déjà connues demandées au serveur) :
   page lue par nos scripts (robots.txt respecté, texte seulement, jamais recopié), puis Gemini lite, sans recherche :
   l'information est-elle utile à des musiciens, des groupes, des salles, des studios ou des festivals en France ? Brève de
   90 à 150 mots ÉCRITE AVEC NOS MOTS (aucune phrase reprise, aucune citation), titre, thème, segments, intérêt sur 10, date,
   page de JamHit utile parmi une liste fermée. Rien d'inventé : sans date ou condition dans la page, la brève n'en donne pas.
3. Envoi au serveur (api/newsletter.php nl-news-import) : publiées sur /actualites/, reprises dans la lettre de JamHit.
--sonde : affiche l'état de chaque flux RSS et quelques pistes, sans appel de Gemini ni envoi.
Clés BRAVE_API_KEY et GEMINI_API_KEY, jeton JAMHIT_TOKEN."""
import hashlib, html, json, os, re, sys, time, urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lieux as L
import brave as B
import studios as S

API = os.environ.get('JAMHIT_NL_API', '') or re.sub(r'venues\.php$', 'newsletter.php', L.API)
MAX_NEW = 24          # brèves étudiées par passage (une lettre tous les 15 jours : largement assez)
MIN_SCORE = 6
MIN_MATERIEL = 8     # matériel : seulement l'indispensable pour la scène (pas les lancements de produits)
PER_SOURCE = 4       # pistes étudiées par source et par passage (une source abondante ne remplit pas tout)
SOURCES = [   # flux publics ; un flux injoignable est simplement ignoré (voir --sonde)
    ('Centre national de la musique', 'https://cnm.fr/feed/'),
    ('Ministère de la Culture', 'https://www.culture.gouv.fr/rss'),
    ('SACEM', 'https://societe.sacem.fr/actuimg/rss'),
    ('ADAMI', 'https://www.adami.fr/feed/'),
    ('SPEDIDAM', 'https://spedidam.fr/feed/'),
    ('FEDELIMA', 'https://www.fedelima.org/spip.php?page=backend'),
    ('Audiofanzine', 'https://fr.audiofanzine.com/news/a.rss.xml'),
    ('Sourdoreille', 'https://www.sourdoreille.net/feed/'),
]
QUERIES = ['tremplin musique inscriptions groupes', 'appel à candidatures groupes festival', 'aide CNM musiciens appel à projets', 'appel à projets musiques actuelles',
           'intermittents du spectacle nouvelles règles', 'SACEM artistes nouveauté', 'salle de concert ouverture musiques actuelles', 'studio de répétition ouverture',
           'festival programmation annonce 2027', 'scène locale concerts aide aux salles', 'GUSO cachet artistes nouveauté', 'résidence artistique musique appel à candidatures',
           'pratique amateur musique aide', 'protection auditive musiciens campagne', 'festival recherche groupes', 'concours groupes de musique inscription']
BAD = re.compile(r'(^|\.)(facebook|instagram|youtube|tiktok|twitter|x|linkedin|pinterest|reddit|wikipedia|google|bing|amazon|leboncoin|pagesjaunes|'
                 r'ticketmaster|fnacspectacles|seetickets|billetreduc|songkick|bandsintown|eventbrite|shotgun|dice)\.', re.I)
THEMES = ['tremplins', 'aides', 'metier', 'scenes', 'festivals', 'materiel']
SEGS = ['groupes', 'musiciens', 'salles', 'studios', 'festivals']
LINKS = {'/outils-gratuits/': 'outils gratuits', '/salles-de-concert/': 'annuaire des salles', '/studios-de-repetition/': 'annuaire des studios',
         '/festivals-de-musique/': 'annuaire des festivals', '/groupes-de-musique/': 'annuaire des groupes', '/trouver-des-concerts/': 'guide : trouver des concerts',
         '/cachets-contrats-groupe-musique/': 'guide : cachets et contrats', '/creer-association-groupe-musique/': 'guide : association du groupe',
         '/outils-gratuits/devis-contrat-concert/': 'devis et contrat de cession', '/fonctionnalites/caisse-groupe/': 'caisse et factures',
         '/plan-de-scene-groupe-musique/': 'guide : technique et plan de scène', '/spectacle-live-groupe-musique/': 'guide : spectacle et scène',
         '/organiser-repetition-groupe/': 'guide : répétitions', '/espace-lieu/': 'espace des lieux (fiche d\'une salle, d\'un studio, d\'un festival)',
         '/outils-gratuits/sonometre-en-ligne/': 'sonomètre en ligne', '/fonctionnalites/prompteur-de-scene/': 'prompteur de scène', '/blog/': 'blog'}

def nid(url): return hashlib.sha1(url.encode()).hexdigest()[:16]
def host(u): return (urllib.parse.urlsplit(u).hostname or '').lower().removeprefix('www.')
def api(action, payload=None, tries=4):
    data = json.dumps(payload).encode() if payload is not None else None
    for t in range(tries):
        try:
            body, _, _, _ = L.http(f'{API}?a={action}', data, 120, {'X-Cron-Token': L.TOKEN, **({'Content-Type': 'application/json'} if data else {})})
            return json.loads(body)
        except Exception as e:
            if t == tries - 1: raise
            print(f'  serveur JamHit ({action}) : {e}, nouvel essai', flush=True); time.sleep(15 * (t + 1))

def rss(name, url, days=20):
    """Éléments récents d'un flux RSS ou Atom → [{url, title, description, source, date}]."""
    raw, cs, _, _ = L.http(url, None, 30, {'Accept': 'application/rss+xml, application/atom+xml, application/xml, text/xml'})
    root = ET.fromstring(raw)
    out, limit = [], datetime.now(timezone.utc) - timedelta(days=days)
    for it in root.iter():
        tag = it.tag.split('}')[-1]
        if tag not in ('item', 'entry'): continue
        get = lambda *names: next((c for c in it if c.tag.split('}')[-1] in names), None)
        t, l, d, dt = get('title'), get('link'), get('description', 'summary', 'content'), get('pubDate', 'published', 'updated', 'date')
        link = (l.get('href') or l.text or '').strip() if l is not None else ''
        when = None
        if dt is not None and dt.text:
            try: when = parsedate_to_datetime(dt.text.strip())
            except Exception:
                try: when = datetime.fromisoformat(dt.text.strip().replace('Z', '+00:00'))
                except Exception: when = None
        if when and when.tzinfo and when < limit: continue
        if link.startswith('http') and t is not None and t.text:
            out.append({'url': link, 'title': html.unescape(t.text.strip()), 'description': re.sub(r'<[^>]+>|\s+', ' ', html.unescape(d.text or ''))[:600] if d is not None else '',
                        'source': name, 'date': when.strftime('%Y-%m-%d') if when else ''})
    return out

def page_text(url):
    try:
        page, final = L.fetch_page(url)
    except Exception: return ''
    if not page: return ''
    page = re.sub(r'<(script|style|noscript|nav|footer|header|aside|form)\b.*?</\1>', ' ', page, flags=re.I | re.S)
    m = re.search(r'<(article|main)\b.*?</\1>', page, re.I | re.S)
    t = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', m.group(0) if m else page))).strip()
    return t[:5000]

def prompt(c, text):
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    links = '\n'.join(f'- {u} : {l}' for u, l in LINKS.items())
    return f"""Tu prépares les brèves d'actualité de JamHit, application française pour les musiciens et les groupes qui jouent en live, et annuaire des studios, salles et festivals.
Nous sommes le {today}. Voici une page trouvée sur le web.
Titre : {c['title']}
Source : {c.get('source') or host(c['url'])}
Adresse : {c['url']}
Extrait : {c.get('description', '')}
Texte de la page : {text or '(illisible)'}

Réponds UNIQUEMENT par un objet JSON :
{{"garder": true|false, "raison": "…", "titre": "…", "texte": "…", "theme": "…", "segments": ["…"], "interet": 0-10, "date": "AAAA-MM-JJ" ou "", "lien": "…"}}
Règles :
- garder = true seulement pour une information récente (moins d'un mois), vérifiable dans le texte, concrète et utile en France à des musiciens, des groupes, des salles de concert, des studios de répétition ou des festivals : tremplin ou appel à candidatures (avec date limite si le texte la donne), aide ou financement, changement de règles (droits, intermittence, cachets, son), ouverture ou fermeture d'un lieu, festival qui annonce sa programmation ou cherche des groupes, matériel ou technique utile. Refuse : publicité, annonce de lancement ou test d'un produit (plug-in, logiciel, instrument virtuel, synthé, effet de studio : refuse toujours ; sonorisation, retours ou protection auditive pour la scène : seulement si c'est une information pratique utile, pas une promotion), promotion d'un artiste, chronique d'album, fait divers, politique, page sans date, contenu hors de France, information douteuse.
- titre : 80 caractères au plus, informatif, sans point final.
- texte : 90 à 150 mots, ÉCRIT AVEC TES MOTS (aucune phrase recopiée, aucune citation entre guillemets), au présent, ton neutre ; dis qui est concerné, quoi, quand (dates et conditions seulement si le texte les donne, sinon renvoie à la source), et ce qu'il faut faire. N'invente rien. Pas de lien ni d'adresse dans le texte.
- theme : un de {THEMES}.
- segments : publics concernés parmi {SEGS} (au moins un).
- interet : 0 à 10 (10 = indispensable pour ces publics).
- lien : la page de JamHit la plus utile pour aller plus loin, choisie dans cette liste (sinon "") :
{links}"""

def tkey(t):
    """Titre réduit à ses mots marquants (repérer la même information publiée deux fois)."""
    w = [x for x in re.findall(r"[a-zà-ÿ0-9]{3,}", t.lower()) if x not in ('les', 'des', 'pour', 'une', 'aux', 'dans', 'avec', 'sur', 'est', 'son', 'ses')]
    return set(w)
def same(a, b):
    a, b = tkey(a), tkey(b)
    return bool(a and b) and len(a & b) / min(len(a), len(b)) >= 0.7

def candidates(known, sonde=False):
    out, seen = [], set(known)
    for name, url in SOURCES:
        try:
            items = rss(name, url)
            print(f'  flux {name} : {len(items)} élément(s) récent(s)', flush=True)
        except Exception as e:
            print(f'  flux {name} injoignable ({str(e)[:90]})', flush=True); continue
        for it in items:
            k = nid(it['url'])
            if k in seen or BAD.search(host(it['url'])) or any(same(it['title'], o['title']) for o in out): continue
            seen.add(k); out.append(it)
    day = int(time.strftime('%j'))
    qs = [QUERIES[(day * 5 + i) % len(QUERIES)] for i in range(5)] if not sonde else QUERIES[:2]
    for q in qs:
        try: res = B.news(q)
        except B.Stop as e: print(f'  Brave : {e}', flush=True); break
        except Exception as e: print(f'  Brave « {q} » : {str(e)[:90]}', flush=True); continue
        n = 0
        for r in res:
            k = nid(r['url'])
            if k in seen or BAD.search(host(r['url'])): continue
            seen.add(k); out.append({**r, 'source': r.get('source') or host(r['url'])}); n += 1
        print(f'  Brave « {q} » : {n} piste(s) nouvelle(s)', flush=True)
    return out

def main():
    minutes = 12; sonde = '--sonde' in sys.argv
    if '--minutes' in sys.argv: minutes = float(sys.argv[sys.argv.index('--minutes') + 1])
    end = time.time() + minutes * 60
    try: known = set(api('nl-news-known').get('ids') or [])
    except Exception as e: print(f'Serveur JamHit injoignable ({e}) : arrêt', flush=True); return
    cands = candidates(known, sonde)
    print(f'{len(cands)} piste(s) nouvelle(s)', flush=True)
    if sonde:
        for c in cands[:15]: print(f"  - {c.get('date', '')} {c['source']} · {c['title'][:90]}", flush=True)
        return
    keep, studied, per = [], 0, {}
    for c in cands:
        if studied >= MAX_NEW or time.time() > end: break
        if per.get(c.get('source'), 0) >= PER_SOURCE or any(same(c['title'], k['title']) for k in keep): continue
        per[c.get('source')] = per.get(c.get('source'), 0) + 1
        studied += 1
        try:
            r = S.json_in(S.gemini(prompt(c, page_text(c['url'])), lite=True))
        except B.Stop as e: print(f'  arrêt : {e}', flush=True); break
        except Exception as e: print(f'  Gemini : {str(e)[:100]}', flush=True); continue
        if not isinstance(r, dict) or not r.get('garder') or int(r.get('interet') or 0) < (MIN_MATERIEL if r.get('theme') == 'materiel' else MIN_SCORE):
            print(f"  écartée : {c['title'][:70]} ({(r or {}).get('raison', 'réponse illisible') if isinstance(r, dict) else 'réponse illisible'})"[:160], flush=True); continue
        keep.append({'url': c['url'], 'source': c.get('source') or host(c['url']), 'title': str(r.get('titre') or '')[:120], 'body': str(r.get('texte') or ''),
                     'theme': r.get('theme'), 'segs': [s for s in (r.get('segments') or []) if s in SEGS], 'score': int(r.get('interet') or 0),
                     'link': r.get('lien') if r.get('lien') in LINKS else '', 'at': r.get('date') if re.match(r'^\d{4}-\d{2}-\d{2}$', str(r.get('date') or '')) else (c.get('date') or '')})
        print(f"  gardée ({keep[-1]['score']}/10) : {keep[-1]['title'][:80]}", flush=True)
    if keep:
        try:
            res = api('nl-news-import', {'news': keep})
            print(f"Envoyées : {res.get('ajoutees')} ajoutée(s), {res.get('refusees')} refusée(s) par le serveur", flush=True)
        except Exception as e: print(f'::warning::envoi des brèves impossible : {e}', flush=True)
    print(f'Bilan : {studied} piste(s) étudiée(s), {len(keep)} brève(s) gardée(s) ; {B.budget().report()}', flush=True)

if __name__ == '__main__':
    main()
