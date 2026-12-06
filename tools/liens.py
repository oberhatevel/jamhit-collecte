#!/usr/bin/env python3
"""Agent de repérage de liens entrants (backlinks) pour JamHit (06/12/2026, demande de l'utilisateur ; lancé chaque nuit
par la tâche « Lieux de l'annuaire » du dépôt public jamhit-collecte, mode « liens » ; non mis en ligne).

    python3 tools/liens.py [--minutes 20]           repérage
    python3 tools/liens.py --recheck                pages déjà contactées : le lien vers jamhit.fr est-il en place ?

1. Recherche web de Gemini (Google Search, usage prévu par l'API), thème par thème (RECHERCHES : pages de ressources
   pour musiciens, écoles de musique, MJC et associations, réseaux de musiques actuelles, blogs, comparatifs
   d'applications…), région par région pour les sujets locaux : adresses de pages précises, jamais de réseau social.
2. Visite polie de chaque page (robots.txt respecté, une page par seconde) : écartée si illisible ou trop courte ;
   déjà un lien vers jamhit.fr = notée « lien en place ».
3. Gemini lit la page : un lien vers une page utile de JamHit (PAGES : outils gratuits, guides, annuaires) servirait-il
   ses lecteurs ? Si oui : catégorie, raison, page de JamHit proposée, et brouillon de message court et honnête.
4. Adresse de contact PUBLIÉE sur le site (accueil + pages contact / mentions, comme la visite des lieux : lieux.check_site),
   adresse générique d'abord.
5. Envoi au serveur (api/liens.php import) : un site = une fiche, jamais remplacée. RIEN n'est envoyé aux sites par cet
   agent : l'administrateur relit, corrige et envoie lui-même chaque message (admin.php?v=liens).
Rien n'est écrit dans le dépôt. Clé GEMINI_API_KEY (secret GitHub), jeton JAMHIT_TOKEN (COLLECTE_TOKEN)."""
import urllib.error, html as _h, json, os, re, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lieux as L
import studios as S   # appel de Gemini, lecture du JSON des réponses

L.API = os.environ.get('JAMHIT_LIENS_API', 'https://jamhit.fr/api/liens.php')

# Pages de JamHit qu'un site peut citer utilement (l'agent choisit la plus pertinente pour la page visitée)
PAGES = {
    '/': "page d'accueil : application gratuite pour gérer un groupe de musique (répétitions, setlists, prompteur, caisse)",
    '/outils-gratuits/': "tous les outils gratuits pour musiciens, sans inscription",
    '/outils-gratuits/generateur-plan-de-scene/': "générateur de plan de scène gratuit (stage plot)",
    '/outils-gratuits/generateur-fiche-technique-groupe/': "générateur de fiche technique de groupe (plan, patch, retours, backline)",
    '/outils-gratuits/calculateur-duree-setlist/': "calculateur de durée de setlist",
    '/outils-gratuits/convertisseur-chordpro/': "convertisseur de paroles et accords au format ChordPro",
    '/outils-gratuits/transposer-accords-en-ligne/': "transposeur d'accords en ligne",
    '/outils-gratuits/feuille-de-route-concert/': "feuille de route de concert",
    '/outils-gratuits/planning-plateau-concert/': "planning de plateau pour les soirées à plusieurs groupes (pour les salles)",
    '/outils-gratuits/fiche-technique-salle/': "fiche technique de salle (pour les lieux)",
    '/outils-gratuits/devis-contrat-concert/': "modèle de devis et de contrat de cession pour un concert",
    '/outils-gratuits/statuts-association-pv-assemblee-generale/': "modèle de statuts d'association loi 1901 et de PV d'assemblée générale pour un groupe",
    '/studios-de-repetition/': "annuaire des studios et locaux de répétition en France",
    '/salles-de-concert/': "annuaire des salles de concert et scènes live",
    '/groupes-de-musique/': "annuaire des groupes de musique (booking)",
    '/organiser-repetition-groupe/': "guide : organiser les répétitions d'un groupe",
    '/application-setlist-groupe/': "guide : construire une setlist",
    '/plan-de-scene-groupe-musique/': "guide : plan de scène et fiche technique",
    '/cachets-contrats-groupe-musique/': "guide : cachets, contrats, GUSO pour les groupes",
    '/creer-association-groupe-musique/': "guide : créer l'association de son groupe",
    '/trouver-des-concerts/': "guide : trouver des concerts",
    '/blog/': "blog de conseils pour les groupes de musique",
}

