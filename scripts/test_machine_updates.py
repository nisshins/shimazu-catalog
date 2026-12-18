import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_notice_catalog as notices
import match_manufacturer_names as names
import refresh_notice_sources as refresh
from track_machine_updates import retain_names_on_failure, summary, track


def machine(mid='future', model='L未来シリーズ2AA', name=None):
    return {'id': mid, 'name': name or model, 'reading': model, 'modelName': model,
            'manufacturer': '株式会社新メーカー', 'kind': 'pachislot', 'aliases': [], 'nameOrigin': 'notice',
            'sourceUrl': f'https://{notices.HOST}{notices.PDF_PREFIX}future.pdf', 'sourcePage': 1,
            'noticeDate': '2026-10-28', 'approvalNumber': '6S9999'}


def feed(include_new=False):
    old = '<dt>2026.10.01</dt><dd><a href="/old/">株式会社新メーカーが新機種、「スマスロ既存シリーズ2」を発表いたしました。</a></dd>'
    new = '<dt>2026.10.29</dt><dd><a href="/new/">株式会社新メーカーが新機種、「スマスロ未来シリーズ2」を発表いたしました。</a></dd>' if include_new else ''
    with patch.object(names.OfficialClient, 'fetch', side_effect=lambda url, **kwargs: '' if url.endswith('/robots.txt') else '<dl id="dl-newcomer">'+old+new+'</dl>'):
        products = names.collect_source('nichidenkyo')
    return {'nichidenkyo': {'products': products, 'status': 'fresh', 'fetchedAt': '2026-10-29T00:00:00Z'}}


