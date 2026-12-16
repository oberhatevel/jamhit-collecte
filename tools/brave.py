#!/usr/bin/env python3
"""Recherche web économique des agents de collecte (12/12/2026, demande de l'utilisateur : « coûts explosés, un moyen plus
économique et aussi rapide »).

Avant : Gemini avec la recherche Google intégrée (14 $ les 1 000 recherches Google, plusieurs recherches cachées par demande).
Maintenant :
  1. recherche = API Brave Search (une requête = une recherche, prix connu d'avance) → adresses des pages ;
  2. lecture des pages = nos scripts (gratuit) ;
  3. extraction = Gemini « lite », SANS recherche (quelques centimes pour 1 000 pages) ;
  4. plafond quotidien commun à tous les agents (recherches Brave et appels de Gemini), compté sur le serveur
     (clé studios:budget) : au plafond, l'agent s'arrête jusqu'au lendemain.

Secrets / variables : BRAVE_API_KEY (dépôt jamhit-collecte), GEMINI_API_KEY ; facultatifs BRAVE_DAY (recherches par jour,
200 par défaut), AI_DAY (appels de Gemini par jour, 1 500), BRAVE_QPS (requêtes par seconde, 1), GEMINI_LITE_MODEL.
Sans BRAVE_API_KEY : les agents qui cherchent sur le web s'arrêtent proprement (jamais de retour à l'ancienne méthode)."""
import json, os, threading, time, urllib.parse
from datetime import datetime, timezone, timedelta
import lieux as L

KEY = os.environ.get('BRAVE_API_KEY', '').strip()
URL = os.environ.get('BRAVE_URL', 'https://api.search.brave.com/res/v1/web/search')   # remplacée par les tests
DAY_SEARCH = int(os.environ.get('BRAVE_DAY', '') or 200)
DAY_AI = int(os.environ.get('AI_DAY', '') or 1500)
QPS = float(os.environ.get('BRAVE_QPS', '') or 1)

class Stop(Exception):
    """Plafond du jour atteint ou clé absente : l'agent s'arrête jusqu'au prochain passage."""

def today():
    return (datetime.now(timezone.utc) + timedelta(hours=1)).strftime('%Y%m%d')   # jour de Paris (à une heure près l'été : sans importance)

class Budget:
    """Compteurs du jour partagés par les agents : relus sur le serveur au départ, renvoyés toutes les 10 consommations et à la fin."""
    def __init__(self):
        self.lock = threading.Lock(); self.day = today(); self.base = {'brave': 0, 'ai': 0}; self.used = {'brave': 0, 'ai': 0}; self.unsent = 0
        try:
            v = (L.api('kv-get', extra='&key=studios:budget') or {}).get('value') or {}
            if v.get('day') == self.day: self.base = {'brave': int(v.get('brave') or 0), 'ai': int(v.get('ai') or 0)}
        except Exception as e: print(f'  budget : lecture impossible ({str(e)[:80]}), compteur local', flush=True)
    def total(self, k): return self.base[k] + self.used[k]
    def left(self, k): return max(0, (DAY_SEARCH if k == 'brave' else DAY_AI) - self.total(k))
    def take(self, k):
        with self.lock:
            if today() != self.day: self.day = today(); self.base = {'brave': 0, 'ai': 0}; self.used = {'brave': 0, 'ai': 0}
            if self.left(k) <= 0:
                raise Stop(f"plafond du jour atteint ({'recherches Brave' if k == 'brave' else 'appels de Gemini'} : {self.total(k)})")
            self.used[k] += 1; self.unsent += 1
            if self.unsent >= 10: self.flush(lock=False)
    def flush(self, lock=True):
        if lock: self.lock.acquire()
        try:
            if not self.unsent: return
            try:   # relu juste avant l'écriture : un autre agent a pu consommer entre-temps
                v = (L.api('kv-get', extra='&key=studios:budget') or {}).get('value') or {}
                other = {k: int(v.get(k) or 0) for k in ('brave', 'ai')} if v.get('day') == self.day else {'brave': 0, 'ai': 0}
                base = {k: max(self.base[k], other[k]) for k in other}
                L.api('kv-set', {'key': 'studios:budget', 'value': {'day': self.day, **{k: base[k] + self.used[k] for k in base}}})
                self.base = {k: base[k] + self.used[k] for k in base}; self.used = {'brave': 0, 'ai': 0}; self.unsent = 0
            except Exception as e: print(f'  budget : envoi impossible ({str(e)[:80]})', flush=True)
        finally:
            if lock: self.lock.release()
    def report(self):
        self.flush()
        return f"recherches Brave {self.total('brave')}/{DAY_SEARCH}, appels de Gemini {self.total('ai')}/{DAY_AI} aujourd'hui"

