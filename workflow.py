"""Generic graph execution with transactional node updates and finite budgets."""
from copy import deepcopy
from dataclasses import dataclass, fields
from time import perf_counter
from typing import Callable, Optional, Union
from state import WorkflowState, StateError

Execute = Callable[[WorkflowState], None]
Route = Union[str, Callable[[WorkflowState], Optional[str]], None]
PROTECTED = {'requirement', 'max_iterations', 'run_id', 'created_at', 'mode', 'execution_log'}
STATE_FIELDS = {item.name for item in fields(WorkflowState)}

@dataclass
class Node:
    name: str
    agent_name: str
    execute: Execute
    next_node: Route = None
    requires: tuple[str, ...] = ()
    provides: tuple[str, ...] = ()
    writes: tuple[str, ...] = ()

class WorkflowEngine:

    def __init__(self, name='代码编写-审查-修复流程', max_steps=20, on_event=None):
        if type(max_steps) is not int or max_steps < 1:
            raise ValueError('执行预算必须为正整数')
        self.name, self.max_steps = (name, max_steps)
        self.nodes = {}
        self.start = None
        self.state = None
        self.on_event = on_event or (lambda event: None)

    def add_step(self, name, agent_name, execute_func, next_node=None, *,
                 requires=(), provides=(), writes=()):
        if not isinstance(name, str) or not name or name in self.nodes or (not callable(execute_func)):
            raise ValueError('节点名称重复、为空或执行函数无效')
        if not isinstance(agent_name, str) or not agent_name:
            raise ValueError('执行者名称无效')
        if next_node is not None and not isinstance(next_node, str) and not callable(next_node):
            raise ValueError('后继节点必须为名称、路由函数或None')
        if requires is None or provides is None or writes is None:
            raise ValueError('输入输出字段声明不能为None')
        for values in (requires, provides, writes):
            if values is not None and (not isinstance(values, (tuple, list))
                                      or any(not isinstance(k, str) or k not in STATE_FIELDS for k in values)):
                raise ValueError('节点声明了未知状态字段')
        if writes is not None and PROTECTED.intersection(writes):
            raise ValueError('节点不能声明修改受保护字段')
        self.nodes[name] = Node(name, agent_name, execute_func, next_node,
                                tuple(requires), tuple(provides),
                                tuple(writes))
        self.start = self.start or name
        return self

    def run(self, user_input, max_iterations=2, mode=''):
        if not isinstance(user_input, str) or not user_input.strip() or len(user_input) > 8000:
            raise ValueError('需求不能为空，且不能超过8000字符')
        if type(max_iterations) is not int or not 0 <= max_iterations <= 5:
            raise ValueError('最大修复次数必须为0–5的整数')
        if not self.start:
            raise ValueError('未注册节点')
        self.state = WorkflowState(user_input.strip(), max_iterations=max_iterations, mode=mode)
        current = self.start
        for number in range(1, self.max_steps + 1):
            node = self.nodes.get(current)
            if node is None:
                self.state.status, self.state.error = ('failed', '目标节点未注册')
                break
            candidate = deepcopy(self.state)
            started = perf_counter()
            event = {'step': number, 'node': node.name, 'agent': node.agent_name, 'iteration': self.state.iteration, 'status': 'success', 'error': ''}
            try:
                self._require_fields(candidate, node.requires)
                returned = node.execute(candidate)
                if returned is not None:
                    raise StateError('节点必须通过共享状态提交输出并返回None')
                if callable(node.next_node):
                    route_state = deepcopy(candidate)
                    following = node.next_node(route_state)
                    if route_state != candidate:
                        raise StateError('路由函数只能读取共享状态')
                else:
                    following = node.next_node
                if following is not None and not isinstance(following, str):
                    raise StateError('路由函数必须返回节点名称或None')
                if following is not None and following not in self.nodes:
                    raise ValueError('目标节点未注册')
                candidate.validate()
                self._require_fields(candidate, node.provides)
                changed = {k for k in STATE_FIELDS if getattr(candidate, k) != getattr(self.state, k)}
                if changed.intersection(PROTECTED):
                    raise StateError('节点修改了受保护字段')
                if changed.difference(node.writes):
                    raise StateError('节点修改了未声明的状态字段')
                if following is None and candidate.status == 'running':
                    candidate.status = 'completed'
                self.state = candidate
            except Exception as error:
                self.state.status = 'failed'
                self.state.error = f'{type(error).__name__}：{error}'[:1000]
                event.update(status='failed', error=self.state.error)
                following = None
            event.update(duration_seconds=round(perf_counter() - started, 4), finding_count=len(self.state.review_report.get('findings', [])), code_lines=len(self.state.current_code.splitlines()))
            self.state.execution_log.append(event)
            try:
                self.on_event(deepcopy(event))
            except Exception:
                pass
            if following is None:
                break
            current = following
        else:
            self.state.status, self.state.error = ('failed', '达到节点执行预算，流程已停止')
        return self.state

    @staticmethod
    def _require_fields(state, names):
        for name in names:
            value = getattr(state, name)
            if value is None or value == '' or value == [] or value == {}:
                raise StateError(f'节点所需字段{name}为空')

    @property
    def execution_log(self):
        return self.state.execution_log if self.state else []

    @property
    def shared_state(self):
        return self.state.to_dict() if self.state else {}