REGIONS = ['Auvergne-Rhône-Alpes', 'Bourgogne-Franche-Comté', 'Bretagne', 'Centre-Val de Loire', 'Corse', 'Grand Est', 'Hauts-de-France',
           'Île-de-France', 'Normandie', 'Nouvelle-Aquitaine', 'Occitanie', 'Pays de la Loire', "Provence-Alpes-Côte d'Azur"]
# Thèmes de recherche ; « {r} » = une recherche par région
RECHERCHES = {
    'ressources': "des pages françaises de liens utiles ou de ressources pour les musiciens et les groupes amateurs (outils en ligne, applications, annuaires, conseils pratiques)",
    'ressources-r': "des pages « ressources », « liens utiles » ou « boîte à outils » destinées aux musiciens et groupes de la région {r} (centres d'information musiques actuelles, pôles régionaux, réseaux de salles)",
    'ecoles-r': "des écoles de musique, conservatoires ou écoles de musiques actuelles de la région {r} qui publient une page de ressources ou de liens utiles pour leurs élèves",
    'mjc-r': "des MJC, maisons de quartier, centres culturels ou associations de la région {r} qui accompagnent des groupes de musique et publient des ressources ou des liens utiles",
    'blogs': "des blogs et sites d'actualité musicale en français qui publient des conseils pratiques ou des sélections d'outils pour les groupes de musique",
    'comparatifs': "des articles en français qui comparent ou recommandent des applications ou logiciels pour les musiciens et groupes (setlist, prompteur, partitions, organisation des répétitions)",
    'tech': "des pages en français sur le son et la technique de scène pour groupes amateurs (fiche technique, plan de scène, patch, balances) qui proposent des modèles ou des outils",
    'admin': "des pages en français qui expliquent l'administratif d'un groupe de musique (association loi 1901, cachets, GUSO, contrat de cession, SACEM) et listent des modèles ou outils",
    'reprises': "des sites et forums d'information en français pour les groupes de reprises et tribute bands (conseils, ressources, annuaires)",
    'repetition': "des pages en français qui listent des studios de répétition ou donnent des conseils pour répéter en groupe",
}
BAD_HOSTS = re.compile(r'(^|\.)(facebook|instagram|twitter|x|tiktok|youtube|youtu|linkedin|pinterest|reddit|google|wikipedia|wikimedia|amazon|fnac|apple|spotify|deezer|'
                       r'soundcloud|discord|leboncoin|pagesjaunes|tripadvisor|yelp|linktr|jamhit|gouv|service-public|legifrance)\.')

def tasks():
    out = []
    for k, q in RECHERCHES.items():
        if '{r}' in q: out += [(f'{k}|{r}', q.replace('{r}', r)) for r in REGIONS]
        else: out.append((k, q))
    return out

def search_prompt(q):
    return ("Cherche sur le web " + q + ".\nDonne jusqu'à 15 pages précises (pas la page d'accueil d'un réseau social, pas de forum privé), "
            "de préférence des pages qui contiennent déjà des liens vers d'autres sites utiles.\n"
            "Réponds seulement en JSON : [{\"url\": \"adresse complète de la page\", \"titre\": \"…\"}]")

