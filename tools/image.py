"""Fabrique une image avec le modèle d'images de Gemini (illustrations du site JamHit).

Lancé à la main par la tâche « Image IA » (image.yml) : consigne et format en entrée,
image(s) enregistrée(s) dans le dossier out/ puis jointes à la tâche (artefact).
"""
import base64, json, os, sys, urllib.request, urllib.error

KEY = os.environ.get('GEMINI_API_KEY', '')
BASE = 'https://generativelanguage.googleapis.com/v1beta'


def call(method, path, body=None, timeout=180):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={'Content-Type': 'application/json', 'x-goog-api-key': KEY})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b'{}')
        except Exception:
            return e.code, {}


def models():
    code, res = call('GET', '/models?pageSize=200')
    if code != 200:
        print('Liste des modèles :', code, (res.get('error') or {}).get('message', ''))
        return []
    g = []
    for m in res.get('models', []):
        n = m.get('name', '').replace('models/', '')
        if n.startswith('gemini') and 'image' in n and 'generateContent' in m.get('supportedGenerationMethods', []):
            g.append(n)
    g.sort(key=lambda n: ('preview' in n, 'lite' in n, '2.5' in n, 'pro' not in n, n))
    return g


def one(models_, prompt, ratio):
    for m in models_:
        body = {'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
                'generationConfig': {'responseModalities': ['TEXT', 'IMAGE'], 'imageConfig': {'aspectRatio': ratio}}}
        for _ in range(2):
            code, res = call('POST', f'/models/{m}:generateContent', body)
            if code == 200:
                for c in res.get('candidates', []):
                    for p in (c.get('content') or {}).get('parts', []):
                        d = p.get('inlineData') or p.get('inline_data')
                        if d and d.get('data'):
                            return m, base64.b64decode(d['data'])
            else:
                print(m, 'HTTP', code, (res.get('error') or {}).get('message', '')[:200])
                if code in (400, 403, 404):
                    break
    return None, None


def batch(items, ratio):
    os.makedirs('out', exist_ok=True)
    ms = models(); want = os.environ.get('MODEL', '')
    if want:
        ms = [want] + [m for m in ms if m != want]
    ok = 0
    for it in items:
        m, data = one(ms, it['prompt'], it.get('ratio', ratio))
        if data:
            ok += 1
            with open(f"out/{it['name']}.jpg", 'wb') as f:
                f.write(data)
            print('Image', it['name'], 'faite par', m)
        else:
            print('Image', it['name'], ': échec')
    if not ok:
        sys.exit('Aucune image fabriquée')


def main():
    if not KEY:
        sys.exit('GEMINI_API_KEY absente')
    prompt, ratio, n = os.environ.get('PROMPT', ''), os.environ.get('RATIO', '3:2'), int(os.environ.get('COUNT', '2') or 2)
    if prompt.lstrip().startswith('['):   # plusieurs images : [{"name": "x", "prompt": "…", "ratio": "3:2"}, …]
        return batch(json.loads(prompt), ratio)
    if not prompt:
        sys.exit('Consigne vide')
    os.makedirs('out', exist_ok=True)
    ms = models()
    print('Modèles d\'images :', ', '.join(ms) or 'aucun')
    want = os.environ.get('MODEL', '')
    if want:
        ms = [want] + [m for m in ms if m != want]
    made = 0
    # image de départ facultative (retouche) : adresse https publique, envoyée avec la consigne
    parts = [{'text': prompt}]
    src = os.environ.get('SOURCE', '').strip()
    if src:
        if not src.startswith('https://'):
            sys.exit('Image de départ : adresse https attendue')
        import urllib.request
        raw = urllib.request.urlopen(urllib.request.Request(src, headers={'User-Agent': 'jamhit-image'}), timeout=60).read()
        mime = 'image/webp' if raw[8:12] == b'WEBP' else 'image/png' if raw[:4] == b'\x89PNG' else 'image/jpeg'
        parts = [{'inline_data': {'mime_type': mime, 'data': base64.b64encode(raw).decode()}}, {'text': prompt}]
        print('Image de départ :', src, len(raw), 'octets')
    for m in ms:
        for k in range(n):
            body = {'contents': [{'role': 'user', 'parts': parts}],
                    'generationConfig': {'responseModalities': ['TEXT', 'IMAGE'], 'imageConfig': {'aspectRatio': ratio}}}
            code, res = call('POST', f'/models/{m}:generateContent', body)
            if code == 400 and 'imageConfig' in json.dumps(res):
                body['generationConfig'].pop('imageConfig')
                code, res = call('POST', f'/models/{m}:generateContent', body)
            if code != 200:
                print(m, 'HTTP', code, (res.get('error') or {}).get('message', '')[:300])
                break
            for c in res.get('candidates', []):
                for p in (c.get('content') or {}).get('parts', []):
                    d = p.get('inlineData') or p.get('inline_data')
                    if d and d.get('data'):
                        ext = 'png' if 'png' in d.get('mimeType', d.get('mime_type', '')) else 'jpg'
                        made += 1
                        with open(f'out/image-{made}-{m}.{ext}', 'wb') as f:
                            f.write(base64.b64decode(d['data']))
                        print('Image', made, 'faite par', m)
                    elif p.get('text'):
                        print('Texte :', p['text'][:200])
        if made:
            break
    if not made:
        sys.exit('Aucune image fabriquée')


if __name__ == '__main__':
    main()
