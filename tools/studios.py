#!/usr/bin/env python3
"""Agent des lieux de répétition (26/11/2026, demande de l'utilisateur) : trouve les studios et locaux de répétition de
France et en extrait lui-même les informations, pour l'annuaire JamHit (lancé par .github/workflows/lieux.yml, mode
« studios » ; non mis en ligne).

    python3 tools/studios.py [--minutes 40] [--villes Nantes,Lyon]

1. Découverte, zone par zone (VILLES : préfectures et grandes villes ; arrondissements de Paris, Lyon, Marseille ; départements ;
   villes moyennes), deux recherches par zone (studios privés, puis lieux associatifs et publics) : depuis le 12/12/2026,
   **recherche Brave** (une requête par zone, brave.py ; avant : recherche Google intégrée à Gemini, trop chère). Annuaires,
   réseaux sociaux et presse écartés ; sites déjà lus gardés sur le serveur (studios:seen) et jamais relus avant un nouveau tour.
2. Extraction, studio par studio : visite polie du site du studio lui-même (robots.txt respecté, accueil + 3 pages
   « contact / tarifs / salles / accès » du même site, une page par seconde), puis lecture du texte par Gemini → nom,
   adresse, code postal, ville, téléphone, tarif, salles, courte description (modèle « lite », sans recherche). Écarté si ce n'est
   pas un lieu de répétition. Plafond du jour commun à tous les agents (brave.Budget) : au plafond, arrêt jusqu'au lendemain.
3. Envoi au serveur (api/venues.php import, type « repetition », source « web », identifiant s<crc32 du domaine>) :
   fusion avec la fiche OpenStreetMap ou FEDELIMA du même lieu (même site ou même nom dans le département). Les adresses
   e-mail sont relevées ensuite par la visite nocturne habituelle (tools/lieux.py emails).
Rien n'est écrit dans le dépôt. Clés BRAVE_API_KEY et GEMINI_API_KEY (secrets GitHub), jeton JAMHIT_TOKEN (cron_token)."""
import json, os, re, sys, time, urllib.parse, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lieux as L

import brave as B
GEMINI_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
MODEL = os.environ.get('GEMINI_MODEL', '').strip() or 'gemini-flash-latest'
# 12/12/2026 (coûts) : extraction par un modèle « lite », jamais de recherche Google intégrée (remplacée par Brave Search, voir brave.py)
LITE = os.environ.get('GEMINI_LITE_MODEL', '').strip() or 'gemini-flash-lite-latest'
GEN = 'https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={k}'
# 23/12/2026 : Claude (API d'Anthropic) d'abord, Gemini en secours (crédit épuisé, clé refusée, panne)
CLAUDE_KEY = os.environ.get('ANTHROPIC_API_KEY', '').strip()
CLAUDE_FAST = os.environ.get('CLAUDE_FAST_MODEL', '').strip() or 'claude-haiku-5-5'   # extraction (« lite »)
CLAUDE_MODEL = os.environ.get('CLAUDE_MODEL', '').strip() or 'claude-sonnet-5-6'      # messages à relire
CLAUDE_URL = os.environ.get('CLAUDE_ENDPOINT', '').strip() or 'https://api.anthropic.com/v1/messages'
AI_KEY = CLAUDE_KEY or GEMINI_KEY   # au moins une IA disponible
_claude_off = ''                    # raison de l'arrêt de Claude pour ce passage (crédit, clé) : Gemini seul ensuite

class ClaudeDown(Exception):
    pass

