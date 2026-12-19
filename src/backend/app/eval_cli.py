"""Release/CI entry: nonzero exit on a regression, explicit skip for an empty reviewed suite."""
import argparse
import asyncio
import json
from pathlib import Path

from .evaluation import BatchRequest, dataset, run_batch


def main():
    parser = argparse.ArgumentParser(description='循练Agent回归检查，失败时返回退出码1。')
    parser.add_argument('--suite', choices=['reviewed', 'baseline', 'all'], default='reviewed')
    parser.add_argument('--provider', choices=['demo', 'bailian'], default='demo')
    parser.add_argument('--mode', choices=['rag', 'wiki'], default='rag')
    parser.add_argument('--case-id')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    if not dataset(args.suite)['cases']:
        report = {'status': 'empty', 'case_count': 0, 'passed_count': 0, 'message': '没有已收录用例，不能据此判断系统质量。'}
    else:
        report = asyncio.run(run_batch(BatchRequest(suite=args.suite, provider=args.provider, knowledge_mode=args.mode, case_id=args.case_id)))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: report.get(key) for key in ('status', 'case_count', 'passed_count', 'agent_version', 'dataset_hash')}, ensure_ascii=False))
    return 0 if report['case_count'] > 0 and report['passed_count'] == report['case_count'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