class NewMachineAutomationTests(unittest.TestCase):
    def test_unregistered_model_is_discovered_waits_and_gets_named_on_later_product_publication(self):
        # No entry in an override table or manufacturer allowlist is added.
        baseline = notices.build_catalog([[machine('old', 'L既存シリーズ2AA')]], {}, [], [])
        first, report = names.enrich(baseline, feed())
        state, run = track(first, report, {}, now='2026-10-27T00:00:00Z')
        self.assertTrue(run['bootstrap'])
        self.assertEqual(run['newModels'], [])  # Existing catalog is not a new-model alert.

        discovered = notices.build_catalog([[machine()]], first, [], [])
        waiting, report = names.enrich(discovered, feed())
        state, run = track(waiting, report, state, now='2026-10-28T00:00:00Z')
        self.assertEqual(run['newModels'], ['future'])
        self.assertEqual(state['models']['future']['status'], 'awaiting-product-name')
        self.assertEqual(next(row for row in waiting['machines'] if row['id'] == 'future')['name'], 'L未来シリーズ2AA')

        named, report = names.enrich(waiting, feed(include_new=True))
        state, run = track(named, report, state, now='2026-10-29T00:00:00Z')
        row = next(row for row in named['machines'] if row['id'] == 'future')
        self.assertEqual(row['name'], 'スマスロ未来シリーズ2')
        self.assertEqual(row['modelName'], 'L未来シリーズ2AA')
        self.assertEqual(run['newlyNamed'], ['future'])
        self.assertEqual(state['models']['future']['firstSeenAt'], '2026-10-28T00:00:00Z')
        self.assertIn('スマスロ未来シリーズ2', summary(state, run))

        state, run = track(named, report, state, now='2026-10-30T00:00:00Z')
        self.assertEqual(run['newlyNamed'], [])
        self.assertEqual(run['newModels'], [])
        self.assertEqual(state['models']['future']['checks'], 3)

    def test_product_announced_before_notice_is_named_on_first_discovery(self):
        first, report = names.enrich({'machines': [machine('old', 'L既存シリーズ2AA')]}, feed())
        state, _ = track(first, report, {})
        updated, report = names.enrich(notices.build_catalog([[machine()]], first, [], []), feed(True))
        state, run = track(updated, report, state)
        self.assertEqual(run['newModels'], ['future'])
        self.assertEqual(run['newlyNamed'], ['future'])

    def test_reissued_notice_keeps_verified_name_when_product_disappears(self):
        first, _ = names.enrich(notices.build_catalog([[machine()]], {}, [], []), feed(True))
        rebuilt = notices.build_catalog([[machine()]], first, [], [])
        self.assertIn('manufacturerMatch', rebuilt['machines'][0])
        result, report = names.enrich(rebuilt, feed(False))
        self.assertEqual(result['machines'][0]['name'], 'スマスロ未来シリーズ2')
        self.assertTrue(result['machines'][0]['manufacturerMatch']['stale'])
        self.assertEqual(report['counts']['pending'], 1)

    def test_matching_process_failure_cannot_publish_raw_names_over_verified_names(self):
        first, report = names.enrich(notices.build_catalog([[machine()]], {}, [], []), feed(True))
        state, _ = track(first, report, {}, now='2026-10-28T00:00:00Z')
        rebuilt = notices.build_catalog([[machine()]], first, [], [])
        restored = retain_names_on_failure(rebuilt)
        self.assertEqual(restored['machines'][0]['name'], 'スマスロ未来シリーズ2')
        self.assertEqual(rebuilt['machines'][0]['name'], 'L未来シリーズ2AA')  # Pure helper.
        state, run = track(restored, report, state, names_ok=False, now='2026-10-29T00:00:00Z')
        self.assertFalse(run['healthy'])
        self.assertEqual(run['newlyNamed'], [])
        self.assertEqual(state['models']['future']['lastCheckedAt'], '2026-10-28T00:00:00Z')
        self.assertEqual(state['models']['future']['lastConfirmedAt'], '2026-10-28T00:00:00Z')
        self.assertEqual(state['models']['future']['status'], 'cached-name')

    def test_notice_outage_does_not_stop_later_naming_of_known_models(self):
        waiting, report = names.enrich({'machines': [machine()]}, feed(False))
        state, _ = track(waiting, report, {})
        updated, report = names.enrich(waiting, feed(True))
        _, run = track(updated, report, state, notice_ok=False)
        self.assertEqual(run['newlyNamed'], ['future'])
        self.assertFalse(run['healthy'])
        self.assertEqual(updated['machines'][0]['name'], 'スマスロ未来シリーズ2')

    def test_cached_products_do_not_count_as_newly_confirmed_future_names(self):
        waiting, report = names.enrich({'machines': [machine()]}, feed(False))
        state, _ = track(waiting, report, {})
        cached = feed(True)
        cached['nichidenkyo']['status'] = 'stale'
        updated, report = names.enrich(waiting, cached)
        state, run = track(updated, report, state)
        self.assertEqual(run['newlyNamed'], [])
        self.assertEqual(state['models']['future']['status'], 'cached-name')
        self.assertIn('nichidenkyo', run['unavailableSources'])
        self.assertFalse(run['healthy'])

    def test_notice_sources_are_independent_and_successful_updates_are_retained(self):
        calls = []
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)/'machines.json'
            output.write_text(json.dumps({'machines': [machine('old')]}))
            def runner(command, **kwargs):
                source = command[command.index('--source-index')+1]
                calls.append(source)
                if len(calls) == 1:
                    return subprocess.CompletedProcess(command, 1, '', 'temporarily unavailable')
                data = json.loads(output.read_text())
                data['machines'].append(machine('new-'+str(len(calls))))
                output.write_text(json.dumps(data))
                return subprocess.CompletedProcess(command, 0, 'updated', '')
            result = refresh.refresh(output, Path(folder)/'cache', Path(folder)/'overrides.json', runner=runner)
            self.assertEqual(len(calls), len(notices.SOURCES))
            self.assertFalse(result['healthy'])
            self.assertEqual([row['status'] for row in result['sources']], ['failed', 'fresh', 'fresh'])
            self.assertEqual({r['id'] for r in json.loads(output.read_text())['machines']}, {'old', 'new-2', 'new-3'})

    def test_notice_timeout_still_attempts_remaining_sources(self):
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            if len(calls) == 1:
                raise subprocess.TimeoutExpired(command, 900)
            return subprocess.CompletedProcess(command, 0, '', '')
        result = refresh.refresh(Path('unused'), Path('cache'), Path('overrides'), runner=runner)
        self.assertEqual(len(calls), 3)
        self.assertEqual(result['sources'][-1]['status'], 'fresh')


if __name__ == '__main__':
    unittest.main()
