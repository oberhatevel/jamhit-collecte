#!/usr/bin/env python3
"""Agent des lieux de répétition (26/11/2026, demande de l'utilisateur) : trouve les studios et locaux de répétition de
France et en extrait lui-même les informations, pour l'annuaire JamHit (lancé par .github/workflows/lieux.yml, mode
« studios » ; non mis en ligne).

    python3 tools/studios.py [--minutes 40] [--villes Nantes,Lyon]

1. Découverte, zone par zone (VILLES : préfectures et grandes villes ; arrondissements de Paris, Lyon, Marseille ; départements),
   deux recherches par zone (studios privés, puis lieux associatifs et publics) : recherche web de Gemini (Google Search, usage
   prévu par l'API) avec pour pistes les sources indiquées par l'utilisateur (Studiomap, Audiofanzine, réseaux régionaux
   et SMAC, MJC, conservatoires). Résultat : nom, ville et site de chaque studio. Les annuaires ne sont pas aspirés :
   aucune de leurs pages n'est copiée, seuls les studios qu'ils citent sont retrouvés.
2. Extraction, studio par studio : visite polie du site du studio lui-même (robots.txt respecté, accueil + 3 pages
   « contact / tarifs / salles / accès » du même site, une page par seconde), puis lecture du texte par Gemini → nom,
   adresse, code postal, ville, téléphone, tarif, salles, courte description. Écarté si ce n'est pas un lieu de répétition.
3. Envoi au serveur (api/venues.php import, type « repetition », source « web », identifiant s<crc32 du domaine>) :
   fusion avec la fiche OpenStreetMap ou FEDELIMA du même lieu (même site ou même nom dans le département). Les adresses
   e-mail sont relevées ensuite par la visite nocturne habituelle (tools/lieux.py emails).
Rien n'est écrit dans le dépôt. Clé GEMINI_API_KEY (secret GitHub), jeton JAMHIT_TOKEN (cron_token)."""
import json, os, re, sys, time, urllib.parse, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lieux as L

GEMINI_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
MODEL = os.environ.get('GEMINI_MODEL', '').strip() or 'gemini-flash-latest'
GEN = 'https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={k}'

# Préfectures et grandes villes (une recherche par ville ; l'état serveur « studios:done » évite de refaire les mêmes)
VILLES = ('Paris Marseille Lyon Toulouse Nice Nantes Montpellier Strasbourg Bordeaux Lille Rennes Reims Toulon Saint-Étienne Le Havre Grenoble Dijon Angers '
          'Nîmes Villeurbanne Clermont-Ferrand Le Mans Aix-en-Provence Brest Tours Amiens Limoges Annecy Perpignan Boulogne-Billancourt Metz Besançon Orléans '
          'Rouen Mulhouse Caen Nancy Argenteuil Montreuil Saint-Denis Roubaix Tourcoing Avignon Nanterre Créteil Poitiers Versailles Pau Colmar La Rochelle '
          'Calais Cannes Antibes Béziers Saint-Nazaire Bourges Quimper Valence Troyes Chambéry Niort Lorient Vannes Saint-Brieuc Saint-Malo Laval Cholet '
          'La Roche-sur-Yon Angoulême Bayonne Tarbes Albi Agen Montauban Périgueux Brive-la-Gaillarde Châteauroux Blois Chartres Évreux Cherbourg-en-Cotentin '
          'Alençon Saint-Lô Beauvais Arras Dunkerque Valenciennes Douai Charleville-Mézières Châlons-en-Champagne Épinal Belfort Mâcon Chalon-sur-Saône '
          'Auxerre Nevers Moulins Vichy Aurillac Le Puy-en-Velay Rodez Cahors Montluçon Gap Digne-les-Bains Ajaccio Bastia Carcassonne Foix Auch Mont-de-Marsan '
          'Guéret Tulle Saint-Quentin Laon Soissons Melun Évry-Courcouronnes Cergy Pontoise Bobigny Mantes-la-Jolie Lens Bourg-en-Bresse Privas Lons-le-Saunier '
          'Vesoul Chaumont Bar-le-Duc Thionville Haguenau Annemasse Thonon-les-Bains Sète Narbonne Arles Fréjus Hyères Draguignan Pointe-à-Pitre Fort-de-France '
          'Cayenne Saint-Denis-de-la-Réunion Mamoudzou').split()

