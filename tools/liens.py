#!/usr/bin/env python3
"""Agent des liens entrants et du référencement dans les annuaires pour JamHit (06/12/2026, demandes de l'utilisateur ;
lancé chaque nuit par la tâche « Lieux de l'annuaire » du dépôt public jamhit-collecte, mode « liens » ; non mis en ligne).

    python3 tools/liens.py [--minutes 20]           sites à analyser, puis découverte
    python3 tools/liens.py --recheck                demandes envoyées et liens en place : lien présent ? dofollow ? disparu ?

0. Pistes (SEEDS : annuaires et plateformes choisis par l'utilisateur) et sites ajoutés dans l'administration (« À analyser ») :
   analysés en premier.
1. Découverte : recherche web de Gemini (Google Search), thème par thème (RECHERCHES : annuaires musicaux, plateformes,
   annuaires de logiciels, pages de ressources, écoles, MJC, blogs, comparatifs…), région par région pour les sujets locaux.
2. Visite polie de chaque page (robots.txt, une page par seconde ; adresse inventée par la recherche = chemin remonté) ;
   lien vers jamhit.fr déjà présent = « lien en place ».
3. Gemini lit la page : pertinence (0 à 10), type d'opportunité (inscription, e-mail, article, forum, partenariat), page de
   JamHit à proposer, catégorie, descriptions courte et longue, mots-clés, message (ou idée de contribution pour un forum).
4. Score SEO estimé sur 100 (score()) : thème, langue, page indexable, liens sortants, part de liens suivis, HTTPS, démarche
   possible. Formulaire d'inscription repéré (find_form). Adresse de contact PUBLIÉE (lieux.check_site), générique d'abord.
5. Envoi au serveur (api/liens.php, tables seo_) : un site = une fiche. RIEN n'est envoyé ni soumis par cet agent :
   l'administrateur relit, envoie l'e-mail ou remplit lui-même le formulaire avec la fiche prête à copier (admin.php?v=liens).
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

# Faits sur JamHit donnés à Gemini pour les descriptions (rien d'autre ne doit être affirmé)
FACTS = ("JamHit (jamhit.fr) est une application web française pour les groupes de musique, utilisable sur téléphone, tablette et ordinateur : "
         "organisation des répétitions (sondages de dates, agenda partagé, présences), répertoire avec paroles et accords (ChordPro, transposition), "
         "setlists avec durée calculée, prompteur de scène, plan de scène et fiche technique, caisse commune et partage des cachets, messagerie du groupe, "
         "annuaires des studios de répétition, des salles de concert et des groupes. Offre Découverte gratuite ; offre Groupe à 12 € par mois et "
         "Tournée & Orchestre à 24 € par mois, avec 14 jours d'essai sans carte bancaire. Outils gratuits sans inscription : générateur de plan de scène, "
         "fiche technique, transposeur d'accords, convertisseur ChordPro, durée de setlist, feuille de route, devis et contrat de cession, statuts "
         "d'association. Créée en France par Yann, musicien.")

# Pistes données par l'utilisateur (06/12/2026) : ajoutées à analyser si elles ne sont pas déjà connues
SEEDS = [
    {'url': 'https://www.univers-musique.com/', 'action': 'inscription', 'kind': 'annuaire', 'note': "À tester en priorité : inscription dans la catégorie « Logiciels / Programmes »."},
    {'url': 'https://www.easyzic.com/', 'action': 'email', 'kind': 'plateforme', 'note': "Communauté avec annuaire de groupes, artistes et établissements : proposer JamHit comme outil pratique pour les groupes et musiciens."},
    {'url': 'https://fr.audiofanzine.com/', 'action': 'forum', 'kind': 'plateforme', 'note': "Participer aux discussions (gestion de groupe, setlists, scène) ; proposer un article ou un retour d'expérience à la rédaction."},
    {'url': 'https://www.acim.asso.fr/', 'action': 'email', 'kind': 'association', 'note': "Sitothèque de ressources numériques musicales : proposer JamHit (outils numériques pour musiciens). Sélection éditoriale, lien non garanti."},
    {'url': 'https://www.musiciens.fr/', 'action': 'email', 'kind': 'annuaire', 'note': "Annuaire de musiciens professionnels : proposer JamHit dans ses ressources pour les pros et les ensembles."},
    {'url': 'https://www.zikinf.com/', 'action': 'forum', 'kind': 'plateforme', 'note': "Forums et annonces : participer aux discussions, proposer un tutoriel sur l'organisation d'un groupe. Jamais de message purement promotionnel."},
    {'url': 'https://www.musitree.com/', 'action': 'partenariat', 'kind': 'annuaire', 'note': "Annuaire d'artistes et de professionnels : chercher un référencement de ressources ou un partenariat."},
    {'url': 'https://www.annuaire-musique.fr/', 'action': 'inscription', 'kind': 'annuaire', 'note': "Annuaire des professionnels, studios et organisateurs : proposer JamHit comme ressource pour les groupes et prestataires."},
]

REGIONS = ['Auvergne-Rhône-Alpes', 'Bourgogne-Franche-Comté', 'Bretagne', 'Centre-Val de Loire', 'Corse', 'Grand Est', 'Hauts-de-France',
           'Île-de-France', 'Normandie', 'Nouvelle-Aquitaine', 'Occitanie', 'Pays de la Loire', "Provence-Alpes-Côte d'Azur"]
# Thèmes de recherche ; « {r} » = une recherche par région
RECHERCHES = {
    'annuaires': "des annuaires de sites francophones consacrés à la musique qui acceptent l'inscription de nouveaux sites (catégories logiciels, outils, ressources pour musiciens) ; donne la page d'inscription ou la catégorie",
    'plateformes': "des plateformes et communautés musicales françaises (annuaires de groupes et d'artistes, petites annonces entre musiciens, ressources) qui référencent des outils pour les groupes",
    'logiciels': "des annuaires et catalogues français d'applications et de logiciels où un éditeur peut inscrire une application pour musiciens (catégorie musique, organisation, associations)",
    'annuaires-r': "des annuaires culturels, associatifs ou des musiques actuelles de la région {r} qui référencent des ressources ou des outils pour les musiciens et les groupes",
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

def judge_prompt(url, title, text, hint=None):
    pages = '\n'.join(f'- {p} : {d}' for p, d in PAGES.items())
    h = ''
    if hint:
        h = ("Ce site a été choisi par l'administrateur de JamHit" + (f" (démarche envisagée : {hint.get('action')} ; note : {hint.get('note')})" if hint.get('note') else '')
             + " : prépare la démarche même si la page lue n'est que l'accueil ; pertinent = false seulement si le site est sans rapport avec la musique ou fermé.\n")
    return ("Tu aides JamHit à obtenir des liens utiles et honnêtes depuis des sites musicaux français.\n"
            f"Ce qu'est JamHit (n'affirme RIEN d'autre) : {FACTS}\n\n" + h +
            "Voici une page web. Dis si un lien vers une page de JamHit ci-dessous serait réellement utile à SES lecteurs. Si la page n'a aucun rapport, "
            "si c'est une boutique, un concurrent direct, un site non francophone ou abandonné : pertinent = false.\n\n"
            f"Pages de JamHit :\n{pages}\n\n"
            "Choisis la démarche (action) : « inscription » (annuaire avec formulaire pour proposer un site), « email » (demande de lien au responsable), "
            "« article » (proposer un article ou un retour d'expérience à la rédaction), « forum » (forum ou communauté : participer soi-même, aucune "
            "publicité), « partenariat ».\n"
            "Rédige en français, aucune exagération, aucun superlatif, sans promesse : « descr_courte » (150 à 200 caractères) et « descr_longue » "
            "(500 à 900 caractères) pour présenter JamHit dans CET annuaire ou CE site ; « categorie » = la catégorie du site où JamHit irait (son "
            "intitulé exact si tu le vois, sinon une proposition) ; 4 à 8 « mots_cles ».\n"
            "« message » : pour email, article, partenariat ou inscription, un e-mail court (8 à 12 lignes), poli, sincère, signé « Yann — Fondateur de JamHit.fr », "
            "qui cite la page visitée par son titre, propose la page de JamHit choisie (adresse complète https://jamhit.fr…) et explique en quoi elle "
            "servirait leurs lecteurs, commence par « Bonjour, », pas de prénom inventé, pas de lien de désinscription (ajouté ensuite). "
            "Pour forum : une idée de contribution utile (sujet de tutoriel ou réponse type, 6 à 10 lignes) qui aide d'abord les musiciens, aucune "
            "formule publicitaire.\n"
            "Réponds seulement en JSON : {\"pertinent\": true|false, \"pertinence\": 0-10, \"francais\": true|false, "
            "\"type\": \"annuaire|plateforme|ressources|ecole|association|blog|comparatif|forum|autre\", \"action\": \"inscription|email|article|forum|partenariat\", "
            "\"raison\": \"une phrase\", \"page_jamhit\": \"chemin choisi dans la liste\", \"categorie\": \"…\", \"descr_courte\": \"…\", "
            "\"descr_longue\": \"…\", \"mots_cles\": [\"…\"], \"objet\": \"objet de l'e-mail, 90 caractères au plus\", \"message\": \"…\"}\n\n"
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

A_RE = re.compile(r'<a\b([^>]*)>(.*?)</a>', re.S | re.I)
HREF_RE = re.compile(r'href\s*=\s*["\']([^"\']+)["\']', re.I)
REL_RE = re.compile(r'rel\s*=\s*["\']([^"\']*)["\']', re.I)
def anchors(page):
    """[(adresse, rel, texte)] des liens de la page."""
    out = []
    for attrs, inner in A_RE.findall(page or ''):
        m = HREF_RE.search(attrs)
        if m: out.append((_h.unescape(m.group(1)).strip(), (REL_RE.search(attrs).group(1) if REL_RE.search(attrs) else '').lower(),
                          re.sub(r'\s+', ' ', _h.unescape(S.TAG_RE.sub(' ', inner))).strip()))
    return out
def nofollow(rel): return any(w in rel.split() for w in ('nofollow', 'ugc', 'sponsored'))

def link_info(page):
    """Lien vers jamhit.fr dans la page : (présent, 'dofollow' | 'nofollow' | '', ancre)."""
    for href, rel, txt in anchors(page):
        if re.match(r'(https?:)?//([a-z0-9-]+\.)*jamhit\.fr(/|$|\?|#)', href, re.I):
            return True, 'nofollow' if nofollow(rel) else 'dofollow', txt[:250]
    return bool(re.search(r'(?<![a-z0-9.-])(www\.)?jamhit\.fr\b', page or '', re.I)), '', ''   # cité sans lien cliquable

FORM_RE = re.compile(r'(ajout|propos|inscri|soumet|soumission|r[eé]f[eé]renc|submit|add[-_ ]?(site|link|url|listing)|nouveau[-_ ]site|suggest)', re.I)
def find_form(page, base):
    """Page du formulaire d'inscription d'un annuaire : la page elle-même si elle en contient un (champ adresse de site),
    sinon le premier lien « ajouter / proposer / inscrire un site » du même site ; '' si rien."""
    for f in re.findall(r'<form\b.*?</form>', page or '', re.S | re.I):
        if re.search(r'<input[^>]+(type\s*=\s*["\']url|name\s*=\s*["\'][^"\']*(url|site|web|lien))', f, re.I): return base
    host = urllib.parse.urlsplit(base).hostname or ''
    for href, rel, txt in anchors(page):
        u = urllib.parse.urljoin(base, href)
        if urllib.parse.urlsplit(u).hostname != host or not u.startswith('http'): continue
        if FORM_RE.search(txt) and re.search(r'site|lien|annuaire|ressource|r[eé]f[eé]renc', txt + ' ' + href, re.I): return u.split('#')[0]
        if re.search(r'(submit|ajouter|proposer|inscri)[-_]?(site|lien|url)', href, re.I): return u.split('#')[0]
    return ''

def score(page, url, verdict, action, email, form_url):
    """Score SEO estimé sur 100 et détail : estimation maison pour trier, pas une mesure d'autorité."""
    v = verdict if isinstance(verdict, dict) else {}
    try: pert = max(0, min(10, float(v.get('pertinence', 5))))
    except (TypeError, ValueError): pert = 5
    host = urllib.parse.urlsplit(url).hostname or ''
    ext = [(h, rel) for h, rel, _ in anchors(page) if h.startswith('http') and (urllib.parse.urlsplit(h).hostname or '') not in ('', host)]
    follow = sum(1 for _, rel in ext if not nofollow(rel))
    lang = re.search(r'<html[^>]*\blang\s*=\s*["\']?fr', page or '', re.I) or v.get('francais') is True
    noindex = re.search(r'<meta[^>]+name\s*=\s*["\']robots["\'][^>]*noindex|<meta[^>]+noindex[^>]+name\s*=\s*["\']robots', page or '', re.I)
    d = {'theme': round(pert * 3), 'langue': 10 if lang else 0, 'indexable': 0 if noindex else 15,
         'liens': 15 if 3 <= len(ext) <= 150 else (8 if ext else 0),
         'dofollow': (15 if follow * 2 >= len(ext) else 7) if ext and follow else 0, 'https': 5 if url.startswith('https://') else 0,
         'faisable': 10 if (action == 'inscription' and form_url) or (action in ('email', 'article', 'partenariat') and email) or action == 'forum' else 3}
    return min(100, sum(d.values())), d