def claude(prompt, lite=True, tries=3):
    """Appel de Claude sans recherche web (texte). Crédit épuisé ou clé refusée : ClaudeDown (on passe à Gemini)."""
    global _claude_off
    model = CLAUDE_FAST if lite else CLAUDE_MODEL
    body = {'model': model, 'max_tokens': 16000, 'output_config': {'effort': 'low'},
            'messages': [{'role': 'user', 'content': prompt}]}
    hdr = {'Content-Type': 'application/json', 'x-api-key': CLAUDE_KEY, 'anthropic-version': '2026-10-21'}
    if not lite:   # refus des filtres de sécurité : le service relance lui-même sur un autre modèle
        body['fallbacks'] = 'default'; hdr['anthropic-beta'] = 'server-side-fallback-2026-07-01'
    for t in range(tries):
        try:
            raw, _, _, _ = L.http(CLAUDE_URL, json.dumps(body).encode(), 120, hdr)
            j = json.loads(raw)
            txt = ''.join(c.get('text', '') for c in j.get('content') or [] if c.get('type') == 'text')
            if j.get('stop_reason') == 'refusal' or not txt.strip():
                raise ClaudeDown(f"réponse vide ou refusée ({j.get('stop_reason')})")
            return txt
        except ClaudeDown:
            raise
        except Exception as e:
            msg = str(e)
            try: msg += ' ' + e.read().decode('utf-8', 'replace')[:300]   # corps de l'erreur HTTP (message d'Anthropic)
            except Exception: pass
            if re.search(r'credit|billing|40[123]\b', msg, re.I):
                _claude_off = msg[:160]; raise ClaudeDown(msg[:160])
            if t == tries - 1: raise ClaudeDown(msg[:160])
            print(f'  Claude : {msg[:120]}, nouvel essai', flush=True); time.sleep(10 * (t + 1))


# Préfectures et grandes villes (une recherche par ville ; l'état serveur « studios:done » évite de refaire les mêmes)
VILLES = [v.replace('_', ' ') for v in ('Paris Marseille Lyon Toulouse Nice Nantes Montpellier Strasbourg Bordeaux Lille Rennes Reims Toulon Saint-Étienne Le_Havre Grenoble Dijon Angers '
          'Nîmes Villeurbanne Clermont-Ferrand Le_Mans Aix-en-Provence Brest Tours Amiens Limoges Annecy Perpignan Boulogne-Billancourt Metz Besançon Orléans '
          'Rouen Mulhouse Caen Nancy Argenteuil Montreuil Saint-Denis Roubaix Tourcoing Avignon Nanterre Créteil Poitiers Versailles Pau Colmar La_Rochelle '
          'Calais Cannes Antibes Béziers Saint-Nazaire Bourges Quimper Valence Troyes Chambéry Niort Lorient Vannes Saint-Brieuc Saint-Malo Laval Cholet '
          'La_Roche-sur-Yon Angoulême Bayonne Tarbes Albi Agen Montauban Périgueux Brive-la-Gaillarde Châteauroux Blois Chartres Évreux Cherbourg-en-Cotentin '
          'Alençon Saint-Lô Beauvais Arras Dunkerque Valenciennes Douai Charleville-Mézières Châlons-en-Champagne Épinal Belfort Mâcon Chalon-sur-Saône '
          'Auxerre Nevers Moulins Vichy Aurillac Le_Puy-en-Velay Rodez Cahors Montluçon Gap Digne-les-Bains Ajaccio Bastia Carcassonne Foix Auch Mont-de-Marsan '
          'Guéret Tulle Saint-Quentin Laon Soissons Melun Évry-Courcouronnes Cergy Pontoise Bobigny Mantes-la-Jolie Lens Bourg-en-Bresse Privas Lons-le-Saunier '
          'Vesoul Chaumont Bar-le-Duc Thionville Haguenau Annemasse Thonon-les-Bains Sète Narbonne Arles Fréjus Hyères Draguignan Pointe-à-Pitre Fort-de-France '
          'Cayenne Saint-Denis-de-la-Réunion Mamoudzou').split()]