def create_workflow(coding_agent, review_agent, fix_agent, on_event=None, *, acceptance_suite=None):
    if acceptance_suite is not None:
        from functional_validation import SUITES
        if acceptance_suite not in SUITES:
            raise ValueError('未知功能验收套件')
    engine = WorkflowEngine(on_event=on_event)

    def generate(state):
        review_agent.reset()
        result = coding_agent.generate_code(state.requirement)
        state.original_code = state.current_code = result['code']
        state.generation_explanation = result['explanation']

    def review(state):
        report = review_agent.review_code(state.requirement, state.current_code)
        state.review_report = report
        state.review_history.append({'iteration': state.iteration, 'code': state.current_code, 'report': deepcopy(report)})

    def route(state):
        return 'finish' if not state.review_report['findings'] or state.iteration >= state.max_iterations else 'fix'

    def fix(state):
        result = fix_agent.fix_code(state.requirement, state.current_code, state.review_report)
        state.fix_history.append({'iteration': state.iteration + 1, 'before': state.current_code, 'after': result['code'], 'changes': result['changes'], 'explanation': result['explanation']})
        state.current_code = result['code']
        state.iteration += 1
        state.review_report = {}
        state.functional_report = {}

    def finish(state):
        verified = not acceptance_suite or state.functional_report.get('status') == 'passed'
        state.status = 'passed' if not state.review_report['findings'] and verified else 'needs_attention'

    def validate_function(state):
        from functional_validation import run_acceptance, functional_findings
        state.functional_report = run_acceptance(state.current_code, acceptance_suite)
        state.review_report['findings'].extend(functional_findings(state.current_code, state.functional_report))
        state.review_report['verification']['functional_acceptance'] = deepcopy(state.functional_report)
        state.review_report['summary'] += ' 功能验收状态：' + state.functional_report['status'] + '。'
        state.review_history[-1]['report'] = deepcopy(state.review_report)
        state.validate()
        review_agent.publish_validation(state.review_report)
    engine.add_step('generate', '编码Agent', generate, 'review', requires=('requirement',),
                    provides=('original_code', 'current_code'),
                    writes=('original_code', 'current_code', 'generation_explanation'))
    engine.add_step('review', '审查Agent', review, 'validate' if acceptance_suite else route, requires=('current_code',),
                    provides=('review_report',), writes=('review_report', 'review_history'))
    engine.add_step('fix', '修复Agent', fix, 'review', requires=('current_code', 'review_report'),
                    provides=('current_code',), writes=('current_code', 'iteration', 'fix_history',
                                                        'review_report', 'functional_report'))
    engine.add_step('finish', '结果汇总', finish, writes=('status',))
    if acceptance_suite:
        engine.add_step('validate', '功能验收', validate_function, route,
                        requires=('current_code', 'review_report', 'review_history'),
                        provides=('functional_report',),
                        writes=('functional_report', 'review_report', 'review_history'))
    return engine