def candidate(url, title, verdict, emails, linked=False, page='', hint=None):
    """Fiche pour l'import, ou None si la page n'est pas retenue (un site ajouté à la main l'est toujours)."""
    if linked:
        ok, fol, anc = link_info(page)
        return {'url': url, 'title': title[:250], 'kind': 'autre', 'linked': True, 'follow': fol, 'anchor': anc}
    v = verdict if isinstance(verdict, dict) else {}
    if v.get('pertinent') is not True and not hint: return None
    action = str(v.get('action') or (hint or {}).get('action') or 'email')
    if action not in ('inscription', 'email', 'article', 'forum', 'partenariat'): action = 'email'
    target = str(v.get('page_jamhit') or '/').strip()
    if target not in PAGES: target = '/'
    body = str(v.get('message') or '').strip()
    if not hint and action != 'forum' and len(body) < 80: return None
    email, epage = best_email(emails)
    form = find_form(page, url) if action == 'inscription' else ''
    sc, sd = score(page, url, v, action, email, form)
    kw = v.get('mots_cles') if isinstance(v.get('mots_cles'), list) else []
    why = str(v.get('raison') or '')[:600]
    if hint and v.get('pertinent') is not True: why = ('Gemini le juge peu pertinent : ' + why) if why else 'Gemini n\'a pas pu juger ce site.'
    return {'url': url, 'title': title[:250], 'kind': str(v.get('type') or (hint or {}).get('kind') or 'autre'), 'action': action, 'angle': why,
            'target': target, 'email': email, 'epage': epage, 'form_url': form, 'category': str(v.get('categorie') or '')[:200],
            'descr_short': str(v.get('descr_courte') or '')[:300], 'descr_long': str(v.get('descr_longue') or '')[:2000],
            'keywords': [str(k)[:60] for k in kw[:8]], 'score': sc, 'score_d': sd,
            'subject': str(v.get('objet') or '')[:250] or 'Une ressource gratuite pour vos lecteurs musiciens', 'body': body[:4000]}

