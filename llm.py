"""Online adapter reused from Homework 1, plus deterministic workflow fixtures."""
import json
from review_core.llm import QwenClient, LLMError, DemoClient as ReviewDemoClient
BUGGY = 'def add_item(item, items=[]):\n    """Append an item and return a list."""\n    items.append(item)\n    return items\n'
CLEAN = 'def add_item(item, items=None):\n    """Append an item without sharing default state."""\n    if items is None:\n        items = []\n    items.append(item)\n    return items\n'
DEMO_REQUIREMENT = '实现 add_item(item, items=None)，将元素加入列表并返回。省略列表时每次调用使用独立的新列表。'

class DemoClient(ReviewDemoClient):
    mode = '离线固定样例（未调用真实模型）'

    def __init__(self, scenario='repair'):
        if scenario not in {'repair', 'clean', 'stubborn'}:
            raise ValueError('未知离线场景')
        self.scenario = scenario

    def complete(self, messages, tools=None, tool_choice='auto'):
        if tools:
            return super().complete(messages, tools, tool_choice)
        payload = json.loads(messages[1]['content'])
        if payload.get('task') == 'generate':
            result = {'code': CLEAN if self.scenario == 'clean' else BUGGY, 'explanation': '固定列表追加示例，仅用于演示工作流。'}
        elif payload.get('task') == 'fix':
            result = {'code': BUGGY if self.scenario == 'stubborn' else CLEAN, 'explanation': '固定模拟修复；是否仍有静态问题由后续复审判断。', 'changes': [{'finding_id': f['finding_id'], 'description': '改为None默认值并在函数内创建列表。' if self.scenario != 'stubborn' else '模拟未修复成功，代码保持原样。'} for f in payload['findings']]}
        else:
            return super().complete(messages, tools, tool_choice)
        return {'role': 'assistant', 'content': json.dumps(result, ensure_ascii=False)}
