#!/usr/bin/env python3
"""Match official product titles to notices, preserving uncertain models unchanged."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import ssl
import time
import unicodedata
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
import certifi
from build_notice_catalog import USER_AGENT, compact, robots_allowed
from manufacturer_sources import EXTRA_SOURCES, collect_extra
from official_products import official_products, aliases_for

SOURCES = {
    "kitadenshi": {"host": "www.kitadenshi.co.jp", "manufacturers": ["株式会社北電子"],
                   "indexes": ["https://www.kitadenshi.co.jp/slot/", "https://www.kitadenshi.co.jp/slot-kentei/?expired=1"]},
    "yamasa": {"host": "yamasa-next.co.jp", "manufacturers": ["山佐株式会社", "山佐ネクスト株式会社", "セブンリーグ株式会社"],
               "indexes": ["https://yamasa-next.co.jp/slots"]},
    "sammy": {"host": "new.sammy.co.jp", "manufacturers": ["サミー株式会社", "株式会社銀座", "株式会社ロデオ", "タイヨーエレック株式会社"],
              "indexes": ["https://new.sammy.co.jp/assets/js/slot.json", "https://new.sammy.co.jp/assets/js/pachinko.json"]},
    "bellco": {"host": "www.s-bellco.co.jp", "manufacturers": ["ベルコ株式会社", "株式会社ベルコ", "株式会社ヤーマ", "ヤーマ株式会社"],
               "indexes": ["https://www.s-bellco.co.jp/products/slot/"]},
    "sankyo": {"host": "www.sankyo-fever.jp", "manufacturers": ["株式会社三共", "株式会社SANKYO", "株式会社ビスティ", "株式会社ジェイビー"],
               "indexes": ["https://www.sankyo-fever.jp/collection/"], "exactOnly": True},
    "newgin": {"host": "www.newgin.co.jp", "manufacturers": ["株式会社ニューギン"],
               "indexes": ["https://www.newgin.co.jp/machine/"], "groupTitles": True},
    "toyomaru": {"host": "www.toyomaru.jp", "manufacturers": ["豊丸産業株式会社"],
                 "indexes": ["https://www.toyomaru.jp/machine/"], "groupTitles": True},
    "sansei": {"host": "www.sansei-rd.com", "manufacturers": ["株式会社サンセイアールアンドディ"],
               "indexes": ["https://www.sansei-rd.com/products/"], "groupTitles": True},
    **EXTRA_SOURCES,
    # Industry bodies publish manufacturer/title pairs for all listed members.
    # No per-manufacturer allowlist: newly listed makers are discovered weekly.
    "nichidenkyo": {"host": "www.nichidenkyo.or.jp", "manufacturers": [],
                    "indexes": ["https://www.nichidenkyo.or.jp/newcomer/list"], "allManufacturers": True},
    "nikkoso": {"host": "nikkoso.jp", "manufacturers": [],
                "indexes": ["https://nikkoso.jp/pachinko/", "https://nikkoso.jp/slot/"], "allManufacturers": True},
}


def text(node) -> str:
    return " ".join(node.get_text("", strip=True).split())


def official_url(url: str, host: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc == host and not parts.username and not parts.password


def parse_kitadenshi(products_html: str, notices_html: str) -> list[dict]:
    products, result = {}, []
    for anchor in BeautifulSoup(products_html, "html.parser").select("a.slot-link_arealink"):
        url = urljoin(SOURCES["kitadenshi"]["indexes"][0], anchor.get("href", ""))
        if official_url(url, SOURCES["kitadenshi"]["host"]) and re.fullmatch(r"/slot/[^/]+/", urlsplit(url).path):
            products[urlsplit(url).path.split("/")[2]] = (text(anchor), url)
    for anchor in BeautifulSoup(notices_html, "html.parser").select("a.slot-kentei-link"):
        heading = anchor.select_one(".slot-kentei-link_title")
        url = urljoin(SOURCES["kitadenshi"]["indexes"][1], anchor.get("href", ""))
        if not heading or not official_url(url, SOURCES["kitadenshi"]["host"]):
            continue
        match = re.fullmatch(r"/slot-kentei/([^/]+)/", urlsplit(url).path)
        if match and match[1] in products:
            name, product_url = products[match[1]]
            result.append({"name": name, "url": product_url, "modelNames": [text(heading)], "evidenceUrl": url})
    if not products or not result:
        raise ValueError("Kitadenshi product/notice layout changed or returned no product pairs")
    return result


def parse_yamasa(html: str, index: str) -> tuple[list[dict], str | None]:
    soup, result = BeautifulSoup(html, "html.parser"), []
    for item in soup.select("li.machine"):
        name, link = item.select_one("p.name"), item.select_one("a.site[href]")
        if name is None or link is None:
            raise ValueError("Yamasa product layout changed")
        url = urljoin(index, link["href"])
        if not link["href"] or not official_url(url, SOURCES["yamasa"]["host"]):
            # The title is still published on this official index. Do not fetch
            # external/legacy product sites; cite the index as the evidence.
            url = index
        result.append({"name": text(name), "url": url, "modelNames": [], "evidenceUrl": index})
    if not soup.select("li.machine"):
        raise ValueError("Yamasa returned no product rows")
    next_link = soup.select_one('a.next.page-numbers')
    next_url = urljoin(index, next_link["href"]) if next_link else None
    if next_url and (not official_url(next_url, SOURCES["yamasa"]["host"]) or urlsplit(next_url).path.rstrip('/') != '/slots' or not re.fullmatch(r"\d+", parse_qs(urlsplit(next_url).query).get('paged', [''])[0])):
        raise ValueError("Unexpected Yamasa pagination URL")
    return result, next_url


def maker_key(value: str) -> str:
    key = compact(value).replace('株式会社', '').replace('(株)', '').upper()
    # Official corporate profile lists 三共 as SANKYO's registered company name:
    # https://www.sankyo-fever.co.jp/corporate/company/enterprise.html
    return {'三共': 'SANKYO'}.get(key, key)


def parse_sammy(data: str, index: str, kind: str) -> list[dict]:
    rows = json.loads(data).get('products')
    if not isinstance(rows, list) or not rows or len(rows) > 2000:
        raise ValueError('Unexpected Sammy product list')
    makers = {'SAMMY': 'サミー', 'ロデオ': 'ロデオ', '銀座': '銀座', 'TAIYOELEC': 'タイヨーエレック', 'タイヨーエレック': 'タイヨーエレック'}
    result = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('title'), str) or not isinstance(row.get('maker'), str):
            raise ValueError('Sammy product schema changed')
        maker = makers.get(maker_key(row['maker']))
        # Empty/unknown maker labels do not establish who manufactured the model.
        if not maker:
            continue
        url = urljoin(index, row.get('url') or '')
        if not official_url(url, SOURCES['sammy']['host']):
            url = index
        result.append({'name': row['title'].strip(), 'url': url, 'modelNames': [],
                       'evidenceUrl': index, 'kind': kind, 'makerKeys': [maker]})
    if not result:
        raise ValueError('Sammy returned no products with identified manufacturers')
    return result


def parse_bellco(html: str, index: str) -> list[dict]:
    result = []
    for item in BeautifulSoup(html, 'html.parser').select('li.c-archive03__item'):
        heading = item.select_one('.is-name')
        logo = item.select_one('.is-logo img[alt]')
        if heading is None or logo is None:
            continue
        maker = {'bellco': 'ベルコ', 'yama': 'ヤーマ'}.get(logo['alt'].lower())
        if not maker:
            continue
        # Use the actual product-detail anchor, not its image or promotional text.
        link = next((a for a in item.select('a[href]') if re.fullmatch(r'/products/slot/[^/]+/', urlsplit(urljoin(index, a['href'])).path)), None)
        if link is None:
            continue
        url = urljoin(index, link['href'])
        if not official_url(url, SOURCES['bellco']['host']):
            continue
        result.append({'name': text(heading), 'url': url, 'modelNames': [], 'evidenceUrl': index,
                       'kind': 'pachislot', 'makerKeys': [maker]})
    if not result:
        raise ValueError('Bellco product list layout changed')
    return result


def association_product(name: str, maker: str, index: str, kind: str) -> dict:
    if not name or len(name) > 160 or not maker or len(maker) > 160:
        raise ValueError("Invalid industry-body product record")
    # Cite the list itself. External product links are never crawled.
    return {"name": name, "url": index, "evidenceUrl": index, "modelNames": [],
            "kind": kind, "makerKeys": [maker_key(maker)]}


def parse_nichidenkyo(html: str, index: str) -> list[dict]:
    rows = BeautifulSoup(html, "html.parser").select('#dl-newcomer dd a[href]')
    result = []
    for row in rows:
        match = re.fullmatch(r'(.+?)が新機種、?(スマスロ|パチスロ)?「([^「」]+)」([^「」]*)を発表いたしました。', text(row))
        if not match:
            if text(row).count('「') > 1:
                continue  # Several names in one announcement do not identify a pair.
            raise ValueError("Nichidenkyo announcement format changed")
        product = association_product((match[2] or '') + match[3] + match[4], match[1], index, 'pachislot')
        date_node = row.parent.find_previous_sibling('dt')
        if date_node is None or not re.fullmatch(r'\d{4}\.\d{2}\.\d{2}', text(date_node)):
            raise ValueError("Nichidenkyo announcement date changed")
        product['announcedAt'] = text(date_node).replace('.', '-')
        result.append(product)
    if not result:
        raise ValueError("Nichidenkyo returned no announcements")
    return result


def parse_nikkoso(html: str, index: str, kind: str) -> tuple[list[dict], str | None]:
    soup, result = BeautifulSoup(html, "html.parser"), []
    for field in soup.select('.title-field'):
        title, maker = field.select_one('a[href]'), field.parent.select_one('.term-field a[rel="tag"]')
        if title is None or field.parent.select_one('.term-field') is None:
            raise ValueError("Nikkoso manufacturer/title layout changed")
        if maker is None:
            continue  # Retired manufacturers can have an empty official maker field.
        # A row can advertise several specifications. It does not establish an
        # individual model-to-title pair, so do not collapse such a row.
        name = text(title)
        if re.search(r'[/／](?=[PELS])', compact(name).upper()):
            continue
        result.append(association_product(name, text(maker), index, kind))
    if not soup.select('.title-field'):
        raise ValueError("Nikkoso returned no product rows")
    link = soup.select_one('a.next.page-numbers[href]')
    next_url = urljoin(index, link['href']) if link else None
    if next_url:
        parts = urlsplit(next_url)
        query = parse_qs(parts.query)
        expected = 'page2240' if kind == 'pachinko' else 'page2238'
        if (not official_url(next_url, SOURCES['nikkoso']['host'])
                or parts.path != urlsplit(index).path or parts.fragment
                or set(query) != {expected} or len(query[expected]) != 1
                or not re.fullmatch(r'[1-9][0-9]*', query[expected][0])):
            raise ValueError("Unexpected Nikkoso pagination URL")
    return result, next_url


def named_product(name: str, url: str, index: str, kind: str, maker: str) -> dict:
    if not name or len(name) > 160 or kind not in {'pachinko', 'pachislot'}:
        raise ValueError('Invalid manufacturer product title')
    return {'name': name, 'modelNames': [], 'url': url, 'evidenceUrl': index,
            'kind': kind, 'makerKeys': [maker_key(maker)]}


def parse_newgin(html: str, index: str) -> list[dict]:
    result = {}
    for card in BeautifulSoup(html, 'html.parser').select('li.mega_result_box'):
        title = card.select_one('.mega_result_title')
        category = card.select_one('.main_result_tag, .mega_result_tag')
        if title is None or category is None:
            raise ValueError('Newgin product list layout changed')
        kind = {'パチンコ': 'pachinko', 'パチスロ': 'pachislot'}.get(text(category))
        if kind is None:
            raise ValueError('Newgin product category changed')
        name = text(title)
        if '/' in name or '／' in name:
            continue  # Never flatten a combined 99/129-ver product row.
        link = title.find_parent('a')
        if link is None:
            raise ValueError('Newgin product title link changed')
        url = urljoin(index, link.get('href', ''))
        if not official_url(url, SOURCES['newgin']['host']):
            url = index  # Cite the official list without visiting external microsites.
        product = named_product(name, url, index, kind, 'ニューギン')
        date_node = card.select_one('.mega_result_date')
        date = re.match(r'(\d{4})\.(\d{1,2})\.(\d{1,2})', text(date_node)) if date_node else None
        if date:
            product['announcedAt'] = dt.date(*(int(value) for value in date.groups())).isoformat()
        result[(name, kind)] = product
    if not result:
        raise ValueError('Newgin returned no products')
    return list(result.values())


def parse_toyomaru(html: str, index: str) -> list[dict]:
    result = []
    for title in BeautifulSoup(html, 'html.parser').select('h2.contentList__title'):
        link = title.find_parent('a')
        if link is None:
            raise ValueError('Toyomaru product link changed')
        url = urljoin(index, link.get('href', ''))
        if not official_url(url, SOURCES['toyomaru']['host']) or not re.fullmatch(r'/machine/20\d{2}y/[^/]+\.html', urlsplit(url).path):
            raise ValueError('Unexpected Toyomaru product URL')
        result.append(named_product(text(title), url, index, 'pachinko', '豊丸産業'))
    if not result:
        raise ValueError('Toyomaru returned no products')
    return result


def parse_sansei(html: str, index: str) -> list[dict]:
    result = {}
    # Navigation repeats this year's products on every archive page. Only read
    # the actual annual results, otherwise an archive fetch appears successful
    # while silently returning the current navigation menu again.
    for card in BeautifulSoup(html, 'html.parser').select('.mainWrapper .newMachine ul.cardList > li'):
        link, title = card.select_one('a[href]'), card.select_one('h4.title')
        if link is None or title is None:
            raise ValueError('Sansei product card layout changed')
        url = urljoin(index, link['href'])
        if not official_url(url, SOURCES['sansei']['host']) or not re.fullmatch(r'/products[^/]*/.+', urlsplit(url).path):
            raise ValueError('Unexpected Sansei product URL')
        name = text(title)
        kind = 'pachislot' if compact(name).upper().startswith(('L', 'S')) else 'pachinko'
        result[(name, kind)] = named_product(name, url, index, kind, 'サンセイアールアンドディ')
    if not result:
        raise ValueError('Sansei returned no annual product titles')
    return list(result.values())


def archive_urls(html: str, index: str, source_id: str) -> list[str]:
    paths = {'toyomaru': r'/machine/(20\d{2})y/', 'sansei': r'/products/(20\d{2})\.html'}
    urls = set()
    for link in BeautifulSoup(html, 'html.parser').select('a[href]'):
        url = urljoin(index, link['href'])
        match = re.fullmatch(paths[source_id], urlsplit(url).path)
        if match and int(match[1]) >= 2020 and official_url(url, SOURCES[source_id]['host']):
            urls.add(url)
    return sorted(urls)


def parse_sankyo_index(html: str, index: str) -> tuple[list[str], str | None]:
    soup, urls = BeautifulSoup(html, 'html.parser'), []
    cards = soup.select('ul.grid a.link-machine')
    if not cards:
        raise ValueError('SANKYO collection index layout changed')
    oldest = 9999
    for card in cards:
        year_node = card.select_one('.link-machine__tag')
        if year_node is None or not re.fullmatch(r'\d{4}(?:\.\d{2})?', text(year_node)):
            raise ValueError('SANKYO collection date changed')
        year = int(text(year_node)[:4])
        oldest = min(oldest, year)
        url = urljoin(index, card.get('href', ''))
        if not official_url(url, SOURCES['sankyo']['host']) or not re.fullmatch(r'/collection/\d+/', urlsplit(url).path):
            raise ValueError('Unexpected SANKYO product URL')
        if year >= 2018:
            urls.append(url)
    link = soup.select_one('nav.pagination a[aria-label="次のページ"]')
    next_url = urljoin(index, link['href']).replace('http:', 'https:', 1) if link and oldest >= 2018 else None
    if next_url:
        parts = urlsplit(next_url)
        query = parse_qs(parts.query)
        if (not official_url(next_url, SOURCES['sankyo']['host']) or parts.path.rstrip('/') != '/collection'
                or parts.fragment or set(query) != {'page'} or len(query['page']) != 1 or not re.fullmatch(r'[1-9][0-9]*', query['page'][0])):
            raise ValueError('Unexpected SANKYO pagination URL')
    return urls, next_url


def parse_sankyo_detail(html: str, url: str) -> list[dict]:
    soup, result = BeautifulSoup(html, 'html.parser'), []
    main = soup.select_one('#main-content')
    if main is None:
        raise ValueError('SANKYO product layout changed or access unavailable')
    brands = [text(node).removeprefix('ブランド：').strip() for node in main.select('span') if text(node).startswith('ブランド：')]
    if len(brands) != 1 or brands[0] not in {'SANKYO', 'ビスティ', 'ジェイビー'}:
        raise ValueError('SANKYO product brand is not identified')
    pair_count = 0
    for button in main.select('button.accordion-button'):
        if not text(button).startswith('販売名(型式名)'):
            continue
        pair_count += 1
        fields = button.parent.find_next_sibling('div')
        paragraphs = fields.find_all('p', recursive=False) if fields else []
        if len(paragraphs) != 2:
            raise ValueError('SANKYO sales/model pair layout changed')
        name, model = (text(node) for node in paragraphs)
        # A labelled model pair is evidence even when the sales title differs
        # entirely. Do not derive names from the page heading or related items.
        if not re.fullmatch(r'[（(].+[）)]', model):
            raise ValueError('SANKYO model parentheses changed')
        model = model[1:-1].strip()
        if not name or not model or max(len(name), len(model)) > 160:
            raise ValueError('Invalid SANKYO sales/model pair')
        prefix = compact(model).upper()
        if not prefix.startswith(('P', 'E', 'L', 'S')):
            continue  # Historic non-new-rule models are outside this catalog.
        result.append({'name': name, 'modelNames': [model], 'url': url, 'evidenceUrl': url,
                       'kind': 'pachislot' if prefix.startswith(('L', 'S')) else 'pachinko',
                       'makerKeys': [brands[0]]})
    if not pair_count:
        raise ValueError('SANKYO returned no labelled sales/model pairs')
    return result


class OfficialClient:
    def __init__(self, host: str):
        self.host, self.robots, self.last_request = host, "", 0.0
        try:
            self.robots = self.fetch(f"https://{host}/robots.txt", check_robots=False)
        except HTTPError as error:
            if error.code != 404:
                raise

    def fetch(self, url: str, check_robots=True) -> str:
        if not official_url(url, self.host) or (check_robots and not robots_allowed(self.robots, url)):
            raise ValueError(f"Official source URL is not allowed: {url}")
        time.sleep(max(0, 1 - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=30,
                     context=ssl.create_default_context(cafile=certifi.where())) as response:
            if not official_url(response.url, self.host):
                raise ValueError("Unexpected official-site redirect")
            data = response.read(3_000_001)
            if len(data) > 3_000_000:
                raise ValueError("Official page exceeds size limit")
            return data.decode(response.headers.get_content_charset() or "utf-8")


def collect_source(source_id: str) -> list[dict]:
    source = SOURCES[source_id]
    client = OfficialClient(source["host"])
    if source_id in EXTRA_SOURCES:
        return collect_extra(source_id, client)
    if source_id == 'newgin':
        index = source['indexes'][0]
        return parse_newgin(client.fetch(index), index)
    if source_id in {'toyomaru', 'sansei'}:
        index = source['indexes'][0]
        html = client.fetch(index)
        parser = parse_toyomaru if source_id == 'toyomaru' else parse_sansei
        rows = parser(html, index)
        for url in archive_urls(html, index, source_id):
            rows.extend(parser(client.fetch(url), url))
        return list({(p['name'], p['url']): p for p in rows}.values())
    if source_id == 'sankyo':
        url, seen, product_urls = source['indexes'][0], set(), set()
        while url:
            if url in seen or len(seen) >= 60:
                raise ValueError('SANKYO pagination loop or limit exceeded')
            seen.add(url)
            links, url = parse_sankyo_index(client.fetch(url), url)
            product_urls.update(links)
        if not product_urls:
            raise ValueError('No SANKYO product pages discovered')
        return [row for url in sorted(product_urls) for row in parse_sankyo_detail(client.fetch(url), url)]
    if source_id == 'nichidenkyo':
        index = source['indexes'][0]
        return parse_nichidenkyo(client.fetch(index), index)
    if source_id == 'nikkoso':
        products = []
        for index, kind in zip(source['indexes'], ['pachinko', 'pachislot']):
            url, seen = index, set()
            while url:
                if url in seen or len(seen) >= 60:
                    raise ValueError("Nikkoso pagination loop or page limit exceeded")
                seen.add(url)
                rows, url = parse_nikkoso(client.fetch(url), url, kind)
                products.extend(rows)
        if not products:
            raise ValueError("No industry-body products collected")
        return products
    if source_id == "kitadenshi":
        return parse_kitadenshi(*(client.fetch(url) for url in source["indexes"]))
    if source_id == 'sammy':
        return [p for url, kind in zip(source['indexes'], ['pachislot', 'pachinko']) for p in parse_sammy(client.fetch(url), url, kind)]
    if source_id == 'bellco':
        return parse_bellco(client.fetch(source['indexes'][0]), source['indexes'][0])
    url, seen, products = source["indexes"][0], set(), []
    while url:
        if url in seen or len(seen) >= 50:
            raise ValueError("Yamasa pagination loop or page limit exceeded")
        seen.add(url)
        rows, url = parse_yamasa(client.fetch(url), url)
        products.extend(rows)
    if not products:
        raise ValueError("No official products collected")
    return products


def title_key(value: str) -> str:
    value = compact(value).upper()
    value = re.sub(r"^(?:スマスロ|スマートパチスロ|パチスロ|スロット)", "", value)
    value = re.sub(r"[・･『』「」\s]", "", value).replace('〜', '~')
    romans = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7", "VIII": "8", "IX": "9", "X": "10"}
    return re.sub(r"(?<=[ぁ-んァ-ヶ一-龯])([IVX]{1,4})(?=[A-Z-]*$)", lambda m: romans.get(m[1], m[1]), value)


def compatible_title(model: str, product_name: str) -> bool:
    bt_model = compact(model).upper().startswith('LB')
    model = re.sub(r"^(?:LB|L|S)", "", compact(model).upper())
    model, title = title_key(model), title_key(product_name)
    if bt_model and title.endswith('BT') and not model.startswith(title):
        title = title[:-2]
    if (len(title) < 5 and not (len(title) >= 3 and re.search(r'\d', title))) or not model.startswith(title):
        return False
    suffix = model[len(title):]
    # A different series number or a 30-phi variant must never disappear as a suffix.
    return not suffix or re.fullmatch(r"(?:[A-Z]{2,4}|[A-Z]{1,2}[0-9]|(?:ND|YD|YE|SC)[0-9]{2}[A-Z]|SLC[0-9])", suffix) is not None


def group_title_match(machine: dict, product: dict) -> bool:
    if product.get('kind') != machine['kind'] or maker_key(machine['manufacturer']) not in product.get('makerKeys', []):
        return False
    raw, name = compact(machine['modelName']).upper(), compact(product['name']).upper()
    # Manufacturer-supplied pronunciation annotations are not version qualifiers.
    name = re.sub(r'[（(][ぁ-ん]+[）)]', '', name)
    if machine['kind'] == 'pachislot':
        # Reused historic titles do not establish a new-rule or smart-slot pair.
        announced = product.get('announcedAt')
        if announced and ((raw.startswith('L') and announced < '2022-11-01')
                          or (raw.startswith('S') and announced < '2018-02-01')):
            return False
        if name.startswith(('スマスロ', 'スマートパチスロ', 'L')) and not raw.startswith('L'):
            return False
        if re.match(r'^S(?=[ぁ-んァ-ヶ一-龯])', name) and not raw.startswith('S'):
            return False
        if raw.startswith('LB') and name.startswith('LB'):
            name = name[2:]
        elif raw.startswith(('L', 'S')) and name.startswith(raw[0]):
            name = name[1:]
        else:
            name = re.sub(r'^(?:LB|L|S)(?=[ぁ-んァ-ヶ一-龯])', '', name)
        return compatible_title(raw, name)
    # Pachinko prefixes and all numeric specification labels must match literally.
    if not raw.startswith(('P', 'E')) or not name.startswith(raw[0]):
        return False
    raw, name = title_key(raw), title_key(name)
    if len(name) < 6 or not raw.startswith(name):
        return False
    suffix = raw[len(name):]
    if not suffix:
        return True
    maker = maker_key(machine['manufacturer'])
    patterns = {
        'サミー': r'S[A-Z]{2,3}', '銀座': r'G[A-Z]{2,3}', 'タイヨーエレック': r'E[A-Z]{2,3}',
        'SANKYO': r'[A-Z]{1,2}', 'ビスティ': r'[A-Z]{1,2}', 'ジェイビー': r'-?[A-Z]{1,2}',
        '藤商事': r'F[A-Z]{2}', 'JFJ': r'J[A-Z]{2}', 'オレンジ': r'R[A-Z]{2}',
        '三洋物産': r'[AHLY][A-Z]{1,3}', 'サンスリー': r'[AHLY][A-Z]{1,3}',
        'サンセイアールアンドディ': r'(?:[A-Z]{2,3}|-[A-Z]{2})',
        'ニューギン': r'(?:[HLMN]|[HLMN][A-Z]?[0-9]{1,2}|[LMN][0-9]?-[A-Z]{1,2})',
        '豊丸産業': r'(?:[ALMV][A-Z]?[0-9]|GO[0-9]?)',
        'ディ・ライト': r'(?:[AM][A-Z]{2,3}|[AL]M?-?[A-Z]{2})',
        '七匠': r'[AC][A-Z]{2}',
        '高尾': r'[VNS][1-9][A-Z]',
        'マルホン工業': r'[A-Z]{1,2}[0-9]?',
    }
    # These letters can be meaningful specifications rather than examination codes.
    if suffix in {'LT', 'ST', 'BT', 'RUSH', 'SP', 'DX'}:
        return False
    return maker in patterns and re.fullmatch(patterns[maker], suffix) is not None


def candidate_matches(machine: dict, products: list[dict], source_id: str) -> list[dict]:
    if SOURCES[source_id].get('groupTitles'):
        return list({p['name']: p for p in products if group_title_match(machine, p)}.values())
    if SOURCES[source_id].get('exactOnly'):
        return list({compact(p['name']): p for p in products
                     if p.get('kind') == machine['kind']
                     and maker_key(machine['manufacturer']) in p.get('makerKeys', [])
                     and compact(machine['modelName']) in {compact(value) for value in p['modelNames']}}.values())
    if SOURCES[source_id].get('allManufacturers'):
        return list({p['name']: p for p in products if group_title_match(machine, p)}.values())
    if (machine["kind"] != "pachislot" and source_id != 'sammy') or compact(machine["manufacturer"]) not in SOURCES[source_id]["manufacturers"]:
        return []
    exact = [p for p in products if compact(machine["modelName"]) in {compact(m) for m in p["modelNames"]}]
    if source_id in {'sammy', 'bellco'}:
        candidates = exact or [p for p in products if group_title_match(machine, p)]
        return list({(p['name'], p['url']): p for p in candidates}.values())
    candidates = exact or ([p for p in products if compatible_title(machine["modelName"], p["name"])
                            and (not compact(machine["modelName"]).upper().startswith('L') or compact(p['name']).startswith(('スマスロ', 'スマートパチスロ')))
                            and (not compact(machine["modelName"]).upper().startswith('S') or not compact(p['name']).startswith(('スマスロ', 'スマートパチスロ')))] if source_id == "yamasa" else [])
    return list({(p["name"], p["url"]): p for p in candidates}.values())


def specification_is_ambiguous(machine: dict, product: dict, products: list[dict]) -> bool:
    if machine['kind'] != 'pachinko' or product['modelNames']:
        return False
    base, raw = title_key(product['name']), title_key(machine['modelName'])
    if base == raw:
        return False
    maker = maker_key(machine['manufacturer'])
    # "e title M3" does not tell us whether M3 is the standard or 99-ver
    # examination code. If the official list advertises both, require an exact
    # model table rather than silently assigning the unqualified standard name.
    for other in products:
        if other.get('kind') != 'pachinko' or maker not in other.get('makerKeys', []):
            continue
        other_title = title_key(other['name'])
        if not other_title.startswith(base) or other_title == base:
            continue
        qualifier = other_title[len(base):]
        if re.match(r'(?:[0-9]{2,3}VER\.?|(?:LT-?)?LIGHTVER\.?)', qualifier):
            return True
    return False


def enrich(catalog: dict, sources: dict) -> tuple[dict, dict]:
    catalog = json.loads(json.dumps(catalog, ensure_ascii=False))
    report = {"generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(), "sources": [], "matched": [], "pending": []}
    for source_id, state in sources.items():
        report["sources"].append({"id": source_id, "status": state["status"], "fetchedAt": state.get("fetchedAt"), "products": len(state.get("products", [])), "error": state.get("error"), "acquisition": state.get("acquisition", "http")})
    all_products = [product for state in sources.values() for product in state.get('products', [])]
    for machine in catalog["machines"]:
        previous_match = machine.pop("manufacturerMatch", None)
        source_ids = [sid for sid, source in SOURCES.items()
                      if source.get('allManufacturers') or source.get('dynamicManufacturers')
                      or compact(machine["manufacturer"]) in source["manufacturers"]]
        # Prefer direct manufacturer evidence. Fall back to both industry bodies
        # together, so disagreement between them cannot silently pick one title.
        matches, source_id = [], None
        for sid in source_ids:
            if SOURCES[sid].get('allManufacturers'):
                continue
            candidates = candidate_matches(machine, sources.get(sid, {}).get('products', []), sid)
            candidates = [p for p in candidates if not specification_is_ambiguous(machine, p, all_products)]
            if candidates:
                matches, source_id = candidates, sid
                break
        if not matches:
            combined = {}
            for sid in source_ids:
                if not SOURCES[sid].get('allManufacturers'):
                    continue
                for candidate in candidate_matches(machine, sources.get(sid, {}).get('products', []), sid):
                    if specification_is_ambiguous(machine, candidate, all_products):
                        continue
                    key = compact(candidate['name'])
                    if key not in combined or sources.get(sid, {}).get('status') == 'fresh':
                        combined[key] = (candidate, sid)
            matches = [item[0] for item in combined.values()]
            if len(combined) == 1:
                source_id = next(iter(combined.values()))[1]
        state = sources.get(source_id, {})
        if len(matches) != 1:
            if previous_match and (machine.get("nameOrigin") == "manufacturer" or (machine.get('nameOrigin') == 'notice' and isinstance(previous_match.get('name'), str))):
                if previous_match.get('name'):
                    machine['name'] = previous_match['name']
                    machine['nameOrigin'] = 'manufacturer'
                machine["manufacturerMatch"] = {**previous_match, "stale": True}
            report["pending"].append({"id": machine["id"], "modelName": machine["modelName"], "reason": "ambiguous" if matches else "no-confirmed-product", "candidates": [p["name"] for p in matches]})
            continue
        product = matches[0]
        if machine["nameOrigin"] == "notice":
            machine["reading"] = product["name"]
        machine["aliases"] = list(dict.fromkeys([*machine.get("aliases", []), machine["name"], machine["modelName"], *aliases_for(product["name"])]))[:30]
        machine["name"] = product["name"]
        machine["nameOrigin"] = "manufacturer"
        machine["manufacturerMatch"] = {
            "name": product['name'],
            "source": source_id, "productUrl": product["url"], "evidenceUrl": product["evidenceUrl"],
            "method": "official-model-pair" if product["modelNames"] else "unique-title-compatible",
            "fetchedAt": state.get("fetchedAt"), "stale": state.get("status") != "fresh",
        }
        report["matched"].append({"id": machine["id"], "name": product["name"], **machine["manufacturerMatch"]})
    coverage = {}
    pending_ids = {row['id'] for row in report['pending']}
    for machine in catalog['machines']:
        entry = coverage.setdefault(machine['manufacturer'], {'total': 0, 'matched': 0, 'pending': 0})
        entry['total'] += 1
        entry['pending' if machine['id'] in pending_ids else 'matched'] += 1
    report['manufacturers'] = coverage
    report["counts"] = {"matched": len(report["matched"]), "pending": len(report["pending"]), "total": len(catalog["machines"])}
    report['matchMethods'] = dict((method, sum(row['method'] == method for row in report['matched'])) for method in ['official-model-pair', 'unique-title-compatible'])
    report['displayNames'] = {
        'differentFromModel': sum(compact(row['name']) != compact(row['modelName']) for row in catalog['machines']),
        'sameAsModel': sum(compact(row['name']) == compact(row['modelName']) for row in catalog['machines']),
    }
    catalog["officialProducts"] = official_products(sources)
    report["officialProductCount"] = len(catalog["officialProducts"])
    catalog["generatedAt"] = report["generatedAt"]
    catalog["manufacturerMatching"] = {"counts": report["counts"], "reportUrl": "https://nisshins.github.io/shimazu-catalog/machine-name-match-report.json"}
    catalog["attribution"] = "参照元：福井・静岡・山形県公安委員会の検定公示、メーカー・日工組・日電協の機種情報／通称・略称には本アプリの補足を含みます。"
    return catalog, report


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path, default=Path("docs/machines.json"))
    parser.add_argument("--state", type=Path, default=Path("data/manufacturer-products.json"))
    parser.add_argument("--report", type=Path, default=Path("docs/machine-name-match-report.json"))
    args = parser.parse_args()
    previous = json.loads(args.state.read_text()) if args.state.exists() else {}
    sources = {}
    for source_id in SOURCES:
        try:
            products = collect_source(source_id)
            if not products or any(not p["name"] or len(p["name"]) > 160 or not official_url(p["url"], SOURCES[source_id]["host"]) for p in products):
                raise ValueError("Invalid official product record")
            sources[source_id] = {"products": products, "status": "fresh", "fetchedAt": dt.datetime.now(dt.timezone.utc).isoformat()}
        except Exception as error:
            # Retain last successful official names, never publish an empty replacement.
            sources[source_id] = {**previous.get(source_id, {}), "status": "stale" if previous.get(source_id, {}).get("products") else "unavailable", "error": f"{type(error).__name__}: {error}"[:500]}
        print(source_id, sources[source_id]["status"], len(sources[source_id].get("products", [])), flush=True)
    catalog, report = enrich(json.loads(args.catalog.read_text()), sources)
    save(args.state, sources)
    save(args.report, report)
    save(args.catalog, catalog)
    print(json.dumps(report["counts"]), flush=True)


if __name__ == "__main__":
    main()