def visit(url, dom, title_hint='', hint=None):
    """Visite d'une page et analyse : fiche pour l'import, ou None."""
    page, final = fetch_or_parent(url)
    if not page: return None
    text = page_text(page)
    if len(text) < 400 and not hint: return None
    m = TITLE_RE.search(page); title = re.sub(r'\s+', ' ', _h.unescape(m.group(1))).strip() if m else (title_hint or dom)
    if link_info(page)[0]: return candidate(final, title, None, [], linked=True, page=page)   # déjà cité : rien à demander
    verdict = S.json_in(S.gemini(judge_prompt(final, title, text, hint)))
    if not (isinstance(verdict, dict) and verdict.get('pertinent') is True) and not hint: return None
    p = urllib.parse.urlsplit(final)
    # adresse publiée : la page elle-même et ses pages « contact / mentions », sinon l'accueil du site
    emails = L.check_site({'id': dom, 'website': final}).get('emails') or []
    if not emails: emails = L.check_site({'id': dom, 'website': f'{p.scheme}://{p.netloc}/'}).get('emails') or []
    return candidate(final, title, verdict, emails, page=page, hint=hint)

def run_queue(end):
    """Pistes et sites ajoutés dans l'administration (« À analyser »)."""
    try: L.api('add', {'sites': SEEDS})
    except Exception as e: print(f'pistes : envoi impossible ({e})', flush=True)
    sites = L.api('queue').get('sites') or []
    if sites: print(f'{len(sites)} sites à analyser', flush=True)
    for s_ in sites:
        if time.time() > end: break
        err = 'page illisible'
        try: r = visit(s_['url'], s_['domain'], hint={'action': s_.get('action'), 'note': s_.get('note'), 'kind': s_.get('kind')})
        except Exception as e: r = None; err = str(e)[:200]
        if r: row = {'action': s_.get('action'), **r, 'queued': True, 'domain': s_['domain']}
        else: row = {'url': s_['url'], 'domain': s_['domain'], 'queued': True, 'failed': True, 'err': f"Site injoignable par l'agent ({err}) : vérifiez l'adresse, puis « Analyser de nouveau »."}
        L.api('import', {'pages': [row]})
        print(f"  {s_['domain']} : " + ('analysé, score ' + str(row.get('score')) if not row.get('failed') else row['err']), flush=True)
        time.sleep(1)

