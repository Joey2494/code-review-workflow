"""Read-only tools: inspect source text without executing or importing it."""
import ast
import io
import tokenize
import threading
import warnings
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .source_text import normalize_newlines, source_lines

_PARSER_LOCK = threading.Lock()


@dataclass(frozen=True)
class ToolResult:
    success: bool
    data: Any = None
    error: str = ""

    def to_dict(self):
        return asdict(self)


def read_file(file_path: str, max_bytes: int = 24_000) -> ToolResult:
    try:
        with Path(file_path).open("rb") as source:
            raw = source.read(max_bytes + 1)
        if len(raw) > max_bytes:
            return ToolResult(False, error=f"文件超过 {max_bytes} 字节，请缩小审查范围")
        text = raw.decode("utf-8-sig")
        if "\x00" in text:
            return ToolResult(False, error="不支持二进制文件")
        return ToolResult(True, text)
    except FileNotFoundError:
        return ToolResult(False, error="文件不存在，请检查路径")
    except IsADirectoryError:
        return ToolResult(False, error="请选择代码文件，而非目录")
    except PermissionError:
        return ToolResult(False, error="无法读取该路径，请检查文件类型和访问权限")
    except UnicodeDecodeError:
        return ToolResult(False, error="文件不是 UTF-8 文本，请先转换编码")
    except (OSError, ValueError):
        return ToolResult(False, error="文件读取失败，请检查路径与文件状态")


def detect_language(filename: str) -> str:
    return {".py": "python", ".js": "javascript", ".ts": "typescript",
            ".java": "java", ".cpp": "cpp", ".c": "c", ".go": "go",
            ".rs": "rust"}.get(Path(filename).suffix.lower(), "unknown")


def count_lines(code: str, language: str = "python") -> ToolResult:
    lines = source_lines(code)
    blank = sum(not line.strip() for line in lines)
    comments = set()
    if language == "python":
        try:
            for token in tokenize.generate_tokens(io.StringIO(normalize_newlines(code)).readline):
                if token.type == tokenize.COMMENT and not token.line[:token.start[1]].strip():
                    comments.add(token.start[0])
        except (tokenize.TokenError, IndentationError, SyntaxError):
            pass
    return ToolResult(True, {
        "total_lines": len(lines), "blank_lines": blank,
        "comment_only_lines": len(comments), "other_lines": len(lines) - blank - len(comments),
        "note": "仅识别 Python 单行注释；多行字符串计入其他行；非 Python 不分类注释。",
    })


