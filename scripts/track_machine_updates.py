#!/usr/bin/env python3
"""Track newly discovered models and later automatic naming across scheduled runs."""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
from pathlib import Path

from build_notice_catalog import compact
from match_manufacturer_names import save


def retain_names_on_failure(catalog: dict) -> dict:
    catalog = copy.deepcopy(catalog)
    for row in catalog['machines']:
        hint = row.get('manufacturerMatch', {})
        if row.get('nameOrigin') == 'notice' and hint.get('name'):
            row.update(name=hint['name'], reading=hint['name'], nameOrigin='manufacturer')
            row['manufacturerMatch'] = {**hint, 'stale': True}
    return catalog


def track(catalog: dict, report: dict, previous: dict, *, notice_ok=True, names_ok=True, now=None) -> tuple[dict, dict]:
    now = now or dt.datetime.now(dt.timezone.utc).isoformat()
    initialized = previous.get('version') == 1
    records = dict(previous.get('models', {}))
    confirmed = {row['id'] for row in report.get('matched', []) if not row.get('stale')} if names_ok else set()
    discovered, newly_named, renamed = [], [], []
    pending, cached = [], []
    for machine in catalog['machines']:
        mid = machine['id']
        old = records.get(mid, {})
        is_new = initialized and not old
        has_name = compact(machine['name']) != compact(machine['modelName'])
        status = ('manual-name' if machine.get('nameOrigin') == 'curated' else
                  'named' if has_name and mid in confirmed else
                  'cached-name' if has_name else 'awaiting-product-name')
        record = {**old, 'id': mid, 'manufacturer': machine['manufacturer'], 'modelName': machine['modelName'],
                  'displayName': machine['name'], 'status': status,
                  'firstSeenAt': old.get('firstSeenAt', now), 'lastSeenAt': now,
                  'discoveredAfterBootstrap': old.get('discoveredAfterBootstrap', is_new)}
        if names_ok:
            record['lastCheckedAt'] = now
            record['checks'] = old.get('checks', 0) + 1
        if status == 'named' and names_ok:
            record['firstNamedAt'] = old.get('firstNamedAt', now)
            record['lastConfirmedAt'] = now
            if initialized and old.get('status') not in {'named', 'manual-name', 'cached-name'}:
                newly_named.append(mid)
            elif old and old.get('displayName') != machine['name']:
                renamed.append(mid)
        if is_new:
            discovered.append(mid)
        if status == 'awaiting-product-name':
            pending.append(mid)
        if status == 'cached-name':
            cached.append(mid)
        records[mid] = record
    stale_sources = [row['id'] for row in report.get('sources', []) if row.get('status') != 'fresh']
    fresh_sources = [row['id'] for row in report.get('sources', []) if row.get('status') == 'fresh'] if names_ok else []
    healthy = notice_ok and names_ok and bool(fresh_sources)
    run = {'checkedAt': now, 'bootstrap': not initialized, 'noticeRefreshSucceeded': notice_ok,
           'nameRefreshSucceeded': names_ok, 'healthy': healthy, 'freshSources': fresh_sources,
           'unavailableSources': stale_sources, 'newModels': discovered, 'newlyNamed': newly_named,
           'renamed': renamed, 'pending': pending, 'cachedNames': cached,
           'counts': {'newModels': len(discovered), 'newlyNamed': len(newly_named), 'renamed': len(renamed),
                      'pending': len(pending), 'cachedNames': len(cached)}}
    return {'version': 1, 'initializedAt': previous.get('initializedAt', now), 'models': records, 'lastRun': run}, run


def summary(state: dict, run: dict) -> str:
    counts = run['counts']
    lines = ['## 新機種・通称の自動追従', '',
             f"新規型式 {counts['newModels']} / 今回初めて自動命名 {counts['newlyNamed']} / 名称更新 {counts['renamed']}",
             f"商品名待ち {counts['pending']} / 前回名を保持 {counts['cachedNames']}", '',
             f"公示取得: {'成功' if run['noticeRefreshSucceeded'] else '失敗（前回カタログを保持）'}",
             f"通称照合: {'成功' if run['nameRefreshSucceeded'] else '失敗（再確認できていません）'}", '',
             '取得失敗・前回値を利用: ' + (', '.join(run['unavailableSources']) or 'なし'), '']
    waiting = [mid for mid in run['pending'] if state['models'][mid]['discoveredAfterBootstrap']]
    selected = list(dict.fromkeys(run['newModels'] + run['newlyNamed'] + run['renamed'] + waiting))
    if selected:
        lines += ['| 型式 | 現在の表示名 | 状態 | 初回検出 |', '|---|---|---|---|']
        for mid in selected[:100]:
            row = state['models'][mid]
            escape = lambda value: str(value).replace('|', '\\|').replace('\n', ' ').replace('<', '&lt;')
            lines.append('| ' + ' | '.join(escape(row[key]) for key in ['modelName', 'displayName', 'status', 'firstSeenAt']) + ' |')
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--catalog', type=Path, default=Path('docs/machines.json'))
    parser.add_argument('--report', type=Path, default=Path('docs/machine-name-match-report.json'))
    parser.add_argument('--state', type=Path, default=Path('data/machine-name-lifecycle.json'))
    parser.add_argument('--run-report', type=Path, default=Path('docs/machine-update-status.json'))
    parser.add_argument('--notice-result', choices=['success', 'failure'], default='success')
    parser.add_argument('--names-result', choices=['success', 'failure'], default='success')
    args = parser.parse_args()
    previous = json.loads(args.state.read_text()) if args.state.exists() else {}
    report = json.loads(args.report.read_text()) if args.report.exists() else {}
    catalog = json.loads(args.catalog.read_text())
    if args.names_result == 'failure':
        catalog = retain_names_on_failure(catalog)
        save(args.catalog, catalog)
    state, run = track(catalog, report, previous,
                       notice_ok=args.notice_result == 'success', names_ok=args.names_result == 'success')
    save(args.state, state)
    save(args.run_report, run)
    markdown = summary(state, run)
    summary_file = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary_file:
        with open(summary_file, 'a', encoding='utf-8') as output:
            output.write(markdown)
    if run['unavailableSources']:
        print('::warning::Official sources not refreshed: ' + ', '.join(run['unavailableSources']))
    print(markdown)


if __name__ == '__main__':
    main()