def run(minutes=20):
    if not S.GEMINI_KEY: print('::warning::GEMINI_API_KEY absente : agent des liens désactivé.'); return
    end = time.time() + minutes * 60
    run_queue(end)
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
                r = visit(url, dom, str(c.get('titre') or ''))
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
    """Demandes envoyées ou soumises depuis 3 semaines, liens en place : lien vers jamhit.fr présent, suivi ou non, disparu ?
    La page du lien indiquée par l'administrateur (fiche de l'annuaire) d'abord, sinon la page contactée."""
    pages = L.api('recheck').get('pages') or []; res = []
    for p in pages:
        r = {'domain': p['domain'], 'linked': False}
        for u in dict.fromkeys([x for x in (p.get('link_url'), p['url']) if x]):
            try: html, final = L.fetch_page(u)
            except Exception: continue
            ok, fol, anc = link_info(html)
            if ok: r = {'domain': p['domain'], 'linked': True, 'follow': fol, 'anchor': anc, 'page': final}; break
            time.sleep(1)
        res.append(r); time.sleep(1)
    if res: print('Pages revues :', len(res), '· liens trouvés :', L.api('checked', {'results': res}).get('linked'), flush=True)

if __name__ == '__main__':
    if not L.TOKEN: sys.exit('JAMHIT_TOKEN manquant')
    args = sys.argv[1:]
    if '--recheck' in args: recheck()
    else: run(float(args[args.index('--minutes') + 1]) if '--minutes' in args else 20)
