"""Only inspect source, never execute generated programs."""
from review_core.tools import ToolResult, ReviewTools, analyze_python, count_lines, detect_language, read_file

def validate_code(code, settings):
    if not isinstance(code, str) or not code.strip():
        raise ValueError('源码必须为非空字符串')
    if len(code.encode('utf-8')) > settings.max_source_bytes or len(code.splitlines()) > settings.max_source_lines:
        raise ValueError('源码超过大小上限')
    result = analyze_python(code)
    if not result.success or not result.data['syntax_valid']:
        raise ValueError('源码未通过Python静态语法检查')
    return code
