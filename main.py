"""Command-line workflow and review entry points."""
import argparse
import json
from dataclasses import asdict
from pathlib import Path
from agent import CodingAgent, ReviewAgent, FixAgent
from config import load_settings
from llm import QwenClient, DemoClient, DEMO_REQUIREMENT
from workflow import create_workflow
from reporting import export_run, STATUS
from functional_validation import SUITES, run_acceptance, functional_findings

def parser():
    p = argparse.ArgumentParser(description='多Agent代码生成、审查与迭代修复')
    p.add_argument('--demo', action='store_true', help='固定策略离线演示')
    p.add_argument('--scenario', choices=['repair', 'clean', 'stubborn'], default='repair')
    p.add_argument('--requirement', help='直接执行需求，完成后退出')
    p.add_argument('--max-iterations', type=int, choices=range(6), default=2)
    p.add_argument('--output', default='reports', help='报告根目录，每次建立独立子目录')
    p.add_argument('--review', help='单独审查指定文件，完成后退出')
    p.add_argument('--suite', choices=sorted(SUITES), help='显式选择已知功能契约，启用受限实际执行验收')
    return p

def print_event(event):
    print(f"[{event['step']}] {event['agent']} / {event['node']} {event['status']} {event['duration_seconds']:.2f}s", flush=True)

def main(argv=None):
    args = parser().parse_args(argv)
    try:
        settings = load_settings()
        client = DemoClient(args.scenario) if args.demo else QwenClient(settings)
        coding, review, fix = (CodingAgent(client, settings), ReviewAgent(client, settings), FixAgent(client, settings))
        workflow = create_workflow(coding, review, fix, print_event, acceptance_suite=args.suite)
        print('Code Review Workflow v3.0 · ' + client.mode, flush=True)
        if args.review:
            rendered = review.review_file(args.review)
            if args.suite:
                result = run_acceptance(review.last_source, args.suite)
                report = asdict(review.core.last_report)
                report['findings'].extend(functional_findings(review.last_source, result))
                report['verification']['functional_acceptance'] = result
                report['summary'] += ' 功能验收状态：' + result['status'] + '。'
                review.publish_validation(report)
                print(review.core.last_report.to_markdown())
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if result['status'] == 'passed' else 2
            print(rendered)
            return 0

        def run(requirement):
            if args.demo:
                print('离线模式固定演示列表追加示例，输入文字不会改变示例代码。', flush=True)
            state = workflow.run(requirement, args.max_iterations, client.mode)
            print(STATUS[state.status], flush=True)
            if state.error:
                print(state.error, flush=True)
            destination = export_run(state, args.output)
            print('报告已保存 ' + str(destination.resolve()), flush=True)
            if state.current_code:
                print(state.current_code)
            return {'passed': 0, 'needs_attention': 2, 'failed': 1}.get(state.status, 1)
        if args.requirement is not None:
            return run(args.requirement)
        print('/workflow [需求]、/code [需求]、/review 路径、/paste、/chat 问题、/trace、/log、/state、/save [目录]、/reset、/help、/quit')
        while True:
            try:
                line = input('> ').strip()
                command, _, argument = line.partition(' ')
                argument = argument.strip()
                if command in {'/quit', '/exit', '/q'}:
                    return 0
                if command == '/workflow':
                    run(argument or (DEMO_REQUIREMENT if args.demo else input('需求 > ')))
                elif command == '/code':
                    result = coding.generate_code(argument or input('需求 > '))
                    print(result['code'])
                elif command == '/review':
                    print(review.review_file(argument.strip('"')))
                elif command == '/paste':
                    print('粘贴Python源码，单独输入END结束')
                    lines = []
                    while (source_line := input()) != 'END':
                        lines.append(source_line)
                    review.review_code('', '\n'.join(lines))
                    print(review.core.last_report.to_markdown())
                elif command == '/chat':
                    print(review.chat(argument or input('问题 > ')))
                elif command in {'/log', '/state', '/trace'}:
                    data = workflow.execution_log if command == '/log' else review.core.last_trace if command == '/trace' else workflow.shared_state
                    print(json.dumps(data, ensure_ascii=False, indent=2))
                elif command == '/save':
                    if not workflow.state:
                        raise ValueError('请先执行工作流')
                    destination = export_run(workflow.state, argument.strip('"') or args.output,
                                             new_copy=True)
                    print('报告副本已保存 ' + str(destination.resolve()))
                elif command == '/reset':
                    review.reset()
                    workflow.state = None
                    print('工作流及审查上下文已重置')
                elif command == '/help':
                    print('/workflow、/code、/review、/paste、/chat、/trace、/log、/state、/save、/reset、/quit')
                elif line:
                    print(review.chat(line))
            except EOFError:
                return 0
            except (OSError, ValueError, RuntimeError) as error:
                print('操作失败 ' + str(error))
    except (OSError, ValueError, RuntimeError) as error:
        print('运行失败 ' + str(error))
        return 1
    except KeyboardInterrupt:
        print('已中断')
        return 130
if __name__ == '__main__':
    raise SystemExit(main())
