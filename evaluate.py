"""Reproducible offline scenarios and opt-in real model end-to-end checks."""
import argparse
import json
from pathlib import Path
from agent import CodingAgent, ReviewAgent, FixAgent
from config import load_settings
from llm import DemoClient, QwenClient, DEMO_REQUIREMENT, BUGGY
from workflow import create_workflow
from reporting import export_run

def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--live', action='store_true')
    p.add_argument('--repair-only', action='store_true', help='以固定缺陷源码作为编码节点输出，验证真实审查与修复')
    p.add_argument('--functional', action='store_true', help='对已知需求执行功能断言')
    p.add_argument('--repeats', type=int, choices=range(1, 4), default=1)
    p.add_argument('--output', default='evaluation/results.json')
    p.add_argument('--reports', default='reports/evaluation')
    args = p.parse_args(argv)
    if args.repair_only and not args.live:
        p.error('--repair-only 需要 --live')
    if Path(args.output).exists():
        p.error('评测输出已存在，请使用新的输出文件名')
    settings = load_settings()
    cases = json.loads(Path('examples/requirements.json').read_text(encoding='utf-8')) if args.live else [{'id': 'repair', 'requirement': DEMO_REQUIREMENT, 'expected': 'passed', 'fixes': 1}, {'id': 'clean', 'requirement': DEMO_REQUIREMENT, 'expected': 'passed', 'fixes': 0}, {'id': 'stubborn', 'requirement': DEMO_REQUIREMENT, 'expected': 'needs_attention', 'fixes': 2}]
    results = []
    if args.repair_only:
        cases = [{'id': 'seeded_mutable_default', 'requirement': DEMO_REQUIREMENT}]
    cases = [dict(case, repeat=number) for case in cases for number in range(1, args.repeats + 1)]
    for case in cases:
        client = QwenClient(settings) if args.live else DemoClient(case['id'])
        coding = CodingAgent(client, settings)
        if args.repair_only:
            coding.generate_code = lambda requirement: {'code': BUGGY, 'explanation': '人为注入可变默认参数缺陷，验证在线修复分支。'}
        suite = ('append' if not args.live or args.repair_only else case['id']) if args.functional else None
        engine = create_workflow(coding, ReviewAgent(client, settings), FixAgent(client, settings), acceptance_suite=suite)
        state = engine.run(case['requirement'], mode=client.mode + (' / ' + settings.model if args.live else ''))
        folder = export_run(state, args.reports)
        ok = state.status == 'passed' if args.live else state.status == case['expected'] and state.iteration == case['fixes']
        if args.repair_only:
            ok = ok and state.iteration >= 1 and len(state.review_history) >= 2 and bool(state.review_history[0]['report']['findings'])
        result = {'case': case['id'], 'repeat': case['repeat'], 'kind': 'seeded_repair' if args.repair_only else 'natural_generation' if args.live else 'offline_fixture', 'model': settings.model if args.live else None, 'ok': ok, 'status': state.status, 'iterations': state.iteration, 'functional_status': state.functional_report.get('status', 'not_requested'), 'assertions': len(state.functional_report.get('cases', [])), 'report': str(folder), 'error': state.error}
        results.append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf-8') as f:
        json.dump({'live': args.live, 'functional': args.functional, 'meaning': '选择functional后会实际执行受限函数并核对固定断言；结果仅覆盖所列输入，不能推算任意需求正确率', 'passed': sum((r['ok'] for r in results)), 'total': len(results), 'results': results}, f, ensure_ascii=False, indent=2)
    return 0 if all((r['ok'] for r in results)) else 1
if __name__ == '__main__':
    raise SystemExit(main())
