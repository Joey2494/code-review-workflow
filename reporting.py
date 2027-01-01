"""Export complete run records without overwriting existing files."""
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from uuid import uuid4
STATUS = {'passed': '已通过本次配置的检查', 'needs_attention': '仍有遗留问题或功能验收未完成', 'failed': '流程失败', 'completed': '流程结束', 'running': '执行中'}

def export_run(state, root='reports', *, new_copy=False):
    export_name = state.run_id + '-copy-' + uuid4().hex if new_copy else state.run_id
    destination = Path(root) / export_name
    if destination.exists():
        raise FileExistsError('运行目录已存在，拒绝覆盖')
    artifacts = {'workflow.json': json.dumps(state.to_dict(), ensure_ascii=False, indent=2) + '\n'}
    if state.original_code:
        artifacts['original.py'] = state.original_code
    if state.current_code:
        artifacts['final.py'] = state.current_code
    if state.review_report:
        artifacts['review.json'] = json.dumps(state.review_report, ensure_ascii=False, indent=2) + '\n'
    if state.functional_report:
        artifacts['functional.json'] = json.dumps(state.functional_report, ensure_ascii=False, indent=2) + '\n'
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Stage on the same filesystem so the final directory is published in one
    # rename. Failed writes or publication leave the final path available to retry.
    with TemporaryDirectory(prefix='.export-', dir=destination.parent) as temporary:
        staging = Path(temporary) / 'run'
        staging.mkdir()
        for name, content in artifacts.items():
            with (staging / name).open('x', encoding='utf-8') as output:
                output.write(content)
        if destination.exists():
            raise FileExistsError('运行目录已存在，拒绝覆盖')
        staging.rename(destination)
    return destination