def gemini(prompt, lite=True, tries=3):
    """Appel de Gemini SANS recherche web (réponse en texte), compté dans le plafond du jour (brave.Budget) ; modèle « lite »
    par défaut. Crédits épuisés (402) : B.Stop (l'agent s'arrête) ; quota ou serveur occupé : nouvel essai."""
    if not (CLAUDE_KEY or GEMINI_KEY): raise B.Stop('ni ANTHROPIC_API_KEY ni GEMINI_API_KEY')
    B.budget().take('ai')
    if CLAUDE_KEY and not _claude_off:
        try: return claude(prompt, lite)
        except ClaudeDown as e:
            if not GEMINI_KEY: raise B.Stop(f'Claude indisponible ({e})')
            print(f'  Claude indisponible ({str(e)[:100]}) : Gemini en secours', flush=True)
    if not GEMINI_KEY: raise B.Stop(f'Claude arrêté pour ce passage ({_claude_off[:100]})')
    body = {'contents': [{'parts': [{'text': prompt}]}], 'generationConfig': {'temperature': 0.1}}
    model = LITE if lite else MODEL
    for t in range(tries):
        try:
            raw, _, _, _ = L.http(GEN.format(m=model, k=urllib.parse.quote(GEMINI_KEY)), json.dumps(body).encode(), 120, {'Content-Type': 'application/json'})
            j = json.loads(raw)
            return ''.join(p.get('text', '') for p in (j.get('candidates') or [{}])[0].get('content', {}).get('parts', []) if not p.get('thought'))
        except Exception as e:
            if '402' in str(e): raise B.Stop(f'crédits Gemini épuisés ({str(e)[:80]})')
            if '404' in str(e) and model == LITE and LITE != MODEL: model = MODEL; continue   # modèle lite inconnu : modèle habituel
            if t == tries - 1: raise
            print(f'  Gemini : {str(e)[:120]}, nouvel essai', flush=True); time.sleep(20 * (t + 1))

def json_in(text):
    """Premier bloc JSON (objet ou liste) d'une réponse de Gemini, ou None."""
    m = re.search(r'```(?:json)?\s*([\[{].*?[\]}])\s*```', text or '', re.S) or re.search(r'([\[{].*[\]}])', text or '', re.S)
    if not m: return None
    try: return json.loads(m.group(1))
    except ValueError: return None

# Départements (une recherche par département en plus des villes : petites villes et communes rurales)
DEPT_NOMS = {'01': 'Ain', '02': 'Aisne', '03': 'Allier', '04': 'Alpes-de-Haute-Provence', '05': 'Hautes-Alpes', '06': 'Alpes-Maritimes', '07': 'Ardèche',
    '08': 'Ardennes', '09': 'Ariège', '10': 'Aube', '11': 'Aude', '12': 'Aveyron', '13': 'Bouches-du-Rhône', '14': 'Calvados', '15': 'Cantal', '16': 'Charente',
    '17': 'Charente-Maritime', '18': 'Cher', '19': 'Corrèze', '2A': 'Corse-du-Sud', '2B': 'Haute-Corse', '21': "Côte-d'Or", '22': "Côtes-d'Armor", '23': 'Creuse',
    '24': 'Dordogne', '25': 'Doubs', '26': 'Drôme', '27': 'Eure', '28': 'Eure-et-Loir', '29': 'Finistère', '30': 'Gard', '31': 'Haute-Garonne', '32': 'Gers',
    '33': 'Gironde', '34': 'Hérault', '35': 'Ille-et-Vilaine', '36': 'Indre', '37': 'Indre-et-Loire', '38': 'Isère', '39': 'Jura', '40': 'Landes', '41': 'Loir-et-Cher',
    '42': 'Loire', '43': 'Haute-Loire', '44': 'Loire-Atlantique', '45': 'Loiret', '46': 'Lot', '47': 'Lot-et-Garonne', '48': 'Lozère', '49': 'Maine-et-Loire',
    '50': 'Manche', '51': 'Marne', '52': 'Haute-Marne', '53': 'Mayenne', '54': 'Meurthe-et-Moselle', '55': 'Meuse', '56': 'Morbihan', '57': 'Moselle', '58': 'Nièvre',
    '59': 'Nord', '60': 'Oise', '61': 'Orne', '62': 'Pas-de-Calais', '63': 'Puy-de-Dôme', '64': 'Pyrénées-Atlantiques', '65': 'Hautes-Pyrénées',
    '66': 'Pyrénées-Orientales', '67': 'Bas-Rhin', '68': 'Haut-Rhin', '69': 'Rhône', '70': 'Haute-Saône', '71': 'Saône-et-Loire', '72': 'Sarthe', '73': 'Savoie',
    '74': 'Haute-Savoie', '75': 'Paris', '76': 'Seine-Maritime', '77': 'Seine-et-Marne', '78': 'Yvelines', '79': 'Deux-Sèvres', '80': 'Somme', '81': 'Tarn',
    '82': 'Tarn-et-Garonne', '83': 'Var', '84': 'Vaucluse', '85': 'Vendée', '86': 'Vienne', '87': 'Haute-Vienne', '88': 'Vosges', '89': 'Yonne',
    '90': 'Territoire de Belfort', '91': 'Essonne', '92': 'Hauts-de-Seine', '93': 'Seine-Saint-Denis', '94': 'Val-de-Marne', '95': "Val-d'Oise",
    '971': 'Guadeloupe', '972': 'Martinique', '973': 'Guyane', '974': 'La Réunion', '976': 'Mayotte'}