def gemini(prompt, search=False, tries=3):
    """Appel de Gemini (réponse en texte) ; recherche Google si search=True. Quota ou serveur occupé : nouvel essai."""
    body = {'contents': [{'parts': [{'text': prompt}]}], 'generationConfig': {'temperature': 0.1}}
    if search: body['tools'] = [{'google_search': {}}]
    for t in range(tries):
        try:
            raw, _, _, _ = L.http(GEN.format(m=MODEL, k=urllib.parse.quote(GEMINI_KEY)), json.dumps(body).encode(), 120, {'Content-Type': 'application/json'})
            j = json.loads(raw)
            return ''.join(p.get('text', '') for p in (j.get('candidates') or [{}])[0].get('content', {}).get('parts', []))
        except Exception as e:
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
VILLES_MOYENNES = ("Saint-Maur-des-Fossés Aubervilliers Asnières-sur-Seine Colombes Vitry-sur-Seine Courbevoie Rueil-Malmaison Champigny-sur-Marne "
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
    "Saint-Paul Saint-Pierre Le_Tampon Le_Lamentin Les_Abymes Kourou").replace('_', ' ').split()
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

def discover_prompt(ville, variante='prive', kind='v'):
    return (f"Liste {VARIANTES.get(variante, VARIANTES['prive'])} {zone_label(kind, ville)}, en France. Donne-en le plus possible (jusqu'à 30). "
            "Appuie-toi notamment sur Studiomap, l'annuaire des studios d'Audiofanzine, les réseaux régionaux de musiques actuelles (Fracama, RIF…) "
            "et les sites des lieux eux-mêmes. N'invente rien : seulement des lieux qui existent, encore ouverts. Donne l'adresse du site du lieu lui-même "
            "(pas celle d'un annuaire ni d'un réseau social) ; s'il n'a pas de site, donne l'adresse de sa page publique Facebook ou Instagram dans \"reseau\". "
            "Réponds uniquement par une liste JSON : [{\"nom\": \"…\", \"ville\": \"…\", \"adresse\": \"numéro et rue, ou vide\", "
            "\"code_postal\": \"5 chiffres, ou vide\", \"site\": \"https://… ou vide\", \"reseau\": \"https://… ou vide\"}].")

def verify_prompt(items):
    """Vérification par la recherche des lieux dont le site est illisible ou absent (rien n'est gardé sans page qui le confirme)."""
    return ("Vérifie avec une recherche web chacun de ces lieux de répétition pour groupes de musique en France : existe-t-il, est-il encore ouvert, "
            "propose-t-il bien des salles ou locaux de répétition à des groupes ? Donne son adresse exacte et l'adresse d'une page web qui le confirme "
            "(site du lieu, de la mairie, d'un réseau ou d'un article ; pas un résultat de recherche). N'invente rien : en cas de doute, confirme = false.\n"
            + json.dumps(items, ensure_ascii=False) + "\nRéponds uniquement par une liste JSON, dans le même ordre : [{\"nom\": \"…\", \"confirme\": true/false, "
            "\"adresse\": \"…\", \"code_postal\": \"5 chiffres\", \"ville\": \"…\", \"telephone\": \"… ou vide\", \"source\": \"https://…\"}]")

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
    return {'id': 's' + str(zlib.crc32((host or (name + '|' + city).lower()).encode())), 'kind': 'repetition', 'name': name,
            'street': str(info.get('adresse') or '').strip()[:160], 'zip': zipc, 'city': city, 'dept': '',
            'lat': 0, 'lon': 0, 'website': site, 'phone': str(info.get('telephone') or '').strip()[:40], 'src': 'web', 'info': ' · '.join(b for b in bits if b)[:400]}

BAD_HOST = re.compile(r'(studiomap|audiofanzine|facebook|instagram|google|pagesjaunes|yelp|tripadvisor|quickstudio|linktr|wix\.com/?$)\.')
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
    except Exception as e:
        print(f'  {host} : {str(e)[:100]}', flush=True); return None
    return studio_of(info, c, final if final.startswith('http') else site) or 'skip'