def judge_prompt(url, title, text):
    pages = '\n'.join(f'- {p} : {d}' for p, d in PAGES.items())
    return ("Tu aides JamHit (jamhit.fr), une application française gratuite pour les groupes de musique, avec des outils gratuits sans inscription.\n"
            "Voici une page web. Dis si un lien vers une des pages de JamHit ci-dessous serait réellement utile à SES lecteurs "
            "(page de ressources, liste d'outils, conseils pratiques pour musiciens). Si la page n'a aucun rapport, si c'est une boutique, "
            "un concurrent direct, une page sans liens sortants, ou un site non francophone : pertinent = false.\n\n"
            f"Pages de JamHit :\n{pages}\n\n"
            "Si pertinent, rédige un e-mail court (8 à 12 lignes), poli, sincère et précis, en français, signé « Yann — Fondateur de JamHit.fr » : "
            "cite la page visitée par son titre, dis en une phrase ce qu'elle apporte, propose la page de JamHit choisie (adresse complète https://jamhit.fr…) "
            "en expliquant en quoi elle servirait leurs lecteurs, précise que c'est gratuit et sans inscription, aucune exagération, aucune flatterie appuyée, "
            "aucune promesse, pas de « Cher / Chère » ni de prénom inventé (commence par « Bonjour, »), pas de lien de désinscription (ajouté ensuite).\n"
            "Réponds seulement en JSON : {\"pertinent\": true|false, \"type\": \"ressources|ecole|association|blog|comparatif|annuaire|autre\", "
            "\"raison\": \"une phrase\", \"page_jamhit\": \"chemin choisi dans la liste\", \"objet\": \"objet de l'e-mail, 90 caractères au plus\", \"message\": \"…\"}\n\n"
            f"Adresse : {url}\nTitre : {title}\nTexte de la page :\n{text[:10000]}")

TITLE_RE = re.compile(r'<title[^>]*>(.*?)</title>', re.S | re.I)
def page_text(page):
    return re.sub(r'\s+', ' ', _h.unescape(S.TAG_RE.sub(' ', page))).strip()

def fetch_or_parent(url):
    """Page proposée par la recherche ; adresse inventée (404 / 410) : on remonte le chemin jusqu'à l'accueil du site."""
    p = urllib.parse.urlsplit(url); parts = [x for x in p.path.split('/') if x]
    tries = [url] + [f'{p.scheme}://{p.netloc}/' + '/'.join(parts[:i]) + ('/' if i else '') for i in range(len(parts) - 1, -1, -1)]
    for i, u in enumerate(dict.fromkeys(tries)):
        try: return L.fetch_page(u)
        except urllib.error.HTTPError as e:
            if e.code not in (404, 410) or i >= 3: raise
            time.sleep(1)
    return None, url

def best_email(emails):
    """Adresse générique d'abord (contact@, info@…), sinon la première ; (adresse, page) ou ('', '')."""
    for kind in ('generique', None):
        for e in emails:
            if kind is None or e.get('type') == kind: return e['email'], e.get('page', '')
    return '', ''

def candidate(url, title, verdict, emails, linked=False):
    """Fiche pour l'import, ou None si la page n'est pas retenue."""
    if linked: return {'url': url, 'title': title[:250], 'kind': 'autre', 'linked': True}
    if not isinstance(verdict, dict) or verdict.get('pertinent') is not True: return None
    target = str(verdict.get('page_jamhit') or '/').strip()
    if target not in PAGES: target = '/'
    body = str(verdict.get('message') or '').strip()
    if len(body) < 80: return None
    email, epage = best_email(emails)
    return {'url': url, 'title': title[:250], 'kind': str(verdict.get('type') or 'autre'), 'angle': str(verdict.get('raison') or '')[:600],
            'target': target, 'email': email, 'epage': epage, 'subject': str(verdict.get('objet') or '')[:250] or 'Une ressource gratuite pour vos lecteurs musiciens', 'body': body[:4000]}