# Villes moyennes (09/12/2026, « augmente le nombre de lieux, priorité aux studios ») : une seule recherche combinée chacune
VILLES_MOYENNES = [v.replace('_', ' ') for v in ("Saint-Maur-des-Fossés Aubervilliers Asnières-sur-Seine Colombes Vitry-sur-Seine Courbevoie Rueil-Malmaison Champigny-sur-Marne "
    "Aulnay-sous-Bois Ivry-sur-Seine Levallois-Perret Issy-les-Moulineaux Noisy-le-Grand Antony Clichy Sarcelles Villejuif Massy Corbeil-Essonnes "
    "Sartrouville Saint-Germain-en-Laye Poissy Meaux Chelles Pontault-Combault Pessac Mérignac Talence Bègles Vénissieux Vaulx-en-Velin Bron "
    "Saint-Priest Caluire-et-Cuire Martigues Aubagne La_Seyne-sur-Mer Salon-de-Provence Istres Grasse Cagnes-sur-Mer Menton Saint-Herblain Rezé "
    "Villeneuve-d'Ascq Wattrelos Maubeuge Cambrai Boulogne-sur-Mer Compiègne Creil Anglet Biarritz Blagnac Colomiers Castres Alès Vienne "
    "Villefranche-sur-Saône Romans-sur-Isère Montélimar Échirolles Saint-Martin-d'Hères Voiron Aix-les-Bains Roanne Vierzon Dreux Châtellerault "
    "Saintes Rochefort Cognac Bergerac Villeneuve-sur-Lot Dax Lannion Morlaix Concarneau Fougères Vitré Saint-Dié-des-Vosges Lunéville Sarreguemines "
    "Forbach Sélestat Schiltigheim Montbéliard Dole Pontarlier Sens Le_Creusot Beaune Dieppe Elbeuf Vernon Lisieux Bayeux Granville Abbeville "
    "Liévin Béthune Armentières Saint-Omer Épernay Sedan Saint-Dizier Manosque Orange Carpentras Cavaillon Lourdes Millau Figeac Thiers Riom "
    "Issoire Saumur Sablé-sur-Sarthe Les_Sables-d'Olonne Challans Ancenis Redon Pontivy Auray Quimperlé Landerneau Dinan Lamballe "
    "Hénin-Beaumont Haguenau Saint-Louis Guebwiller Épinay-sur-Seine Bondy Le_Blanc-Mesnil Rosny-sous-Bois Gennevilliers Nogent-sur-Marne "
    "Saint-Ouen-sur-Seine Pantin Bagnolet Fontenay-sous-Bois Vincennes Montrouge Malakoff Saint-Quentin-en-Yvelines Évry Les_Mureaux "
    "Saint-Paul Saint-Pierre Le_Tampon Le_Lamentin Les_Abymes Kourou").split()]
# Grandes villes découpées : une recherche par groupe d'arrondissements (beaucoup de studios, une seule liste n'en donne que quelques-uns)
ARRONDISSEMENTS = (['Paris %s' % a for a in ('1er 2e 3e 4e', '5e 6e 7e', '8e 9e 10e', '11e 12e', '13e 14e', '15e 16e', '17e 18e', '19e 20e')]
                   + ['Lyon %s' % a for a in ('1er 2e 3e 4e', '5e 6e 7e', '8e 9e')] + ['Marseille %s' % a for a in ('1er à 7e', '8e à 12e', '13e à 16e')])
