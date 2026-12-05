#!/usr/bin/env python3
"""Photos de rue des lieux de l'annuaire (studios, salles) prises sur Panoramax (02/12/2026).

Panoramax = géocommun français des photos de rue (IGN, OpenStreetMap France…) : photos sous licence libre
(CC BY-SA 4.0 ou Licence Ouverte 2.0), visages et plaques floutés par Panoramax. Pour chaque lieu sans photo de
Wikimedia Commons : photos à 4–30 m de sa position, **tournées vers lui** (écart d'angle ≤ 30°), hors photos 360° ;
la plus proche dans l'axe, puis la plus récente. La vignette (JPEG ≤ 200 Ko) est envoyée au serveur, qui la sert
lui-même avec la mention de l'auteur et de la licence.

Usage : JAMHIT_TOKEN=… python3 tools/panoramax.py [--minutes 30]
"""
import base64, json, math, os, re, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import photos as P

PANO = os.environ.get('JAMHIT_PANORAMAX', 'https://api.panoramax.xyz').rstrip('/')
VIEWER = 'https://api.panoramax.xyz/#focus=pic&pic='
LICENSES = {'cc-by-sa-4.0': 'CC BY-SA 4.0', 'etalab-2.0': 'Licence Ouverte 2.0', 'cc-by-4.0': 'CC BY 4.0', 'cc0': 'CC0', 'cc0-1.0': 'CC0'}
D_MIN, D_MAX, ANGLE = 4, 30, 30

def bearing(lat1, lon1, lat2, lon2):
    """Cap (degrés, 0 = nord) du point 1 vers le point 2."""
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2); y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360

def angle_diff(a, b):
    d = abs((a - b) % 360); return min(d, 360 - d)

def license_of(f):
    pr = f.get('properties', {})
    raw = str(pr.get('license') or '')
    if not raw:
        for l in f.get('links', []):
            if l.get('rel') == 'license': raw = str(l.get('title') or l.get('href') or ''); break
    k = raw.strip().lower()
    if k in LICENSES: return LICENSES[k]
    if 'by-sa' in k: return 'CC BY-SA 4.0'
    if 'etalab' in k or 'licence-ouverte' in k or 'lo-2' in k: return 'Licence Ouverte 2.0'
    return raw[:60]

def author_of(f):
    pr = f.get('properties', {})
    for k in ('geovisio:producer', 'panoramax:producer', 'producer'):
        if pr.get(k): return P.strip_html(pr[k])[:160]
    for p in f.get('providers', []) + pr.get('providers', []):
        if 'producer' in (p.get('roles') or []) and p.get('name'): return P.strip_html(p['name'])[:160]
    return 'Panoramax'

def fov(f):
    io = f.get('properties', {}).get('pers:interior_orientation') or {}
    try: return float(io.get('field_of_view') or 0)
    except (TypeError, ValueError): return 0

def choose(v, feats):
    """Meilleure photo pour le lieu v : (feature, distance, écart d'angle) ou None."""
    best = None
    for f in feats:
        g = (f.get('geometry') or {}).get('coordinates') or []
        az = f.get('properties', {}).get('view:azimuth')
        if len(g) < 2 or az is None: continue
        if fov(f) >= 180: continue                     # 360° : la vignette ne regarde pas forcément le lieu
        if not ((f.get('assets') or {}).get('thumb') or {}).get('href'): continue
        lon, lat = float(g[0]), float(g[1])
        d = P.dist_m(lat, lon, v['lat'], v['lon'])
        if d < D_MIN or d > D_MAX: continue
        a = angle_diff(float(az), bearing(lat, lon, v['lat'], v['lon']))
        if a > ANGLE: continue
        score = (a / ANGLE) + (d / D_MAX), str(f.get('properties', {}).get('datetime') or '')
        if best is None or score[0] < best[0][0] - 0.05 or (abs(score[0] - best[0][0]) <= 0.05 and score[1] > best[0][1]):
            best = (score, f, d, a)
    return best and best[1:]

def search(lat, lon):
    """Photos autour d'un point (±40 m) ; None si Panoramax ne répond pas."""
    dy = 40 / 111320; dx = 40 / (111320 * max(0.2, math.cos(math.radians(lat))))
    d = P.get_json(PANO + '/api/search', {'bbox': f'{lon - dx:.6f},{lat - dy:.6f},{lon + dx:.6f},{lat + dy:.6f}', 'limit': 100}, tries=2)
    if d is None: return None
    return d.get('features') or []

def thumb(f):
    href = f['assets']['thumb']['href']
    if not href.startswith('https://'): return b''
    try: data = P.http(href, None, 60)
    except Exception as e: print('  vignette :', e, flush=True); return b''
    return data if isinstance(data, bytes) and data[:3] == b'\xff\xd8\xff' and 2000 <= len(data) <= 200000 else b''

def run(minutes=30, batch=100):
    end = time.time() + minutes * 60; total = ok = 0
    while time.time() < end - 60:
        venues = P.api('pano-todo', extra=f'&n={batch}').get('venues', [])
        if not venues: print('Tous les lieux ont été cherchés.'); break
        res = []; down = 0
        for v in venues:
            if time.time() > end - 30: break
            feats = search(v['lat'], v['lon'])
            if feats is None: down += 1; continue     # Panoramax injoignable : lieu repris plus tard
            c = choose(v, feats); r = {'id': v['id'], 'pic': ''}
            if c:
                f, d, a = c; img = thumb(f)
                if img:
                    r = {'id': v['id'], 'pic': str(f.get('id', ''))[:64], 'author': author_of(f), 'license': license_of(f),
                         'page': VIEWER + urllib.parse.quote(str(f.get('id', ''))), 'img': base64.b64encode(img).decode()}
                    print(f'  {v["name"][:40]} : photo à {d:.0f} m, {a:.0f}° ({r["license"]}, {r["author"][:30]})', flush=True)
            res.append(r)
            if len(res) >= 20: ok += P.api('pano-save', {'results': res}).get('found', 0); total += len(res); res = []
            time.sleep(0.4)
        if res: ok += P.api('pano-save', {'results': res}).get('found', 0); total += len(res)
        print(f'{total} lieux traités, {ok} photos de rue', flush=True)
        if down >= len(venues) // 2: print('Panoramax ne répond pas : arrêt (reprise au prochain passage).'); break
    st = P.api('stats')
    print('Bilan Panoramax :', json.dumps({k: st.get(k) for k in ('panoramax_cherches', 'panoramax', 'panoramax_repetition')}, ensure_ascii=False))

if __name__ == '__main__':
    if not P.TOKEN: sys.exit('JAMHIT_TOKEN manquant')
    m = 30
    if '--minutes' in sys.argv: m = float(sys.argv[sys.argv.index('--minutes') + 1])
    run(m)
