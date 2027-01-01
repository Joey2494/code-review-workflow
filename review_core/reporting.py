"""Validate the model's report shape and source evidence before presentation."""
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .source_text import normalize_newlines, source_lines


class ReportError(ValueError):
    pass


def text(value, name, limit=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ReportError(f"报告字段 {name} 为空、类型错误或过长")
    return value.strip()


def parse_report(content, code):
    # Accept a single complete JSON fence, not prose surrounding a report.
    # This changes presentation only; values still pass the same strict checks.
    if isinstance(content, str):
        fenced = re.fullmatch(r"\s*```(?:json)?[ \t]*\n([\s\S]*?)\n```\s*", normalize_newlines(content))
        if fenced:
            content = fenced.group(1)
    try:
        result = json.loads(content)
    except (TypeError, ValueError, RecursionError):
        raise ReportError("模型未返回有效 JSON 报告") from None
    if not isinstance(result, dict):
        raise ReportError("报告必须是 JSON 对象")
    summary = text(result.get("summary"), "summary", 2000)
    findings, limitations = result.get("findings"), result.get("limitations")
    if not isinstance(findings, list) or len(findings) > 30:
        raise ReportError("findings 必须是列表，最多 30 项")
    if not isinstance(limitations, list) or len(limitations) > 10:
        raise ReportError("limitations 必须是列表，最多 10 项")
    suggestions = result.get("suggestions", [])
    if not isinstance(suggestions, list) or len(suggestions) > 10:
        raise ReportError("suggestions 必须是列表，最多 10 项")
    source = source_lines(code)
    validated, seen = [], set()
    for item in findings:
        if (not isinstance(item, dict) or not isinstance(item.get("severity"), str)
                or item["severity"] not in {"high", "medium", "low"}):
            raise ReportError("问题严重程度无效")
        start, end = item.get("line_start"), item.get("line_end")
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(source):
            raise ReportError("报告行号越界或类型错误")
        entry = {"severity": item["severity"], "line_start": start, "line_end": end}
        for key in ("title", "evidence", "explanation", "suggestion"):
            entry[key] = text(item.get(key), key)
        entry["evidence"] = normalize_newlines(entry["evidence"])
        if entry["evidence"] not in "\n".join(source[start - 1:end]):
            raise ReportError("报告证据与对应源码行不匹配")
        identity = (start, end, entry["title"])
        if identity not in seen:
            validated.append(entry)
            seen.add(identity)
    return {"summary": summary, "findings": validated,
            "limitations": [text(s, "limitation") for s in limitations],
            "suggestions": [text(s, "suggestion") for s in suggestions]}


@dataclass
class ReviewReport:
    filename: str
    language: str
    mode: str
    summary: str
    findings: list
    limitations: list
    trace: list
    created_at: str
    verification: dict = field(default_factory=dict)
    suggestions: list = field(default_factory=list)

    @classmethod
    def create(cls, filename, language, mode, parsed, trace, verification=None):
        limitations = list(parsed["limitations"])
        if any(not event["success"] for event in trace):
            limitations.append("本次有工具调用失败，请结合调用记录核对分析覆盖范围。")
        limitations.append("源码证据与行号已校验；这不代表语义结论已被运行验证。")
        return cls(filename, language, mode, parsed["summary"], parsed["findings"],
                   limitations, list(trace), datetime.now(timezone.utc).isoformat(), verification or {},
                   list(parsed.get("suggestions", [])))

    def to_markdown(self):
        severity = {"high": "高", "medium": "中", "low": "低"}
        out = ["# 代码审查报告", "", f"- 文件：{self.filename}", f"- 语言：{self.language}",
               f"- 模式：{self.mode}", f"- 时间（UTC）：{self.created_at}", "",
               "## 总体评价", "", self.summary, "", "## 发现的问题", ""]
        if not self.findings:
            out.append("未发现有明确源码依据的问题；不代表代码不存在缺陷。")
        for i, finding in enumerate(self.findings, 1):
            out += [f"### {i}. [{severity[finding['severity']]}] {finding['title']}", "",
                    f"位置：L{finding['line_start']}–L{finding['line_end']}", "", "证据：", ""]
            out += ["    " + line for line in source_lines(finding["evidence"])]
            out += ["", "影响与条件：" + finding["explanation"], "",
                    "修改建议：" + finding["suggestion"], ""]
        out += ["", "## 限制与验证建议", ""] + ["- " + s for s in self.limitations]
        if self.suggestions:
            out += ["", "## 可选改进（不计为缺陷）", ""] + ["- " + s for s in self.suggestions]
        out += ["", "## 工具调用记录", ""]
        out += [f"- {'工作流必需检查' if t.get('source') == 'workflow' else '第 ' + str(t['round']) + ' 轮'}：{t['tool']} — {'成功' if t['success'] else '失败'}"
                for t in self.trace]
        if not self.trace:
            out.append("- 本次未调用工具。")
        if self.verification:
            out += ["", "## 报告复核", "", f"- 状态：{self.verification['status']}"]
            simulation = self.verification.get("simulation", {})
            successful = [case for case in simulation.get("cases", []) if case["status"] == "ok"]
            if successful:
                out += ["- 以下为受限 AST 内存模拟结果，未执行原 Python 文件，不构成全输入证明。", ""]
                for case in successful:
                    arguments = json.dumps(case["arguments"], ensure_ascii=False)
                    value = json.dumps(case["result"], ensure_ascii=False)
                    out.append(f"- `{case['function']}`，位置参数 `{arguments}` → `{value}`")
            for fact in simulation.get("static_facts", []):
                for example in fact.get("examples", []):
                    out.append(f"- 静态闭包模式 `{fact['function']}`，参数 `{example['arguments']}`，"
                               f"返回后调用各回调的值为 `{example['callback_values_after_return']}`")
                if fact.get("condition"):
                    out.append(f"- 静态结构 `{fact['function']}`：{fact['condition']}")
            out += ["- 二次模型复核和有限模拟仍不能保证所有语义结论正确。"]
        return "\n".join(out) + "\n"

    def save(self, path):
        destination = Path(path)
        if destination.suffix.lower() not in {".md", ".json"}:
            raise ValueError("报告文件扩展名必须为 .md 或 .json")
        content = (json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n"
                   if destination.suffix.lower() == ".json" else self.to_markdown())
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Explicitly avoid overwriting source files or an existing report.
        with destination.open("x", encoding="utf-8") as output:
            output.write(content)