def run(minutes=20):
    if not S.GEMINI_KEY: print('::warning::GEMINI_API_KEY absente : agent des liens désactivé.'); return
    end = time.time() + minutes * 60
    known = set(L.api('known').get('domains') or [])
    done = set(L.api('state').get('value') or [])
    todo = [t for t in tasks() if t[0] not in done]
    if not todo: done = set(); todo = tasks()   # tout vu : nouveau tour
    print(f'{len(todo)} recherches à faire, {len(known)} sites déjà connus', flush=True)
    seen = kept = 0
    for key, q in todo:
        if time.time() > end: print('Durée atteinte : la suite au prochain passage.', flush=True); break
        try: cands = S.json_in(S.gemini(search_prompt(q), search=True)) or []
        except Exception as e: print(f'{key} : recherche impossible ({e})', flush=True); continue
        rows = []
        for c in cands if isinstance(cands, list) else []:
            if time.time() > end + 300: break
            url = str((c or {}).get('url') or '').strip() if isinstance(c, dict) else ''
            if not S.SITE_RE.fullmatch(url): continue
            host = (urllib.parse.urlsplit(url).hostname or '').lower()
            dom = re.sub(r'^www\d?\.', '', host)
            if not dom or dom in known or BAD_HOSTS.search('.' + dom + '.'): continue
            known.add(dom); seen += 1
            try:
                page, final = fetch_or_parent(url)
                if not page: continue
                text = page_text(page)
                if len(text) < 400: continue
                m = TITLE_RE.search(page); title = re.sub(r'\s+', ' ', _h.unescape(m.group(1))).strip() if m else str(c.get('titre') or dom)
                if 'jamhit.fr' in page.lower():   # déjà cité : rien à demander
                    rows.append(candidate(final, title, None, [], linked=True)); continue
                verdict = S.json_in(S.gemini(judge_prompt(final, title, text)))
                if not (isinstance(verdict, dict) and verdict.get('pertinent') is True): continue
                p = urllib.parse.urlsplit(final)
                # adresse publiée : la page elle-même et ses pages « contact / mentions », sinon l'accueil du site
                emails = L.check_site({'id': dom, 'website': final}).get('emails') or []
                if not emails: emails = L.check_site({'id': dom, 'website': f'{p.scheme}://{p.netloc}/'}).get('emails') or []
                r = candidate(final, title, verdict, emails)
                if r: rows.append(r)
            except Exception as e:
                print(f'  {dom} : {str(e)[:100]}', flush=True)
            time.sleep(1)
        rows = [r for r in rows if r]
        if rows:
            try: L.api('import', {'pages': rows})
            except Exception as e: print(f'{key} : envoi impossible ({e})', flush=True); continue
        kept += len(rows); done.add(key)
        print(f'{key} : {len(cands) if isinstance(cands, list) else 0} pages proposées, {len(rows)} retenues', flush=True)
        L.api('state-set', {'value': sorted(done)})
    print(f'Total : {seen} sites visités, {kept} pages retenues', flush=True)
    print('Base :', json.dumps(L.api('stats'), ensure_ascii=False), flush=True)

def recheck():
    """Pages contactées il y a plus de 3 semaines : le lien vers jamhit.fr a-t-il été ajouté ?"""
    pages = L.api('recheck').get('pages') or []; res = []
    for p in pages:
        try: html, _ = L.fetch_page(p['url']); res.append({'domain': p['domain'], 'linked': 'jamhit.fr' in (html or '').lower()})
        except Exception: res.append({'domain': p['domain'], 'linked': False})
        time.sleep(1)
    if res: print('Pages revues :', len(res), '· liens trouvés :', L.api('checked', {'results': res}).get('linked'), flush=True)

if __name__ == '__main__':
    if not L.TOKEN: sys.exit('JAMHIT_TOKEN manquant')
    args = sys.argv[1:]
    if '--recheck' in args: recheck()
    else: run(float(args[args.index('--minutes') + 1]) if '--minutes' in args else 20)