def analyze_python(code: str) -> ToolResult:
    """Explainable AST heuristics; no runtime or comprehensive vulnerability claims."""
    lines, findings = source_lines(code), []

    def add(node, rule, severity, title, explanation, suggestion):
        line = min(max(getattr(node, "lineno", 1) or 1, 1), max(len(lines), 1))
        # A missing body can be located on an empty trailing line. Cite the
        # preceding declaration rather than returning an unusable empty quote.
        if lines and not lines[line - 1].strip():
            line = next((n for n in range(line - 1, 0, -1) if lines[n - 1].strip()), line)
        findings.append({
            "rule_id": rule, "severity": severity, "line_start": line, "line_end": line,
            "title": title, "explanation": explanation, "suggestion": suggestion,
            "evidence": lines[line - 1].strip() if lines else "",
            "basis": "静态规则命中，未执行代码；需结合上下文判断影响。",
        })

    try:
        # Compiler warnings belong in tool observations, not mixed into CLI stderr.
        # Serialize this brief section because warning filters are process-global
        # on some supported Python versions, including during parallel benchmarks.
        with _PARSER_LOCK, warnings.catch_warnings(record=True) as observed:
            warnings.simplefilter("always", SyntaxWarning)
            tree = ast.parse(code)
            compile(tree, "<review>", "exec")
    except SyntaxError as error:
        add(error, "PY001", "high", "Python 语法错误",
            f"{error.msg}（解释器定位第 {error.lineno or 1} 行；引用最近的相关非空源码。）",
            "修复该处及相邻代码的语法后重新审查。")
        return ToolResult(True, {"syntax_valid": False, "findings": findings,
                                 "error_line": error.lineno, "truncated": False})
    except (ValueError, RecursionError, MemoryError):
        return ToolResult(False, error="代码无法解析或嵌套过深，请缩小输入")
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
                add(node, "PY101", "high", "动态代码执行调用",
                    "若输入可被外部控制，eval/exec 可能执行非预期代码；需排除同名函数遮蔽。",
                    "优先使用 JSON 解析或明确的数据转换，避免执行输入字符串。")
            if any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True
                   for k in node.keywords):
                add(node, "PY102", "high", "启用 shell 的调用",
                    "若此参数用于进程启动且命令包含不可信输入，可能产生命令注入。",
                    "核对调用对象；启动进程时使用参数列表并关闭 shell。")
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            if isinstance(node.right, ast.Constant) and type(node.right.value) in (int, float) and node.right.value == 0:
                add(node, "PY103", "high", "字面量零作为除数",
                    "执行到此表达式时会产生除零异常；即使被捕获，也应核对计算意图。",
                    "检查除数来源，先判断是否为零并定义相应行为。")
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                add(node, "PY201", "medium", "裸 except 捕获范围过大",
                    "会同时捕获 KeyboardInterrupt、SystemExit 等退出信号。",
                    "仅捕获明确预期的异常类型。")
            if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                add(node, "PY202", "medium", "异常被静默忽略",
                    "缺少记录或恢复措施可能掩盖错误；有意忽略时需说明原因。",
                    "处理异常、返回明确状态，或添加有依据的说明。")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defaults = node.args.defaults + [d for d in node.args.kw_defaults if d is not None]
            if any(isinstance(d, (ast.List, ast.Dict, ast.Set)) for d in defaults):
                add(node, "PY203", "medium", "可变对象作为默认参数",
                    "默认对象会被多次调用共享，修改后可能影响后续调用。",
                    "用 None 作默认值，在函数内部创建新对象。")
    findings.sort(key=lambda f: (f["line_start"], f["rule_id"]))
    return ToolResult(True, {"syntax_valid": True, "findings": findings[:30],
                             "compiler_warnings": [{"line": item.lineno, "message": str(item.message)}
                                                   for item in observed],
                             "truncated": len(findings) > 30})


class ReviewTools:
    """Only the user-selected source is accessible; no model-selected paths."""
    def __init__(self, code: str, filename: str):
        self.code, self.filename = code, filename

    def schemas(self):
        definitions = [
            ("code_stats", "统计当前代码行数，不运行代码。", {}, []),
            ("analyze_python", "解析当前 Python 源码，检查语法及常见风险模式，不运行代码。", {}, []),
            ("get_code_range", "查看当前源文件指定行，核对报告依据；每次最多 80 行。", {
                "start_line": {"type": "integer", "minimum": 1},
                "end_line": {"type": "integer", "minimum": 1},
            }, ["start_line", "end_line"]),
        ]
        if detect_language(self.filename) != "python":
            definitions = [item for item in definitions if item[0] != "analyze_python"]
        return [{"type": "function", "function": {
            "name": name, "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required, "additionalProperties": False},
        }} for name, description, properties, required in definitions]

    def invoke(self, name: str, arguments: dict) -> ToolResult:
        if not isinstance(arguments, dict):
            return ToolResult(False, error="工具参数必须是 JSON 对象")
        if name in {"code_stats", "analyze_python"}:
            if arguments:
                return ToolResult(False, error="该工具不接受参数")
            if name == "code_stats":
                return count_lines(self.code, detect_language(self.filename))
            if detect_language(self.filename) != "python":
                return ToolResult(False, error="AST 检查仅支持 Python")
            return analyze_python(self.code)
        if name == "get_code_range":
            if set(arguments) != {"start_line", "end_line"}:
                return ToolResult(False, error="必须且只能提供 start_line 和 end_line")
            start, end = arguments["start_line"], arguments["end_line"]
            if (type(start) is not int or type(end) is not int or not 1 <= start <= end
                    or end - start >= 80 or end > len(source_lines(self.code))):
                return ToolResult(False, error="行号无效、越界或超过单次 80 行限制")
            return ToolResult(True, {"lines": [
                {"line": n, "text": text}
                for n, text in enumerate(source_lines(self.code), 1) if start <= n <= end
            ]})
        return ToolResult(False, error="未注册的工具，调用已拒绝")