# Deux recherches par zone (02/12/2026 : une seule donnait 1 à 6 résultats) : studios privés, puis lieux associatifs et publics
VARIANTES = {
    'prive': "les studios de répétition privés (location de salles équipées à l'heure ou au mois, studios d'enregistrement qui louent aussi des salles de répétition, locaux de répétition au mois, box de répétition)",
    'tout': "les studios et locaux de répétition pour groupes de musique, privés comme associatifs ou publics (studios à l'heure, locaux au mois, MJC, centres culturels, SMAC, associations)",
    'public': "les lieux associatifs ou publics qui proposent des salles ou locaux de répétition aux groupes de musique (MJC, maisons de quartier, centres culturels, salles de musiques actuelles / SMAC, associations de musiciens, studios municipaux, conservatoires ou écoles de musique qui louent des studios)",
}
def zones():
    """Toutes les zones de recherche : villes, arrondissements des 3 grandes villes, départements."""
    return [('v', v) for v in VILLES] + [('a', a) for a in ARRONDISSEMENTS] + [('d', c) for c in DEPT_NOMS] + [('c', c) for c in VILLES_MOYENNES]
def variants(kind):
    """Recherches par zone : deux (privé, public) pour les villes, arrondissements et départements ; une combinée pour les villes moyennes."""
    return ('tout',) if kind == 'c' else ('prive', 'public')
def zone_label(kind, z):
    if kind == 'd': return f"dans le département {DEPT_NOMS[z]} ({z}), surtout hors des grandes villes"
    if kind == 'a': return f"à {z} (arrondissements)"
    return f"à {z} et dans ses environs immédiats"

# Recherche Brave (12/12/2026) : une requête par zone et variante, mots simples (la recherche n'est plus confiée à Gemini)
QUERY = {'prive': 'studio de répétition musique {z}', 'public': 'salle de répétition musique MJC association {z}', 'tout': 'studio local de répétition musique {z}'}
def zone_query(kind, z):
    if kind == 'd': return DEPT_NOMS[z]
    return z
REP_RE = re.compile(r'r[ée]p[ée]t|studio|local|locaux|\bbox\b|salle', re.I)
def brave_cands(kind, z, var, limit=12):
    """Résultats Brave d'une zone → candidats {nom, ville, site} (annuaires, réseaux sociaux et pages sans rapport écartés)."""
    out = []
    for r in B.search(QUERY.get(var, QUERY['tout']).format(z=zone_query(kind, z)), 20):
        if not REP_RE.search(r['title'] + ' ' + r['description']): continue
        out.append({'nom': re.split(r'\s[|–—-]\s', r['title'])[0].strip()[:160], 'ville': '' if kind == 'd' else z, 'site': r['url']})
        if len(out) >= limit: break
    return out

def extract_prompt(name, text):
    return ("Voici le texte du site web d'un lieu de musique (« " + name + " »). Réponds uniquement par un objet JSON :\n"
            "{\"est_lieu_de_repetition\": true/false (le lieu loue ou propose des salles de répétition pour groupes de musique),"
            " \"nom\": \"…\", \"adresse\": \"numéro et rue\", \"code_postal\": \"5 chiffres\", \"ville\": \"…\", \"telephone\": \"…\","
            " \"tarif\": \"ex. 15 € / heure, ou vide\", \"salles\": nombre de salles ou 0, \"description\": \"une phrase factuelle, 160 caractères au plus\"}\n"
            "N'invente aucune information absente du texte (laisse vide).\n\nTexte :\n" + text[:12000])

SITE_RE = re.compile(r'https?://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(/\S*)?')   # adresse de site plausible (remplacée par les tests)
TAG_RE = re.compile(r'<(script|style|noscript)\b.*?</\1>|<[^>]+>', re.S | re.I)
PAGES = re.compile(r'contact|tarif|prix|salle|studio|r[ée]p[ée]t|acc[eè]s|infos?-?pratiques|mentions', re.I)
def site_text(url):
    """Texte de l'accueil + 3 pages utiles du même site (robots.txt respecté), ou ('', url) si illisible."""
    page, final = L.fetch_page(url)
    if not page: return '', final
    texts = [TAG_RE.sub(' ', page)]; links = []
    for href, label in L.LINK_RE.findall(page):
        u = urllib.parse.urljoin(final, href.strip())
        if u.startswith('http') and L.same_site(u, final) and (PAGES.search(href) or PAGES.search(re.sub('<[^>]+>', '', label))) and u not in links and u != final: links.append(u)
    for u in links[:3]:
        try: time.sleep(1); p, _ = L.fetch_page(u); texts.append(TAG_RE.sub(' ', p))
        except Exception: pass
    import html as _h
    return re.sub(r'\s+', ' ', _h.unescape(' '.join(texts))).strip(), final

