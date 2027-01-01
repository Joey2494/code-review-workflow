"""Three agents with structured messages and isolated invocation contexts."""
import json
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from review_core.agent import CodeReviewAgent
from review_core.llm import LLMError
from review_core.reporting import ReviewReport
from prompts import CODING_SYSTEM_PROMPT, FIX_SYSTEM_PROMPT
from review_core.source_text import normalize_newlines
from tools import analyze_python, detect_language, read_file, validate_code
from static_context import analyze_exception_context

class StructuredCodeAgent:
    system_prompt = ''

    def __init__(self, client, settings):
        self.client, self.settings = (client, settings)

    def request(self, payload, finding_ids=None):
        messages = [{'role': 'system', 'content': self.system_prompt}, {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
        for attempt in range(2):
            response = self.client.complete(messages)
            try:
                if not isinstance(response, dict) or response.get('role') != 'assistant' or response.get('tool_calls'):
                    raise ValueError('响应协议无效')
                parsed = json.loads(response.get('content'))
                if not isinstance(parsed, dict):
                    raise ValueError('必须返回JSON对象')
                validate_code(parsed.get('code'), self.settings)
                explanation = parsed.get('explanation')
                if not isinstance(explanation, str) or not explanation.strip() or len(explanation) > 4000:
                    raise ValueError('缺少有效代码说明')
                if finding_ids is not None:
                    changes = parsed.get('changes')
                    if not isinstance(changes, list) or len(changes) != len(finding_ids):
                        raise ValueError('修改说明数量与问题数量不符')
                    ids = []
                    for change in changes:
                        if not isinstance(change, dict) or not isinstance(change.get('description'), str) or (not change['description'].strip()):
                            raise ValueError('修改说明无效')
                        ids.append(change.get('finding_id'))
                    if sorted(ids, key=str) != sorted(finding_ids):
                        raise ValueError('问题编号重复或缺失')
                return parsed
            except (ValueError, TypeError, RecursionError, UnicodeError) as error:
                if attempt:
                    raise LLMError('两次编码结果未通过格式或源码校验') from None
                messages.append({'role': 'user', 'content': '上次结果无效，请返回完整JSON。校验信息：' + str(error)[:300]})
        raise LLMError('编码结果无效')

class CodingAgent(StructuredCodeAgent):
    system_prompt = CODING_SYSTEM_PROMPT

    def generate_code(self, requirement):
        return self.request({'task': 'generate', 'requirement': requirement})

class FixAgent(StructuredCodeAgent):
    system_prompt = FIX_SYSTEM_PROMPT

    def fix_code(self, requirement, code, report):
        findings = [dict(f, finding_id=f'F{i}') for i, f in enumerate(report['findings'], 1)]
        return self.request({'task': 'fix', 'requirement': requirement, 'code': code, 'findings': findings}, [f['finding_id'] for f in findings])

class ReviewAgent:

    def __init__(self, client, settings):
        self.core = CodeReviewAgent(client=client, settings=settings)
        self.last_source = ''

    def reset(self):
        self.core.reset()
        self.last_source = ''

    def review_code(self, requirement, code):
        return self._review(code, 'current.py', requirement)

    def _review(self, code, filename, requirement=''):
        # Publish report and chat history together, after every workflow check.
        # Keep the original client so its connection and request budgets are shared.
        candidate = CodeReviewAgent(client=self.core.client, settings=self.core.settings,
                                    on_event=self.core.on_event)
        try:
            candidate.review_code(code, filename, requirement=requirement,
                                  require_ast=detect_language(filename) == 'python')
            report = candidate.last_report
            if any(not event['success'] for event in report.trace):
                raise LLMError('审查工具失败，本轮未作为成功结果发布')
            if detect_language(filename) == 'python':
                normalized = normalize_newlines(code.removeprefix('\ufeff'))
                checked = analyze_python(normalized)
                if not checked.success:
                    raise LLMError('本地AST检查失败，本轮审查未完成')
                if not any(event['tool'] == 'analyze_python' and event['success']
                           for event in report.trace):
                    raise LLMError('缺少成功的Python AST工具记录，本轮审查未完成')
                # These patterns warrant explicit reconciliation. Other AST rules
                # remain heuristics and do not automatically become model defects.
                context = analyze_exception_context(normalized)
                handled = context['handled']
                conflicts = [finding for finding in checked.data['findings']
                             if finding['rule_id'] in {'PY001', 'PY103'}
                             and not (finding['rule_id'] == 'PY103'
                                      and finding['line_start'] in handled)
                             and not any(self._covers(item, finding)
                                         for item in report.findings)]
                if conflicts:
                    locations = ', '.join(f"{item['rule_id']}@L{item['line_start']}"
                                          for item in conflicts)
                    raise LLMError(f'本地静态发现与模型报告不一致（{locations}），本轮审查需核对')
                report.verification['workflow_static_check'] = {
                    'status': 'completed', **deepcopy(checked.data),
                    'conflict_rules': ['PY001', 'PY103'],
                    'handled_zero_divisions': [
                        {'line': line, 'handler_lines': handlers}
                        for line, handlers in sorted(handled.items())],
                    'context_limitations': context['limitations'],
                    'note': '仅作静态检查；规则命中需结合上下文核对，不代表运行验证。',
                }
            result = asdict(report)
        finally:
            # Failed attempts still expose diagnostics, without replacing the last
            # successful report or the source context used for follow-up questions.
            self.core.last_trace = deepcopy(candidate.last_trace)
            self.core.last_verification_diagnostics = deepcopy(
                candidate.last_verification_diagnostics)
        self.core.last_report = candidate.last_report
        self.core.conversation_history = candidate.conversation_history
        self.last_source = normalize_newlines(code.removeprefix('\ufeff'))
        return result

    @staticmethod
    def _covers(item, finding):
        return (item['line_start'] <= finding['line_start'] <= item['line_end']
                and (finding['evidence'] in item['evidence']
                     or item['evidence'] in finding['evidence']))

    def review_file(self, path):
        self.core.last_trace = []
        self.core.last_verification_diagnostics = []
        loaded = read_file(path, self.core.settings.max_source_bytes)
        if not loaded.success:
            raise LLMError(loaded.error)
        self._review(loaded.data, Path(path).name)
        return self.core.last_report.to_markdown()

    def chat(self, question):
        return self.core.chat(question)

    def publish_validation(self, report):
        """Keep follow-up context aligned with the workflow's executed checks."""
        candidate = ReviewReport(**deepcopy(report))
        history = deepcopy(self.core.conversation_history)
        prefix, separator, raw = history[1]['content'].partition('\n')
        context = json.loads(raw)
        context['report'] = deepcopy(report)
        history[1]['content'] = prefix + separator + json.dumps(context, ensure_ascii=False)
        self.core.last_report = candidate
        self.core.conversation_history = history
