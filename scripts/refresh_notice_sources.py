#!/usr/bin/env python3
"""Refresh each official notice source independently; retain successful updates."""
from __future__ import annotations

import argparse
import datetime as dt
import subprocess
import sys
from pathlib import Path

from build_notice_catalog import SOURCES
from match_manufacturer_names import save


def refresh(output: Path, cache: Path, overrides: Path, *, runner=subprocess.run) -> dict:
    results = []
    for index, _ in SOURCES:
        command = [sys.executable, str(Path(__file__).with_name('build_notice_catalog.py')),
                   '--source-index', index, '--output', str(output), '--cache', str(cache), '--overrides', str(overrides)]
        try:
            result = runner(command, check=False, capture_output=True, text=True, timeout=900)
            success, error = result.returncode == 0, result.stderr[-1000:] if result.returncode else None
        except (OSError, subprocess.TimeoutExpired) as exception:
            success, error = False, str(exception)[:1000]
        results.append({'url': index, 'status': 'fresh' if success else 'failed', 'error': error})
        print(index, results[-1]['status'], flush=True)
    return {'checkedAt': dt.datetime.now(dt.timezone.utc).isoformat(), 'sources': results,
            'healthy': all(row['status'] == 'fresh' for row in results)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=Path('docs/machines.json'))
    parser.add_argument('--cache', type=Path, default=Path('.cache/machine-notices'))
    parser.add_argument('--overrides', type=Path, default=Path('data/machine-name-overrides.json'))
    parser.add_argument('--report', type=Path, default=Path('docs/machine-notice-source-status.json'))
    args = parser.parse_args()
    report = refresh(args.output, args.cache, args.overrides)
    save(args.report, report)
    if not report['healthy']:
        raise SystemExit('Some official notices failed; successful sources were retained and other sources were still attempted.')


if __name__ == '__main__':
    main()