def studio_of(info, cand, site):
    """Réponse de Gemini → fiche pour l'import (ou None si ce n'est pas un lieu de répétition ou sans commune)."""
    if not isinstance(info, dict) or info.get('est_lieu_de_repetition') is not True: return None
    zipc = re.sub(r'\D', '', str(info.get('code_postal') or ''))[:5]
    city = str(info.get('ville') or cand.get('ville') or '').strip()[:80]
    if len(zipc) != 5: return None   # code postal indispensable : département, position sur la carte
    name = str(info.get('nom') or cand.get('nom') or '').strip()[:160]
    if len(name) < 2: return None
    host = (urllib.parse.urlsplit(site).hostname or '').removeprefix('www.')
    bits = [str(info.get('tarif') or '').strip()[:80]]
    try: n = int(info.get('salles') or 0)
    except (TypeError, ValueError): n = 0
    if n > 0: bits.append(f"{n} salle{'s' if n > 1 else ''} de répétition")
    desc = str(info.get('description') or '').strip()[:160]
    if desc: bits.append(desc)
    if host and SHARED_HOST.search(host): host = ''   # site partagé par plusieurs lieux : identifiant d'après le nom
    return {'id': 's' + str(zlib.crc32((host or (name + '|' + (zipc if not host else city)).lower()).encode())), 'kind': 'repetition', 'name': name,
            'street': str(info.get('adresse') or '').strip()[:160], 'zip': zipc, 'city': city, 'dept': '',
            'lat': 0, 'lon': 0, 'website': site, 'phone': str(info.get('telephone') or '').strip()[:40], 'src': 'web', 'info': ' · '.join(b for b in bits if b)[:400]}

SHARED_HOST = re.compile(r'(^|[.-])(ville|mairie|agglo|metropole|metropolis|communaute|cc-|paris|lyon|marseille|gouv|wixsite|jimdo|over-blog|blogspot|wordpress|free|orange)[.-]')
BAD_HOST = re.compile(r'(studiomap|audiofanzine|facebook|instagram|google|pagesjaunes|yelp|tripadvisor|quickstudio|linktr|wix\.com/?$|youtube|tiktok|leboncoin|wikipedia|'
                      r'linkedin|pappers|societe|annuaire|118712|118000|mappy|waze|petitfute|hellowork|indeed|ouest-france|lefigaro|actu|francebleu)\.')
# Réseaux sociaux (10/12/2026, choix de l'utilisateur « pistes ») : la page publique d'un lieu sans site est gardée comme
# lien de sa fiche, jamais lue ni copiée (conditions d'utilisation de Meta) ; la fiche n'est créée qu'après vérification par la recherche.
SOCIAL_HOST = re.compile(r'(^|\.)(facebook\.com|instagram\.com)$')
def social_of(c):
    u = str(c.get('reseau') or '').strip()
    if u and not u.startswith('http'): u = 'https://' + u
    h = urllib.parse.urlsplit(u).netloc.lower().removeprefix('www.').removeprefix('m.')
    return u if SITE_RE.fullmatch(u) and SOCIAL_HOST.search(h) and len(u) <= 255 else ''
WORKERS = 6   # sites visités en même temps (09/12/2026 : un par un, une nuit ne couvrait que 3 à 5 zones)

def candidate(c):
    """Candidat de la recherche nettoyé : (site ou '', hôte, code postal, rue)."""
    site = str(c.get('site') or '').strip()
    if site and not site.startswith('http'): site = 'https://' + site
    if not SITE_RE.fullmatch(site): site = ''
    host = urllib.parse.urlsplit(site).netloc.lower().removeprefix('www.')
    if host and BAD_HOST.search(host):
        if SOCIAL_HOST.search(host) and not c.get('reseau'): c['reseau'] = site   # page Facebook / Instagram donnée comme site : gardée comme lien
        site, host = '', ''
    return site, host, re.sub(r'\D', '', str(c.get('code_postal') or ''))[:5], str(c.get('adresse') or '').strip()