def verified(items, cands):
    """Lieux sans site lisible, confirmés par une recherche (page source exigée) → fiches."""
    if not items: return []
    try: res = json_in(gemini(verify_prompt(items), search=True)) or []
    except Exception as e: print(f'  vérification impossible ({str(e)[:100]})', flush=True); return []
    rows = []
    for v, c in zip(res if isinstance(res, list) else [], cands):
        if not isinstance(v, dict) or v.get('confirme') is not True: continue
        src = str(v.get('source') or '').strip()
        if not SITE_RE.fullmatch(src) or re.search(r'google\.|bing\.|vertexaisearch', src): continue
        r = studio_of({'est_lieu_de_repetition': True, 'nom': v.get('nom') or c.get('nom'), 'adresse': v.get('adresse'), 'code_postal': v.get('code_postal'),
                       'ville': v.get('ville') or c.get('ville'), 'telephone': v.get('telephone'), 'description': ''}, c, candidate(c)[0])
        if r:
            if not r['website']:
                r['id'] = 's' + str(zlib.crc32((r['name'] + '|' + r['zip']).lower().encode()))
                r['website'] = social_of(c)   # page publique du réseau social : lien seulement
            rows.append(r)
    return rows

def run(minutes=40, villes=None):
    if not GEMINI_KEY: print('::warning::GEMINI_API_KEY absente : agent des studios désactivé.'); return
    from concurrent.futures import ThreadPoolExecutor
    end = time.time() + minutes * 60
    state = L.api('kv-get', extra='&key=studios:done') if villes is None else {}
    done = set((state or {}).get('value') or []) if villes is None else set()
    # tâches = zone × variante ; clé « v|Nantes|prive » (ancienne clé « Nantes » = recherche privée de la ville déjà faite)
    tasks = [(k, z, var) for k, z in (zones() if villes is None else [('v', v) for v in villes]) for var in variants(k)]
    key = lambda k, z, var: f'{k}|{z}|{var}'
    todo = [t for t in tasks if key(*t) not in done and not (t[0] == 'v' and t[2] == 'prive' and t[1] in done)]
    if not todo:   # toutes les zones vues : nouveau tour
        done = set(); todo = tasks
    print(f'{len(todo)} recherches à faire sur {len(tasks)}', flush=True)
    seen_hosts = set(); found = kept = checked = 0
    pool = ThreadPoolExecutor(WORKERS)
    for kind, ville, var in todo:
        if time.time() > end: print('Durée atteinte : la suite au prochain passage.', flush=True); break
        label = (DEPT_NOMS.get(ville, ville) if kind == 'd' else ville) + f' ({var})'
        try: cands = json_in(gemini(discover_prompt(ville, var, kind), search=True)) or []
        except Exception as e: print(f'{label} : recherche impossible ({e})', flush=True); continue
        cands = [c for c in (cands if isinstance(cands, list) else []) if isinstance(c, dict) and len(str(c.get('nom') or '').strip()) > 1]
        with_site, without = [], []
        for c in cands:
            site, host, zipc, street = candidate(c)
            if site and host not in seen_hosts: seen_hosts.add(host); with_site.append((c, site, host))
            elif not site and len(zipc) == 5: without.append(c)
        found += len(with_site)
        results = list(pool.map(lambda t: visit(*t), with_site))
        rows = [r for r in results if isinstance(r, dict)]
        # site illisible (refus des robots, erreur, délai) ou absent : vérification par la recherche, page source exigée
        retry = [c for (c, _, _), r in zip(with_site, results) if r is None and len(candidate(c)[2]) == 5] + without
        retry = retry[:15]
        extra = verified([{'nom': c.get('nom'), 'ville': c.get('ville'), 'adresse': c.get('adresse'), 'code_postal': c.get('code_postal')} for c in retry], retry)
        checked += len(retry); rows += extra
        if rows:
            try: L.api('import', {'venues': rows})
            except Exception as e: print(f'{label} : envoi impossible ({e})', flush=True); continue
        kept += len(rows); done.add(key(kind, ville, var))
        print(f'{label} : {len(cands)} trouvés, {len(rows)} lieux de répétition gardés (dont {len(extra)} vérifiés par la recherche)', flush=True)
        if villes is None: L.api('kv-set', {'key': 'studios:done', 'value': sorted(done)})
    pool.shutdown(wait=False)
    print(f'Total : {found} sites visités, {checked} lieux vérifiés par la recherche, {kept} lieux de répétition envoyés', flush=True)
    print('Base :', json.dumps(L.api('stats'), ensure_ascii=False), flush=True)

if __name__ == '__main__':
    if not L.TOKEN: sys.exit('JAMHIT_TOKEN manquant')
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    run(float(args.get('--minutes', 40)), [v.strip() for v in args['--villes'].split(',')] if args.get('--villes') else None)
