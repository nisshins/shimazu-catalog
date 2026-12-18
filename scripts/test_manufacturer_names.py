import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import match_manufacturer_names as matcher


def model(name='Ｌモンキーターン５ＣＥ', maker='山佐株式会社', kind='pachislot'):
    return {'id': 'test', 'name': name, 'reading': name, 'modelName': name,
            'manufacturer': maker, 'kind': kind, 'aliases': [], 'nameOrigin': 'notice'}


def product(name='スマスロモンキーターンⅤ', url='https://yamasa-next.co.jp/slot/monkey/', models=None):
    return {'name': name, 'url': url, 'modelNames': models or [], 'evidenceUrl': url}


def source(products, status='fresh'):
    return {'yamasa': {'products': products, 'status': status, 'fetchedAt': '2026-10-27T00:00:00Z'}}


class ManufacturerTests(unittest.TestCase):
    def test_empty_scrape_cannot_erase_previous_product_feed(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base/'catalog.json').write_text(json.dumps({'machines': [model()]}))
            (base/'state.json').write_text(json.dumps(source([product()])))
            args = ['match', '--catalog', str(base/'catalog.json'), '--state', str(base/'state.json'), '--report', str(base/'report.json')]
            with patch('sys.argv', args), patch.object(matcher, 'collect_source', return_value=[]):
                matcher.main()
            self.assertEqual(json.loads((base/'catalog.json').read_text())['machines'][0]['name'], product()['name'])
            state = json.loads((base/'state.json').read_text())['yamasa']
            self.assertEqual(state['status'], 'stale')
            self.assertEqual(len(state['products']), 1)

    def test_same_exact_model_and_sales_name_on_two_official_pages_is_one_candidate(self):
        machine = model('ｅＡフィーバー炎炎ノ消防隊２Ｙ', '株式会社三共', 'pachinko')
        row = {**product('eフィーバー炎炎ノ消防隊2 99ver.', 'https://www.sankyo-fever.jp/collection/984/', [machine['modelName']]),
               'kind': 'pachinko', 'makerKeys': ['SANKYO']}
        other = {**row, 'url': 'https://www.sankyo-fever.jp/collection/985/'}
        self.assertEqual(len(matcher.candidate_matches(machine, [row, other], 'sankyo')), 1)
        conflict = {**other, 'name': 'eフィーバー炎炎ノ消防隊2 199ver.'}
        self.assertEqual(len(matcher.candidate_matches(machine, [row, conflict], 'sankyo')), 2)

    def test_sankyo_download_failure_retains_verified_model_pairs_as_stale(self):
        machine = model('Ｌレンタル彼女ｂＫ', '株式会社 三共')
        row = {**product('Lパチスロ彼女、お借りします', 'https://www.sankyo-fever.jp/collection/1000/', [machine['modelName']]),
               'kind': 'pachislot', 'makerKeys': ['SANKYO']}
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base/'catalog.json').write_text(json.dumps({'machines': [machine]}))
            (base/'state.json').write_text(json.dumps({'sankyo': {'products': [row], 'status': 'fresh', 'fetchedAt': '2026-10-28T00:00:00Z'}}))
            args = ['match', '--catalog', str(base/'catalog.json'), '--state', str(base/'state.json'), '--report', str(base/'report.json')]
            with patch('sys.argv', args), patch.object(matcher, 'collect_source', side_effect=TimeoutError('official source unavailable')):
                matcher.main()
            result = json.loads((base/'catalog.json').read_text())['machines'][0]
            self.assertEqual(result['name'], 'Lパチスロ彼女、お借りします')
            self.assertTrue(result['manufacturerMatch']['stale'])
            self.assertEqual(result['modelName'], machine['modelName'])

    def test_encoded_variant_codes_do_not_silently_take_the_standard_title(self):
        generic = {**product('eワンパンマン2～正義執行'), 'kind': 'pachinko', 'makerKeys': ['ニューギン']}
        variant = {**generic, 'name': 'eワンパンマン2～正義執行99ver.'}
        machine = model('eワンパンマン2～正義執行N5', '株式会社ニューギン', 'pachinko')
        self.assertTrue(matcher.specification_is_ambiguous(machine, generic, [generic, variant]))
        self.assertFalse(matcher.specification_is_ambiguous(machine, {**generic, 'modelNames': [machine['modelName']]}, [generic, variant]))
        bodies = {'newgin': {'products': [generic, variant], 'status': 'fresh'},
                  'nikkoso': {'products': [generic], 'status': 'fresh'}}
        result, report = matcher.enrich({'machines': [machine]}, bodies)
        self.assertEqual(result['machines'][0]['name'], machine['modelName'])
        self.assertEqual(report['counts']['pending'], 1)  # Cannot bypass via another source.

    def test_sankyo_exact_pairs_resolve_completely_different_titles_and_keep_versions(self):
        html = '<main id="main-content"><span>ブランド：SANKYO</span><h3><button class="accordion-button">販売名(型式名) 閉じる</button></h3><div><p>Lパチスロ彼女、お借りします</p><p>(Ｌレンタル彼女ｂＫ)</p></div><h3><button class="accordion-button">販売名(型式名) 開く</button></h3><div><p>eフィーバー新作 99ver.</p><p>(ｅＡフィーバー新作Ｙ)</p></div></main>'
        rows = matcher.parse_sankyo_detail(html, 'https://www.sankyo-fever.jp/collection/1000/')
        machines = [model('Ｌレンタル彼女ｂＫ', '株式会社 三共'), model('ｅＡフィーバー新作Ｙ', '株式会社三共', 'pachinko')]
        for machine in machines:
            self.assertEqual(len(matcher.candidate_matches(machine, rows, 'sankyo')), 1)
        self.assertEqual(rows[1]['name'], 'eフィーバー新作 99ver.')
        self.assertEqual(matcher.candidate_matches(model('Ｌレンタル彼女ｂＫ', '株式会社ビスティ'), rows, 'sankyo'), [])
        self.assertEqual(matcher.candidate_matches(model('Ｌレンタル彼女ｂＫ2', '株式会社三共'), rows, 'sankyo'), [])
        self.assertEqual(matcher.candidate_matches(model('Ｌレンタル彼女ｂＫ', '株式会社三共', 'pachinko'), rows, 'sankyo'), [])
        result, _ = matcher.enrich({'machines': [machines[0]]}, {'sankyo': {'products': rows, 'status': 'fresh'}})
        self.assertEqual(result['machines'][0]['manufacturerMatch']['method'], 'official-model-pair')

    def test_sankyo_missing_brand_or_pair_fails_closed_and_old_rule_models_are_skipped(self):
        for html in ['<h1>Access check</h1>', '<main id="main-content"><span>ブランド：SANKYO</span><p>販売名と型式が消えた</p></main>']:
            with self.assertRaises(ValueError):
                matcher.parse_sankyo_detail(html, 'https://www.sankyo-fever.jp/collection/1/')
        html = '<main id="main-content"><span>ブランド：ビスティ</span><h3><button class="accordion-button">販売名(型式名)</button></h3><div><p>CR旧機種</p><p>(CR旧機種Z)</p></div></main>'
        self.assertEqual(matcher.parse_sankyo_detail(html, 'https://www.sankyo-fever.jp/collection/1/'), [])

    def test_sankyo_index_uses_only_result_cards_and_stops_before_old_rule_years(self):
        html = '<ul class="grid"><li><a class="link-machine" href="/collection/1000/"><span class="link-machine__tag">2026.09</span></a></li></ul><nav class="pagination"><a aria-label="次のページ" href="http://www.sankyo-fever.jp/collection?page=2">次</a></nav>'
        rows, next_url = matcher.parse_sankyo_index(html, 'https://www.sankyo-fever.jp/collection/')
        self.assertEqual(rows, ['https://www.sankyo-fever.jp/collection/1000/'])
        self.assertEqual(next_url, 'https://www.sankyo-fever.jp/collection?page=2')
        rows, next_url = matcher.parse_sankyo_index(html.replace('2026.09', '2017.09'), 'https://www.sankyo-fever.jp/collection/')
        self.assertEqual((rows, next_url), ([], None))
        with self.assertRaises(ValueError):
            matcher.parse_sankyo_index(html.replace('/collection/1000/', 'https://example.com/collection/1000/'), 'https://www.sankyo-fever.jp/collection/')
        with self.assertRaises(ValueError):
            matcher.parse_sankyo_index(html.replace('www.sankyo-fever.jp/collection?page=2', 'example.com/collection?page=2'), 'https://www.sankyo-fever.jp/collection/')

    def test_newgin_product_title_excludes_ad_copy_and_combined_versions(self):
        html = '<li class="mega_result_box"><p class="main_result_tag">パチンコ</p><p class="mega_result_date">2026.4.6 導入開始</p><a href="/pub/machine/elycorisrecoil/"><h3 class="mega_result_title">eリコリス・リコイル</h3></a><p class="mega_result_ex">最高の出玉体験！</p></li>'
        rows = matcher.parse_newgin(html, matcher.SOURCES['newgin']['indexes'][0])
        self.assertEqual(rows[0]['name'], 'eリコリス・リコイル')
        self.assertEqual(rows[0]['announcedAt'], '2026-04-06')
        self.assertEqual(len(matcher.candidate_matches(model('eリコリス・リコイルM3', '株式会社ニューギン', 'pachinko'), rows, 'newgin')), 1)
        self.assertEqual(matcher.candidate_matches(model('eリコリス・リコイルM3', '株式会社EXCITE', 'pachinko'), rows, 'newgin'), [])
        with self.assertRaises(ValueError):
            matcher.parse_newgin(html.replace('eリコリス・リコイル', 'P試験99ver/129ver'), matcher.SOURCES['newgin']['indexes'][0])

    def test_toyomaru_and_sansei_parse_named_cards_without_fetching_images(self):
        html = '<li><a href="/machine/2025y/ptest.html"><h2 class="contentList__title">Pテスト新機種</h2></a></li>'
        rows = matcher.parse_toyomaru(html, 'https://www.toyomaru.jp/machine/2025y/')
        self.assertEqual(rows[0]['makerKeys'], ['豊丸産業'])
        self.assertEqual(len(matcher.candidate_matches(model('Pテスト新機種V3', '豊丸産業株式会社', 'pachinko'), rows, 'toyomaru')), 1)
        html = '<div class="mainWrapper"><section class="newMachine"><ul class="cardList"><li><a href="/products23/new/index.html"></a><h4 class="title">eテスト新機種2</h4><h4 class="detail">宣伝文句</h4></li></ul></section></div>'
        rows = matcher.parse_sansei(html, 'https://www.sansei-rd.com/products/')
        self.assertEqual(rows[0]['name'], 'eテスト新機種2')
        self.assertEqual(len(matcher.candidate_matches(model('eテスト新機種2MA', '株式会社サンセイアールアンドディ', 'pachinko'), rows, 'sansei')), 1)

    def test_year_archives_are_discovered_only_on_the_expected_official_path(self):
        html = '<a href="/machine/2025y/">2025</a><a href="/machine/2019y/">旧年</a><a href="https://example.com/machine/2024y/">外部</a>'
        self.assertEqual(matcher.archive_urls(html, 'https://www.toyomaru.jp/machine/', 'toyomaru'), ['https://www.toyomaru.jp/machine/2025y/'])
        self.assertEqual(matcher.archive_urls('<a href="2025.html">2025</a>', 'https://www.sansei-rd.com/products/', 'sansei'), ['https://www.sansei-rd.com/products/2025.html'])

    def test_maker_suffixes_keep_series_numbers_and_marketed_specifications(self):
        row = {**product('eテスト新機種2'), 'kind': 'pachinko', 'makerKeys': ['JFJ']}
        self.assertTrue(matcher.group_title_match(model('eテスト新機種2JMA', '株式会社JFJ', 'pachinko'), row))
        for raw in ['eテスト新機種3JMA', 'eテスト新機種2199JMA', 'eテスト新機種2LIGHTJMA', 'eテスト新機種2LT', 'Pテスト新機種2JMA']:
            with self.subTest(model=raw):
                self.assertFalse(matcher.group_title_match(model(raw, '株式会社JFJ', 'pachinko'), row))
        row = {**row, 'name': 'eテスト新機種2 99ver.'}
        self.assertFalse(matcher.group_title_match(model('eテスト新機種2JMA', '株式会社JFJ', 'pachinko'), row))
        self.assertFalse(matcher.group_title_match(model('eテスト新機種2JMA', '株式会社藤商事', 'pachinko'), row))

    def test_smart_slot_english_titles_and_two_letter_codes_preserve_series_and_phi(self):
        row = {**product('L ToLOVEるダークネス'), 'kind': 'pachislot', 'makerKeys': ['オリンピアエステート']}
        self.assertTrue(matcher.group_title_match(model('LToLOVEるダークネスS8', '株式会社オリンピアエステート'), row))
        self.assertTrue(matcher.compatible_title('LBジャックポットCY1', 'ジャックポット'))
        self.assertFalse(matcher.compatible_title('Lテストシリーズ2SB5', 'テストシリーズ'))
        self.assertFalse(matcher.compatible_title('SテストシリーズAB-30', 'テストシリーズ'))

    def test_registered_sankyo_name_matches_only_same_legal_company(self):
        self.assertEqual(matcher.maker_key('株式会社 三共'), matcher.maker_key('株式会社SANKYO'))
        self.assertNotEqual(matcher.maker_key('株式会社ビスティ'), matcher.maker_key('株式会社SANKYO'))

    def test_historic_slot_titles_cannot_rename_smart_or_new_rule_models(self):
        row = product('パチスロ ガールズ＆パンツァー')
        row.update(kind='pachislot', makerKeys=['オリンピア'], announcedAt='2015-01-01')
        self.assertFalse(matcher.group_title_match(model('Lガールズ＆パンツァーL4', '株式会社オリンピア'), row))
        row.update(name='パチスロ新作シリーズ2', makerKeys=['山佐'])
        self.assertFalse(matcher.group_title_match(model('S新作シリーズ2XX'), row))
        row['announcedAt'] = '2026-01-01'
        self.assertTrue(matcher.group_title_match(model('L新作シリーズ2XX'), row))

    def test_retired_maker_rows_and_combined_variants_do_not_get_inferred_makers(self):
        html = '<div><div class="term-field"></div><div class="title-field"><a href="/">P過去機種</a></div></div><div><div class="term-field"><a rel="tag">株式会社三洋物産</a></div><div class="title-field"><a href="/">e試験/P試験</a></div></div>'
        rows, _ = matcher.parse_nikkoso(html, 'https://nikkoso.jp/pachinko/', 'pachinko')
        self.assertEqual(rows, [])

    def test_industry_body_discovers_a_new_manufacturer_without_configuration(self):
        html = '<dl id="dl-newcomer"><dt>2026.10.13</dt><dd><a href="https://example.com/">株式会社新メーカーが新機種、「スマスロ新作シリーズ2」を発表いたしました。</a></dd></dl>'
        index = matcher.SOURCES['nichidenkyo']['indexes'][0]
        rows = matcher.parse_nichidenkyo(html, index)
        self.assertEqual(rows[0]['url'], index)  # Never fetch external destinations.
        result, report = matcher.enrich({'machines': [model('L新作シリーズ2XX', '株式会社新メーカー')]},
                                       {'nichidenkyo': {'products': rows, 'status': 'fresh'}})
        self.assertEqual(result['machines'][0]['name'], 'スマスロ新作シリーズ2')
        self.assertEqual(result['machines'][0]['manufacturerMatch']['source'], 'nichidenkyo')
        self.assertEqual(report['manufacturers']['株式会社新メーカー']['matched'], 1)
        self.assertEqual(report['counts']['pending'], 0)

    def test_nichidenkyo_preserves_name_qualifiers_and_does_not_collapse_multiple_products(self):
        html = '<dl id="dl-newcomer"><dt>2026.10.13</dt><dd><a href="/">山佐（株）が新機種、パチスロ「ケロット」～スウィートver.～を発表いたしました。</a></dd><dd><a href="/">株式会社他社が新機種、「新作」「新作-30」を発表いたしました。</a></dd></dl>'
        rows = matcher.parse_nichidenkyo(html, matcher.SOURCES['nichidenkyo']['indexes'][0])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['name'], 'パチスロケロット～スウィートver.～')
        self.assertEqual(rows[0]['makerKeys'], ['山佐'])

    def test_nikkoso_pairs_maker_kind_title_and_follows_only_official_pagination(self):
        html = '<div><div class="term-field"><a rel="tag">株式会社藤商事</a></div><div class="title-field"><a href="https://example.com/">e新作シリーズ2</a></div></div><a class="next page-numbers" href="?page2240=2">次</a>'
        index = matcher.SOURCES['nikkoso']['indexes'][0]
        rows, next_url = matcher.parse_nikkoso(html, index, 'pachinko')
        self.assertEqual(next_url, index + '?page2240=2')
        row = model('e新作シリーズ2', '株式会社藤商事', 'pachinko')
        self.assertEqual(len(matcher.candidate_matches(row, rows, 'nikkoso')), 1)
        for name, maker, kind in [('P新作シリーズ2', '株式会社藤商事', 'pachinko'),
                                 ('e新作シリーズ2', '株式会社JFJ', 'pachinko'),
                                 ('e新作シリーズ2', '株式会社藤商事', 'pachislot')]:
            self.assertEqual(matcher.candidate_matches(model(name, maker, kind), rows, 'nikkoso'), [])
        for bad_url in ['https://example.com/?page2240=2', '/slot/?page2240=2', '?other=2', '?page2240=2&amp;page2240=3']:
            with self.subTest(url=bad_url), self.assertRaises(ValueError):
                matcher.parse_nikkoso(html.replace('?page2240=2', bad_url), index, 'pachinko')

    def test_industry_body_layout_changes_fail_closed(self):
        with self.assertRaises(ValueError):
            matcher.parse_nichidenkyo('<h1>トップ</h1>', 'https://www.nichidenkyo.or.jp/newcomer/list')
        with self.assertRaises(ValueError):
            matcher.parse_nikkoso('<div class="title-field"><a href="/">名前だけ</a></div>', 'https://nikkoso.jp/slot/', 'pachislot')

    def test_conflicting_body_titles_remain_pending_and_direct_evidence_has_priority(self):
        row = model()
        a = product('スマスロモンキーターンⅤ')
        a.update(kind='pachislot', makerKeys=['山佐'])
        b = {**a, 'name': 'スマスロ モンキーターン5'}
        bodies = {'nichidenkyo': {'products': [a], 'status': 'fresh'},
                  'nikkoso': {'products': [b], 'status': 'fresh'}}
        result, report = matcher.enrich({'machines': [row]}, bodies)
        self.assertEqual(result['machines'][0]['name'], row['name'])
        self.assertEqual(report['pending'][0]['reason'], 'ambiguous')
        result, _ = matcher.enrich({'machines': [row]}, {**bodies, **source([product()])})
        self.assertEqual(result['machines'][0]['manufacturerMatch']['source'], 'yamasa')

    def test_equivalent_body_titles_choose_fresh_evidence_and_do_not_duplicate_candidates(self):
        a = product()
        a.update(kind='pachislot', makerKeys=['山佐'])
        bodies = {'nichidenkyo': {'products': [a], 'status': 'fresh'},
                  'nikkoso': {'products': [{**a, 'name': 'スマスロ モンキーターンⅤ'}], 'status': 'stale'}}
        result, report = matcher.enrich({'machines': [model()]}, bodies)
        self.assertEqual(report['counts']['matched'], 1)
        self.assertFalse(result['machines'][0]['manufacturerMatch']['stale'])

    def test_sammy_json_keeps_actual_maker_and_kind_and_skips_unknown_maker(self):
        data = json.dumps({'products': [
            {'title': 'スマスロ 新作シリーズ2', 'maker': 'ロデオ', 'url': '/japanese/product/pachislot/new/'},
            {'title': '旧機種', 'maker': '', 'url': '/legacy/'},
        ]})
        rows = matcher.parse_sammy(data, 'https://new.sammy.co.jp/assets/js/slot.json', 'pachislot')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['makerKeys'], ['ロデオ'])
        self.assertEqual(len(matcher.candidate_matches(model('L新作シリーズ2XX', '株式会社ロデオ'), rows, 'sammy')), 1)
        self.assertEqual(matcher.candidate_matches(model('L新作シリーズ2XX', '株式会社銀座'), rows, 'sammy'), [])

    def test_sammy_pachinko_does_not_mix_prefix_or_numeric_specs(self):
        row = product('e北斗の拳激闘', 'https://new.sammy.co.jp/japanese/product/pachinko/new/')
        row.update(kind='pachinko', makerKeys=['銀座'])
        self.assertEqual(len(matcher.candidate_matches(model('e北斗の拳激闘GRED', '株式会社銀座', 'pachinko'), [row], 'sammy')), 1)
        self.assertEqual(matcher.candidate_matches(model('P北斗の拳激闘GRED', '株式会社銀座', 'pachinko'), [row], 'sammy'), [])
        row['name'] = 'e北斗の拳激闘119'
        self.assertEqual(matcher.candidate_matches(model('e北斗の拳激闘199GRED', '株式会社銀座', 'pachinko'), [row], 'sammy'), [])

    def test_regular_slot_never_takes_a_smart_slot_title(self):
        row = product('スマスロ新作シリーズ2', 'https://new.sammy.co.jp/product/new/')
        row.update(kind='pachislot', makerKeys=['サミー'])
        self.assertFalse(matcher.group_title_match(model('S新作シリーズ2XX', 'サミー株式会社'), row))

    def test_bellco_logo_identifies_manufacturer_instead_of_distributor(self):
        html = '<li class="c-archive03__item"><div class="is-name">L新作シリーズ2</div><div class="is-logo"><img alt="yama"></div><a href="/products/slot/new/">詳細</a></li>'
        rows = matcher.parse_bellco(html, 'https://www.s-bellco.co.jp/products/slot/')
        self.assertEqual(rows[0]['makerKeys'], ['ヤーマ'])
        self.assertEqual(len(matcher.candidate_matches(model('L新作シリーズ2XX', '株式会社ヤーマ'), rows, 'bellco')), 1)
        self.assertEqual(matcher.candidate_matches(model('L新作シリーズ2XX', 'ベルコ株式会社'), rows, 'bellco'), [])

    def test_bad_new_source_schema_is_rejected(self):
        with self.assertRaises(ValueError):
            matcher.parse_sammy('{"products":[]}', 'https://new.sammy.co.jp/assets/js/slot.json', 'pachislot')
        with self.assertRaises(ValueError):
            matcher.parse_bellco('<h1>アクセス制限</h1>', 'https://www.s-bellco.co.jp/products/slot/')

    def test_archive_removal_keeps_last_verified_name_after_notice_rebuild(self):
        row = model()
        row['manufacturerMatch'] = {'source': 'yamasa', 'name': 'スマスロモンキーターンⅤ', 'productUrl': 'https://yamasa-next.co.jp/slot/monkey/'}
        result, report = matcher.enrich({'machines': [row]}, source([]))
        self.assertEqual(result['machines'][0]['name'], 'スマスロモンキーターンⅤ')
        self.assertTrue(result['machines'][0]['manufacturerMatch']['stale'])
        self.assertEqual(report['counts']['matched'], 0)
        self.assertEqual(report['counts']['pending'], 1)

    def test_exact_model_pair_joins_only_same_official_product_slug(self):
        products = '<a class="slot-link_arealink" href="/slot/test/">新しい商品名</a>'
        notices = '<a class="slot-kentei-link" href="/slot-kentei/test/"><h2 class="slot-kentei-link_title">S試験KK</h2></a>'
        result = matcher.parse_kitadenshi(products, notices)
        self.assertEqual(result[0]['name'], '新しい商品名')
        self.assertEqual(result[0]['modelNames'], ['S試験KK'])
        self.assertEqual(result[0]['url'], 'https://www.kitadenshi.co.jp/slot/test/')
        with self.assertRaises(ValueError):
            matcher.parse_kitadenshi(products, notices.replace('/test/', '/other/'))

    def test_new_yamasa_product_is_discovered_without_a_title_dictionary(self):
        html = '<li class="machine"><p class="name">スマスロ新作シリーズ2</p><a class="site" href="/slot/new/">製品</a></li><a class="next page-numbers" href="/slots?paged=2">次へ</a>'
        rows, next_url = matcher.parse_yamasa(html, 'https://yamasa-next.co.jp/slots')
        self.assertEqual(rows[0]['name'], 'スマスロ新作シリーズ2')
        self.assertEqual(next_url, 'https://yamasa-next.co.jp/slots?paged=2')
        self.assertEqual(len(matcher.candidate_matches(model('Ｌ新作シリーズ２ＡＺ'), rows, 'yamasa')), 1)

    def test_external_pagination_is_rejected(self):
        html = '<li class="machine"><p class="name">新作</p><a class="site" href="/slot/new/">製品</a></li><a class="next page-numbers" href="https://example.com/slots?paged=2">次へ</a>'
        with self.assertRaises(ValueError):
            matcher.parse_yamasa(html, 'https://yamasa-next.co.jp/slots')

    def test_homepage_redirect_cannot_be_mistaken_for_a_product_list(self):
        with self.assertRaises(ValueError):
            matcher.parse_yamasa('<h1>公式トップページ</h1>', 'https://yamasa-next.co.jp/slots')

    def test_legacy_external_product_link_uses_official_index_as_evidence(self):
        html = '<li class="machine"><p class="name">スマスロ試験シリーズ</p><a class="site" href="http://legacy.example/">製品</a></li>'
        rows, _ = matcher.parse_yamasa(html, 'https://yamasa-next.co.jp/slots?paged=2')
        self.assertEqual(rows[0]['url'], 'https://yamasa-next.co.jp/slots?paged=2')

    def test_bt_label_requires_bt_model_prefix(self):
        self.assertTrue(matcher.compatible_title('LBケロット5ND05H', 'スマスロケロット5BT'))
        self.assertFalse(matcher.compatible_title('Lケロット5ND05H', 'スマスロケロット5BT'))

    def test_roman_series_number_and_examination_suffix(self):
        self.assertTrue(matcher.compatible_title('Ｌモンキーターン５ＣＥ', 'スマスロモンキーターンⅤ'))
        self.assertTrue(matcher.compatible_title('ＬモンキーターンＲＥＤＳＣ０４Ｈ', 'スマスロモンキーターンRED'))
        self.assertFalse(matcher.compatible_title('ＬモンキーターンＲＥＤＳＣ０４Ｈ', 'スマスロモンキーターンⅤ'))

    def test_different_series_and_30_phi_variants_are_not_removed_as_codes(self):
        self.assertFalse(matcher.compatible_title('Lテストシリーズ3AA', 'スマスロテストシリーズ2'))
        self.assertFalse(matcher.compatible_title('SテストシリーズAB-30', 'パチスロテストシリーズ'))
        self.assertFalse(matcher.compatible_title('Lテストシリーズ2AB', 'パチスロテストシリーズ'))
        self.assertFalse(matcher.compatible_title('SニューパルサーSP3CC', 'ニューパルサー'))

    def test_wrong_manufacturer_and_pachinko_are_never_matched(self):
        self.assertEqual(matcher.candidate_matches(model(maker='他社'), [product()], 'yamasa'), [])
        self.assertEqual(matcher.candidate_matches(model(kind='pachinko'), [product()], 'yamasa'), [])

    def test_kitadenshi_never_uses_title_guessing(self):
        rows = [product('テストシリーズ', 'https://www.kitadenshi.co.jp/slot/test/', ['S別機種KK'])]
        self.assertEqual(matcher.candidate_matches(model('SテストシリーズKK', '株式会社北電子'), rows, 'kitadenshi'), [])

    def test_unique_match_keeps_identity_raw_model_and_existing_aliases(self):
        row = model()
        row['aliases'] = ['モンキー5']
        result, report = matcher.enrich({'machines': [row]}, source([product()]))
        matched = result['machines'][0]
        self.assertEqual(matched['name'], 'スマスロモンキーターンⅤ')
        self.assertEqual(matched['modelName'], row['modelName'])
        self.assertEqual(matched['id'], row['id'])
        self.assertTrue(set(row['aliases']).issubset(matched['aliases']))
        self.assertIn(row['modelName'], matched['aliases'])
        self.assertEqual(row['nameOrigin'], 'notice')  # Input is not mutated.
        self.assertEqual(report['counts'], {'matched': 1, 'pending': 0, 'total': 1})

    def test_ambiguous_candidates_remain_pending(self):
        rows = [product(), product('スマスロ モンキーターンⅤ', 'https://yamasa-next.co.jp/slot/other/')]
        result, report = matcher.enrich({'machines': [model()]}, source(rows))
        self.assertEqual(result['machines'][0]['name'], 'Ｌモンキーターン５ＣＥ')
        self.assertEqual(report['pending'][0]['reason'], 'ambiguous')

    def test_unknown_products_and_unsupported_makers_remain_unchanged(self):
        rows = [model('L未発表機種XX'), model(maker='他社')]
        result, report = matcher.enrich({'machines': rows}, source([product()]))
        self.assertEqual([r['name'] for r in result['machines']], [r['name'] for r in rows])
        self.assertEqual(len(report['pending']), 2)

    def test_cached_source_is_marked_stale_not_as_a_fresh_confirmation(self):
        result, _ = matcher.enrich({'machines': [model()]}, source([product()], 'stale'))
        self.assertTrue(result['machines'][0]['manufacturerMatch']['stale'])

    def test_failed_download_retains_last_successful_products(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base/'catalog.json').write_text(json.dumps({'machines': [model()]}))
            (base/'state.json').write_text(json.dumps(source([product()])))
            args = ['match', '--catalog', str(base/'catalog.json'), '--state', str(base/'state.json'), '--report', str(base/'report.json')]
            with patch('sys.argv', args), patch.object(matcher, 'collect_source', side_effect=TimeoutError('timeout')):
                matcher.main()
            result = json.loads((base/'catalog.json').read_text())
            self.assertEqual(result['machines'][0]['name'], 'スマスロモンキーターンⅤ')
            self.assertTrue(result['machines'][0]['manufacturerMatch']['stale'])
            self.assertEqual(json.loads((base/'state.json').read_text())['yamasa']['status'], 'stale')


if __name__ == '__main__':
    unittest.main()