def visit(c, site, host):
    """Un candidat avec site : fiche extraite du site (dict), 'skip' (pas un lieu de répétition), ou None (site illisible)."""
    try:
        text, final = site_text(site)
        if len(text) < 200: return None
        info = json_in(gemini(extract_prompt(c.get('nom') or host, text)))
    except B.Stop: raise
    except Exception as e:
        print(f'  {host} : {str(e)[:100]}', flush=True); return None
    return studio_of(info, c, final if final.startswith('http') else site) or 'skip'

def run(minutes=40, villes=None):
    if not B.KEY: print('::warning::BRAVE_API_KEY absente : agent des studios arrêté (ajoutez le secret dans jamhit-collecte).'); return
    if not (CLAUDE_KEY or GEMINI_KEY): print('::warning::ni ANTHROPIC_API_KEY ni GEMINI_API_KEY : agent des studios désactivé.'); return
    from concurrent.futures import ThreadPoolExecutor
    end = time.time() + minutes * 60
    state = L.api('kv-get', extra='&key=studios:done') if villes is None else {}
    done = set((state or {}).get('value') or []) if villes is None else set()
    # sites déjà lus lors des passages précédents (empreintes des noms d'hôte) : jamais relus avant un nouveau tour
    seen = set((L.api('kv-get', extra='&key=studios:seen') or {}).get('value') or []) if villes is None else set()
    tasks = [(k, z, var) for k, z in (zones() if villes is None else [('v', v) for v in villes]) for var in variants(k)]
    key = lambda k, z, var: f'{k}|{z}|{var}'
    todo = [t for t in tasks if key(*t) not in done and not (t[0] == 'v' and t[2] == 'prive' and t[1] in done)]
    if not todo:   # toutes les zones vues : nouveau tour
        done = set(); seen = set(); todo = tasks
    print(f'{len(todo)} recherches à faire sur {len(tasks)}', flush=True)
    found = kept = 0; stop = ''; batch = []
    pool = ThreadPoolExecutor(WORKERS)
    def save():
        if villes is None:
            L.api('kv-set', {'key': 'studios:done', 'value': sorted(done)})
            L.api('kv-set', {'key': 'studios:seen', 'value': sorted(seen)[-30000:]})
    try:
        for kind, ville, var in todo:
            if time.time() > end: print('Durée atteinte : la suite au prochain passage.', flush=True); break
            label = (DEPT_NOMS.get(ville, ville) if kind == 'd' else ville) + f' ({var})'
            batch = []
            try: cands = brave_cands(kind, ville, var)
            except B.Stop: raise
            except Exception as e: print(f'{label} : recherche impossible ({str(e)[:120]})', flush=True); continue
            with_site = []; batch = []
            for c in cands:
                site, host, _, _ = candidate(c)
                h = zlib.crc32((host + (urllib.parse.urlsplit(site).path if SHARED_HOST.search(host or '') else '')).encode())
                if site and h not in seen: seen.add(h); batch.append(h); with_site.append((c, site, host))
            found += len(with_site)
            results = list(pool.map(lambda t: visit(*t), with_site))
            rows = [r for r in results if isinstance(r, dict)]
            if rows:
                try: L.api('import', {'venues': rows})
                except Exception as e: print(f'{label} : envoi impossible ({e})', flush=True); continue
            kept += len(rows); done.add(key(kind, ville, var))
            print(f'{label} : {len(cands)} résultats, {len(with_site)} sites lus, {len(rows)} lieux de répétition gardés', flush=True)
            save()
    except B.Stop as e:
        seen.difference_update(batch)   # sites de la zone en cours pas analysés : relus au prochain passage
        stop = str(e); print(f'Arrêt : {stop}. Reprise au prochain passage.', flush=True)
    pool.shutdown(wait=True)
    save()
    print(f'Total : {found} sites lus, {kept} lieux de répétition envoyés ; {B.budget().report()}', flush=True)
    print('Base :', json.dumps(L.api('stats'), ensure_ascii=False), flush=True)

if __name__ == '__main__':
    if not L.TOKEN: sys.exit('JAMHIT_TOKEN manquant')
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    run(float(args.get('--minutes', 40)), [v.strip() for v in args['--villes'].split(',')] if args.get('--villes') else None)
