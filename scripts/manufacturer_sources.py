"""Additional official feeds; product names are discovered, never hardcoded."""
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from build_notice_catalog import compact

EXTRA_SOURCES = {
    'enterrise': {'host': 'www.enterrise.co.jp', 'manufacturers': [],
                  'indexes': ['https://www.enterrise.co.jp/slot.php'], 'exactOnly': True},
    'net': {'host': 'www.net-fun.co.jp', 'manufacturers': [],
            'indexes': ['https://www.net-fun.co.jp/product'],
            'exactOnly': True, 'dynamicManufacturers': True},
    'takao': {'host': 'www.takao.gr.jp', 'manufacturers': ['株式会社高尾'],
              'indexes': ['https://www.takao.gr.jp/product/index.html'], 'groupTitles': True},
    'maruhon': {'host': 'maruhon-kogyo.co.jp', 'manufacturers': ['マルホン工業株式会社'],
                'indexes': ['https://maruhon-kogyo.co.jp/product/'], 'groupTitles': True},
}


def text(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def same_host(url, index):
    parts = urlsplit(url)
    return parts.scheme == 'https' and parts.netloc == urlsplit(index).netloc and not parts.username


def product(name, url, index, maker, kind='pachinko', models=None):
    return {'name': name, 'url': url if same_host(url, index) else index,
            'evidenceUrl': index, 'kind': kind, 'modelNames': models or [],
            'makerKeys': [compact(maker).replace('株式会社', '').upper()]}


def parse_net(html, index):
    soup, result = BeautifulSoup(html, 'html.parser'), []
    items = soup.select('#productlist li.product-list')
    if not items:
        raise ValueError('NET product list layout changed')
    modern = False
    for item in items:
        years = [int(m[1]) for value in item.get('class', [])
                 if (m := re.fullmatch(r'release-(\d{4})', value))]
        if len(years) != 1:
            raise ValueError('NET release year layout changed')
        if years[0] < 2018:
            continue
        modern = True
        heading, caption, link = item.select_one('h3'), item.select_one('.caption'), item.select_one('a[href]')
        if heading is None or caption is None or link is None:
            raise ValueError('NET product fields changed')
        value = text(caption)
        # One card can bundle 25/30-phi products from different manufacturers.
        # Such a heading does not identify the individual sales-name pair.
        if len(re.findall(r'型式名\s*[:：]', value)) != 1 or len(re.findall(r'製造\s*[:：]', value)) != 1:
            continue
        match = re.search(r'型式名\s*[:：]\s*(.+?)\s+製造\s*[:：]\s*((?:株式会社\s*\S+|\S+株式会社))\s*$', value)
        if not match:
            continue
        model, maker = match.groups()
        if not compact(model).upper().startswith(('L', 'S')):
            continue
        result.append(product(text(heading), urljoin(index, link['href']), index,
                              maker, 'pachislot', [model]))
    next_link = soup.select_one('.pager a.next[href]') if modern else None
    next_url = urljoin(index, next_link['href']) if next_link else None
    if next_url and (not same_host(next_url, index) or not re.fullmatch(r'/product/page/[1-9]\d*/?', urlsplit(next_url).path)
                     or urlsplit(next_url).query or urlsplit(next_url).fragment):
        raise ValueError('Unexpected NET pagination URL')
    return result, next_url


def parse_takao(html, index):
    result = []
    for item in BeautifulSoup(html, 'html.parser').select('.box-1'):
        heading, link = item.select_one('h3.under-h3'), item.select_one('.box-img-1 a[href]')
        if heading is None or link is None:
            raise ValueError('Takao product fields changed')
        url = urljoin(index, link['href'])
        year = re.fullmatch(r'/product/(\d{4})/[^/]+\.html', urlsplit(url).path)
        if year and int(year[1]) >= 2018 and compact(text(heading)).upper().startswith(('P', 'E')):
            result.append(product(text(heading), url, index, '高尾'))
    if not result:
        raise ValueError('Takao returned no modern product titles')
    return result


def maruhon_links(html, index):
    result = set()
    for link in BeautifulSoup(html, 'html.parser').select('a[href]'):
        url = urljoin(index, link['href']).replace('/./', '/')
        match = re.fullmatch(r'/product/([ps])-(\d{4})/?', urlsplit(url).path)
        if same_host(url, index) and match and int(match[2]) >= 2018 and not urlsplit(url).query:
            result.add(url.rstrip('/'))
    return result


def parse_maruhon(html, index):
    result = []
    soup = BeautifulSoup(html, 'html.parser')
    if not soup.select_one('section.page_models'):
        raise ValueError('Maruhon product list layout changed')
    for item in soup.select('.model_box'):
        heading = item.select_one('dl dt')
        if heading is None:
            raise ValueError('Maruhon product title changed')
        name = text(heading)
        prefix = compact(name).upper()
        if not prefix.startswith(('P', 'E', 'L', 'S')):
            continue
        link = item.select_one('a.btn_model[href]')
        result.append(product(name, urljoin(index, link['href']) if link else index, index,
                              'マルホン工業', 'pachislot' if prefix.startswith(('L', 'S')) else 'pachinko'))
    return result


def parse_enterrise(html, index):
    soup, result = BeautifulSoup(html, 'html.parser'), []
    cards = soup.select('.card-slot')
    if not cards:
        raise ValueError('Enterrise returned no product cards')
    for card in cards:
        release = card.select_one('.slot-release')
        year = re.search(r'(20\d{2})年', text(release)) if release else None
        if year and int(year[1]) < 2018:
            continue
        title, link = card.select_one('.name'), card.select_one('.to-sp a[href]')
        if title is None or link is None:
            raise ValueError('Enterrise product card changed')
        url = urljoin(index, link['href'])
        if not same_host(url, index) or not re.fullmatch(r'/slot/[a-zA-Z0-9_-]+/', urlsplit(url).path):
            raise ValueError('Unexpected Enterrise product URL')
        name = text(title)
        result.append(product(name, url, index, 'エンターライズ・アデリオン公式製品情報', 'pachislot'))
    pages = []
    for link in soup.select('a[href]'):
        url = urljoin(index, link['href'])
        if same_host(url, index) and re.fullmatch(r'/slot\.php\?page=[1-9]\d*', urlsplit(url).path + ('?' + urlsplit(url).query if urlsplit(url).query else '')):
            pages.append(url)
    return result, sorted(set(pages))


def collect_extra(source_id, client):
    index = EXTRA_SOURCES[source_id]['indexes'][0]
    if source_id == 'enterrise':
        pending, seen, result = {index}, set(), []
        while pending:
            if len(seen) >= 30:
                raise ValueError('Enterrise pagination limit exceeded')
            url = min(pending); pending.remove(url); seen.add(url)
            rows, pages = parse_enterrise(client.fetch(url), url)
            result.extend(rows); pending.update(set(pages) - seen)
        return list({(r['name'], r['url']): r for r in result}.values())
    if source_id == 'takao':
        return parse_takao(client.fetch(index), index)
    if source_id == 'net':
        url, seen, result = index, set(), []
        while url:
            if url in seen or len(seen) >= 30:
                raise ValueError('NET pagination loop or limit exceeded')
            seen.add(url)
            rows, url = parse_net(client.fetch(url), url)
            result.extend(rows)
        if not result:
            raise ValueError('NET returned no labelled model pairs')
        return result
    if source_id == 'maruhon':
        pending, seen, result = maruhon_links(client.fetch(index), index), set(), []
        while pending:
            if len(seen) >= 60:
                raise ValueError('Maruhon archive limit exceeded')
            url = min(pending)
            pending.remove(url)
            seen.add(url)
            html = client.fetch(url)
            result.extend(parse_maruhon(html, url))
            pending.update(maruhon_links(html, index) - seen)
        if not result:
            raise ValueError('Maruhon returned no modern product titles')
        return list({(r['name'], r['url']): r for r in result}.values())
    raise ValueError('Unknown additional source')