BUDGET = None
def budget():
    global BUDGET
    if BUDGET is None: BUDGET = Budget()
    return BUDGET

_last = [0.0]; _qlock = threading.Lock()
def search(q, count=20):
    """Une recherche Brave (France, français) → [{url, title, description}] ; Stop si plafond ou clé absente."""
    if not KEY: raise Stop('BRAVE_API_KEY absente')
    budget().take('brave')
    with _qlock:   # débit de l'offre : une requête par seconde par défaut
        wait = 1 / QPS - (time.time() - _last[0])
        if wait > 0: time.sleep(wait)
        _last[0] = time.time()
    params = urllib.parse.urlencode({'q': q, 'count': min(20, count), 'country': 'FR', 'search_lang': 'fr', 'safesearch': 'moderate'})
    for t in range(3):
        try:
            raw, _, _, _ = L.http(f'{URL}?{params}', None, 30, {'Accept': 'application/json', 'X-Subscription-Token': KEY})
            j = json.loads(raw)
            return [{'url': r.get('url', ''), 'title': r.get('title', ''), 'description': r.get('description', '')}
                    for r in ((j.get('web') or {}).get('results') or []) if str(r.get('url', '')).startswith('http')]
        except Exception as e:
            msg = str(e)
            if '401' in msg or '403' in msg: raise Stop(f'clé Brave refusée ({msg[:80]})')
            if '402' in msg: raise Stop(f'crédit Brave épuisé ({msg[:80]})')
            if t == 2: raise
            print(f'  Brave : {msg[:100]}, nouvel essai', flush=True); time.sleep(5 * (t + 1))

NEWS_URL = os.environ.get('BRAVE_NEWS_URL', 'https://api.search.brave.com/res/v1/news/search')
_news_ok = [True]
def news(q, count=20):
    """Actualités de la semaine (agent des actualités, 16/12/2026) → [{url, title, description, source, date}] ; si l'offre
    Brave ne comprend pas la recherche d'actualités, recherche web limitée à la semaine (même plafond du jour)."""
    if not KEY: raise Stop('BRAVE_API_KEY absente')
    params = {'q': q, 'count': min(20, count), 'country': 'FR', 'search_lang': 'fr', 'freshness': 'pw'}
    for t in range(3):
        url = (NEWS_URL if _news_ok[0] else URL) + '?' + urllib.parse.urlencode(params)
        budget().take('brave')
        with _qlock:
            wait = 1 / QPS - (time.time() - _last[0])
            if wait > 0: time.sleep(wait)
            _last[0] = time.time()
        try:
            raw, _, _, _ = L.http(url, None, 30, {'Accept': 'application/json', 'X-Subscription-Token': KEY})
            j = json.loads(raw)
            res = j.get('results') if _news_ok[0] else (j.get('web') or {}).get('results')
            return [{'url': r.get('url', ''), 'title': r.get('title', ''), 'description': r.get('description', ''),
                     'source': ((r.get('meta_url') or {}).get('hostname') or '').removeprefix('www.'), 'date': str(r.get('page_age') or '')[:10]}
                    for r in (res or []) if str(r.get('url', '')).startswith('http')]
        except Exception as e:
            msg = str(e)
            if '402' in msg: raise Stop(f'crédit Brave épuisé ({msg[:80]})')
            if _news_ok[0] and any(c in msg for c in ('401', '403', '404', '422')):
                print(f'  Brave : recherche d\'actualités indisponible ({msg[:60]}), recherche web de la semaine à la place', flush=True); _news_ok[0] = False; continue
            if '401' in msg or '403' in msg: raise Stop(f'clé Brave refusée ({msg[:80]})')
            if t == 2: raise
            time.sleep(5 * (t + 1))
    return []
