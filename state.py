"""Serializable shared state."""
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from uuid import uuid4
import json
from review_core.reporting import ReviewReport, parse_report


class StateError(ValueError):
    """A workflow node violated the shared-state contract."""

@dataclass(slots=True)
class WorkflowState:
    requirement: str
    max_iterations: int = 2
    run_id: str = field(default_factory=lambda: uuid4().hex)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    mode: str = ''
    original_code: str = ''
    current_code: str = ''
    generation_explanation: str = ''
    review_report: dict = field(default_factory=dict)
    review_history: list = field(default_factory=list)
    fix_history: list = field(default_factory=list)
    iteration: int = 0
    status: str = 'running'
    error: str = ''
    execution_log: list = field(default_factory=list)
    functional_report: dict = field(default_factory=dict)
    extensions: dict = field(default_factory=dict)

    def validate(self):
        for name in ('requirement', 'run_id', 'created_at', 'mode', 'original_code',
                     'current_code', 'generation_explanation', 'status', 'error'):
            if not isinstance(getattr(self, name), str):
                raise StateError(f'{name}必须为字符串')
        if self.status not in {'running', 'completed', 'passed', 'needs_attention', 'failed'}:
            raise StateError('工作流状态无效')
        if (type(self.iteration) is not int or type(self.max_iterations) is not int
                or not 0 <= self.iteration <= self.max_iterations <= 5):
            raise StateError('修复次数无效')
        for name in ('review_report', 'functional_report', 'extensions'):
            if not isinstance(getattr(self, name), dict):
                raise StateError(f'{name}必须为字典')
        for name in ('review_history', 'fix_history', 'execution_log'):
            if not isinstance(getattr(self, name), list):
                raise StateError(f'{name}必须为列表')
        if self.review_report:
            self._validate_report(self.review_report, self.current_code)
            if (not self.review_history or self.review_history[-1].get('code') != self.current_code
                    or self.review_history[-1].get('report') != self.review_report):
                raise StateError('当前报告必须关联当前源码及最新审查历史')
        for item in self.review_history:
            if (not isinstance(item, dict) or not isinstance(item.get('code'), str)
                    or type(item.get('iteration')) is not int
                    or not 0 <= item['iteration'] <= self.iteration):
                raise StateError('审查历史格式无效')
            self._validate_report(item.get('report'), item['code'])
        for number, item in enumerate(self.fix_history, 1):
            if (not isinstance(item, dict) or type(item.get('iteration')) is not int
                    or not all(isinstance(item.get(k), str) for k in ('before', 'after', 'explanation'))
                    or not isinstance(item.get('changes'), list)):
                raise StateError('修复历史格式无效')
            for change in item['changes']:
                if not isinstance(change, dict) or not all(isinstance(change.get(k), str)
                                                         for k in ('finding_id', 'description')):
                    raise StateError('修复说明格式无效')
            if item['iteration'] != number:
                raise StateError('修复历史轮次必须连续')
        if self.iteration != len(self.fix_history):
            raise StateError('修复次数与修复历史不一致')
        if self.functional_report:
            result = self.functional_report
            if (result.get('status') not in {'passed', 'failed', 'unsupported', 'timeout', 'error'}
                    or not isinstance(result.get('suite'), str)
                    or type(result.get('executed')) is not bool
                    or not isinstance(result.get('cases'), list)):
                raise StateError('功能验收报告格式无效')
            if result['status'] == 'passed' and (not result['executed'] or not result['cases']
                    or any(not isinstance(c, dict) or c.get('ok') is not True for c in result['cases'])):
                raise StateError('功能验收通过必须有实际执行的成功断言')
        try:
            json.dumps(self.to_dict(), ensure_ascii=False, allow_nan=False)
        except (ValueError, TypeError, RecursionError):
            raise StateError('共享状态必须是可序列化的有限JSON数据') from None

    @staticmethod
    def _validate_report(report, code):
        if not isinstance(report, dict):
            raise StateError('审查报告必须为字典')
        try:
            ReviewReport(**report)
            parse_report(json.dumps(report), code)
        except (TypeError, ValueError, RecursionError):
            raise StateError('审查报告或源码证据不符合契约') from None

    def to_dict(self):
        return asdict(self)
