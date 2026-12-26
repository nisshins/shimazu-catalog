import unittest
from copy import deepcopy
from unittest.mock import patch

import build_notice_catalog as catalog


class Page:
    def __init__(self, rows):
        self.rows = rows

    def extract_text(self):
        return "検定遊技機一覧表（福井県公安委員会）"

    def extract_tables(self):
        return [[['番号', '申請者', '種類', '型式名', '製造業者名', '検定番号', '公示日']] + self.rows]


class Pdf:
    def __init__(self, rows):
        self.pages = [Page(rows)]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


class CatalogTests(unittest.TestCase):
    row = ['1', '株式会社試験', '回胴式遊技機', 'Ｌテスト\nＡ１', '申請者に同じ', '６Ｓ０００１', '令和８年１０月２３日']
    url = f"https://{catalog.HOST}{catalog.PDF_PREFIX}test.pdf"

    def parse(self, rows):
        with patch.object(catalog.pdfplumber, 'open', return_value=Pdf(rows)):
            return catalog.parse_pdf(b'pdf', self.url)

    def test_wrapped_names_and_date_are_preserved(self):
        row = self.parse([self.row])[0]
        self.assertEqual(row['modelName'], 'ＬテストＡ１')
        self.assertEqual(row['manufacturer'], '株式会社試験')
        self.assertEqual(row['noticeDate'], '2026-10-23')
        self.assertNotIn('releasedOn', row)

    def test_missing_rows_fail_instead_of_silently_publishing(self):
        second = [*self.row]
        second[0] = '3'
        with self.assertRaises(ValueError):
            self.parse([self.row, second])

    def test_shizuoka_uses_examination_date_and_wrapped_approval(self):
        row = [*self.row]
        row[5] = '第６Ｓ０００１号'
        with patch.object(catalog.pdfplumber, 'open', return_value=Pdf([row])):
            result = catalog.parse_pdf(b'pdf', 'https://www.pref.shizuoka.jp/test.pdf')[0]
        self.assertEqual(result['examinedOn'], '2026-10-23')
        self.assertNotIn('noticeDate', result)
        self.assertEqual(result['approvalNumber'], '6S0001')

    def test_yamagata_does_not_collect_applicant_address_or_representative(self):
        page = Page([])
        page.extract_text = lambda: '公 示 令和８年10月22日 山形県公安委員会'
        page.extract_tables = lambda: [[['住所付き申請者', '代表者氏名', '回胴式遊技機', 'Ｌテスト\nＡ１', '株式会社試\n験', '第６Ｓ０００１号', '３年間']]]
        pdf = Pdf([])
        pdf.pages = [page]
        with patch.object(catalog.pdfplumber, 'open', return_value=pdf):
            result = catalog.parse_pdf(b'pdf', 'https://www.pref.yamagata.jp/test.pdf')[0]
        self.assertEqual(result['noticeDate'], '2026-10-22')
        self.assertEqual(result['manufacturer'], '株式会社試験')
        self.assertNotIn('代表者氏名', str(result))
        self.assertNotIn('住所付き申請者', str(result))

    def yamagata_pdf(self, pages, dates=None):
        header = ['申請者の氏名又は名称及び住所', '代表者の氏名(法人の場合)', '型式の概要', None, None, '検定番号', '有効期間']
        kind_header = [None, None, '遊技機の種類', '型式名', '製造業者名', None, None]
        pdf = Pdf([])
        pdf.pages = []
        for i, rows in enumerate(pages):
            page = Page(rows)
            date = dates[i] if dates else '令和８年12月24日'
            page.extract_text = lambda date=date: f'公 示 {date} 山形県公安委員会'
            page.extract_tables = lambda rows=rows: [[header[:], kind_header[:]] + deepcopy(rows)]
            pdf.pages.append(page)
        return pdf

    def parse_yamagata(self, pdf):
        with patch.object(catalog.pdfplumber, 'open', return_value=pdf):
            return catalog.parse_pdf(b'pdf', 'https://www.pref.yamagata.jp/documents/5667/test.pdf')

    def yamagata_rows(self):
        return [['申請者', '代表者', '回胴式遊技機', f'Lテスト{i}', '株式会社試験', f'6S{i:04d}', '３年間']
                for i in range(1, 7)]

    def test_yamagata_blank_final_template_retains_all_six_records(self):
        pdf = self.yamagata_pdf([self.yamagata_rows(), [[None]*7, ['  ']*7]])
        result = self.parse_yamagata(pdf)
        self.assertEqual(len(result), 6)
        self.assertEqual([r['sourcePage'] for r in result], [1]*6)

    def test_yamagata_missing_first_page_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No machine rows found on page 1'):
            self.parse_yamagata(self.yamagata_pdf([[[None]*7], self.yamagata_rows()]))

    def test_yamagata_blank_middle_page_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No machine rows found on page 2'):
            self.parse_yamagata(self.yamagata_pdf([self.yamagata_rows(), [[None]*7], self.yamagata_rows()]))

    def test_yamagata_nonempty_malformed_final_row_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Unrecognized Yamagata row'):
            self.parse_yamagata(self.yamagata_pdf([self.yamagata_rows(), [[None, None, None, 'L不完全', None, None, None]]]))

    def test_yamagata_changed_date_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No machine rows found on page 2'):
            self.parse_yamagata(self.yamagata_pdf([self.yamagata_rows(), [[None]*7]],
                                                 ['令和８年12月24日', '令和８年12月25日']))

    def test_yamagata_changed_header_is_rejected(self):
        pdf = self.yamagata_pdf([self.yamagata_rows(), [[None]*7]])
        rows = pdf.pages[1].extract_tables()[0]
        rows[1][3] = '別の列'
        pdf.pages[1].extract_tables = lambda: [rows]
        with self.assertRaisesRegex(ValueError, 'No machine rows found on page 2'):
            self.parse_yamagata(pdf)

    def test_yamagata_malformed_empty_template_width_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No machine rows found on page 2'):
            self.parse_yamagata(self.yamagata_pdf([self.yamagata_rows(), [[None]*6]]))

    def test_yamagata_header_only_page_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No machine rows found on page 2'):
            self.parse_yamagata(self.yamagata_pdf([self.yamagata_rows(), []]))

    def test_yamagata_empty_document_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No machine rows found on page 1'):
            self.parse_yamagata(self.yamagata_pdf([[[None]*7]]))

    def test_non_yamagata_empty_final_page_is_rejected(self):
        pdf = Pdf([self.row])
        pdf.pages.append(Page([]))
        with patch.object(catalog.pdfplumber, 'open', return_value=pdf):
            with self.assertRaisesRegex(ValueError, 'No machine rows found on page 2'):
                catalog.parse_pdf(b'pdf', self.url)

    def test_broken_layout_is_rejected(self):
        with self.assertRaises(ValueError):
            self.parse([self.row[:-1]])

    def test_official_category_typo_keeps_provenance(self):
        wrong = [*self.row]
        wrong[2] = 'ぱちんこ'
        row = self.parse([wrong])[0]
        self.assertEqual(row['kind'], 'pachislot')
        self.assertEqual(row['noticeKind'], 'ぱちんこ')
        self.assertEqual(row['classificationBasis'], 'model-prefix')

    def test_overrides_match_whole_model_and_manufacturer(self):
        rows = self.parse([self.row])
        other = {**deepcopy(rows[0]), 'id': 'other', 'modelName': 'ＬテストＡ２'}
        overrides = [{'manufacturer': '株式会社試験', 'modelName': 'Lテスト A1', 'name': 'テスト', 'reading': 'てすと', 'aliases': ['試験機']}]
        updated = catalog.apply_overrides(rows + [other], overrides)
        self.assertEqual(updated[0]['name'], 'テスト')
        self.assertEqual(updated[0]['modelName'], 'ＬテストＡ１')
        self.assertEqual(updated[1]['name'], 'LテストA1')
        self.assertEqual(updated[0]['nameOrigin'], 'curated')

    def test_previous_notices_survive_archive_rotation_and_deduplicate(self):
        row = self.parse([self.row])[0]
        previous = {'machines': [row]}
        result = catalog.build_catalog([[row]], previous, [], [])
        self.assertEqual(len(result['machines']), 1)
        result = catalog.build_catalog([], previous, [], [])
        self.assertEqual(result['machines'][0]['id'], row['id'])
        with self.assertRaises(ValueError):
            catalog.build_catalog([], {}, [], [])

    def test_discovery_excludes_non_notice_pdf_and_external_hosts(self):
        parser = catalog.NoticeLinks()
        parser.feed('<a href="./yuugikikenteikouji_d/fil/test.pdf">公示</a><a href="https://elsewhere.test/a.pdf">別サイト</a><a href="./other.pdf">その他</a>')
        self.assertEqual(parser.links, [self.url])

    def test_robots_wildcards_are_honored(self):
        robots = '\ufeffUser-agent: ndl-japan\nAllow: /\n\nUser-agent: *\nDisallow: /*koji_*.pdf$'
        self.assertTrue(catalog.robots_allowed(robots, self.url))
        self.assertFalse(catalog.robots_allowed(robots, f'https://{catalog.HOST}/koji_private.pdf'))
        self.assertFalse(catalog.robots_allowed('User-agent: *\nDisallow: /', self.url))


if __name__ == '__main__':
    unittest.main()
