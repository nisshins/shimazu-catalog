"""Searchable official sales titles, independent of unconfirmed model/title pairs."""
import hashlib
import re
import unicodedata


def aliases_for(name):
    clean = unicodedata.normalize('NFKC', name).strip()
    short = re.sub(r'^(?:スマートパチスロ|スマスロ|パチスロ|スロット|スマパチ)\s*', '', clean)
    values = [clean, short, re.sub(r'[\s:：・]+', '', short)]
    # Franchise abbreviations apply to future products as well, not just one model.
    for full, common in [('モンスターハンター', 'モンハン'), ('バイオハザード', 'バイオ'), ('ストリートファイター', 'スト')]:
        if full in short:
            values.append(short.replace(full, common))
            subtitle = re.split(r'[:：]', short, maxsplit=1)
            if len(subtitle) == 2:
                values.extend([common + subtitle[1], full + ' ' + subtitle[1]])
    values.extend(part.strip() for part in re.split(r'[:：]', short) if len(part.strip()) >= 4)
    return list(dict.fromkeys(v for v in values if v and len(v) <= 160))[:30]


def official_products(sources):
    result = {}
    for source, state in sources.items():
        for product in state.get('products', []):
            name, kind = product.get('name', '').strip(), product.get('kind')
            # Historic entries without a proven kind remain model-matching only.
            if not name or len(name) > 160 or kind not in ('pachislot', 'pachinko'):
                continue
            maker = ' / '.join(product.get('makerKeys', [])) or source
            evidence = product.get('evidenceUrl') or product.get('url', '')
            if not evidence.startswith('https://'):
                continue
            identity = '\0'.join([unicodedata.normalize('NFKC', name), kind, maker])
            mid = 'official-product-' + hashlib.sha256(identity.encode()).hexdigest()[:24]
            entry = {'id': mid, 'name': name, 'reading': name, 'manufacturer': maker[:120],
                     'kind': kind, 'aliases': aliases_for(name), 'nameOrigin': 'manufacturer',
                     'manufacturerMatch': {'source': source, 'evidenceUrl': evidence,
                         'stale': state.get('status') != 'fresh', **({'fetchedAt': state['fetchedAt']} if state.get('fetchedAt') else {})}}
            if mid not in result or not entry['manufacturerMatch']['stale']:
                result[mid] = entry
    return list(result.values())
