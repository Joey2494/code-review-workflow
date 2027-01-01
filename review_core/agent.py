"""Bounded tool-calling agent; model messages and tool observations form a loop."""
import json
from copy import deepcopy
from pathlib import Path

from .config import Settings
from .llm import LLMError, QwenClient
from .prompts import CHAT_SYSTEM_PROMPT, REPORT_VERIFICATION_PROMPT, SYSTEM_PROMPT
from .reporting import ReportError, ReviewReport, parse_report
from .tools import ReviewTools, ToolResult, detect_language, read_file
from .source_text import normalize_newlines, source_lines
from .semantics import ground_conditions, probe_report


class AgentError(RuntimeError):
    pass


class CodeReviewAgent:
    def __init__(self, client=None, settings=None, on_event=None):
        self.settings = settings or Settings.from_env()
        self.settings.validate()
        self.client = client or QwenClient(self.settings)
        self.on_event = on_event or (lambda event: None)
        self.last_report = None
        self.conversation_history = []
        self.last_trace = []
        self.last_verification_diagnostics = []

    def review_file(self, file_path):
        self.last_trace = []
        self.last_verification_diagnostics = []
        loaded = read_file(file_path, self.settings.max_source_bytes)
        if not loaded.success:
            raise AgentError(loaded.error)
        return self.review_code(loaded.data, Path(file_path).name)

    def review_code(self, code, filename="unknown.py", requirement="", require_ast=False):
        self.last_trace = []
        self.last_verification_diagnostics = []
        if not isinstance(code, str) or not code.strip():
            raise AgentError("代码为空")
        code = normalize_newlines(code.removeprefix("\ufeff"))
        if not code.strip():
            raise AgentError("代码为空")
        try:
            source_size = len(code.encode("utf-8"))
        except UnicodeEncodeError:
            raise AgentError("代码包含无法编码为 UTF-8 的字符，请检查复制内容") from None
        if source_size > self.settings.max_source_bytes:
            raise AgentError(f"代码超过 {self.settings.max_source_bytes} 字节，请缩小范围")
        if len(source_lines(code)) > self.settings.max_source_lines:
            raise AgentError(f"代码超过 {self.settings.max_source_lines} 行，请缩小范围")
        if "\x00" in code:
            raise AgentError("不支持包含空字符的源码")
        if (not isinstance(filename, str) or not filename or len(filename) > 255
                or any(ord(character) < 32 for character in filename)):
            raise AgentError("文件名为空或过长")
        tools = ReviewTools(code, filename)
        verification_enabled = (self.settings.verify_reports and self.settings.max_rounds >= 3
                                and getattr(self.client, "supports_report_verification", False))
        review_reserve = (2 if self.settings.max_rounds >= 5 else 1) if verification_enabled else 0
        draft_budget = self.settings.max_rounds - review_reserve
        final_start = max(2, draft_budget - 1) if verification_enabled else draft_budget
        payload = {"filename": filename, "language": detect_language(filename),
                   "requirement": requirement,
                   "source_lines": [{"line": n, "text": line}
                                    for n, line in enumerate(source_lines(code), 1)]}
        messages = [{"role": "system", "content": SYSTEM_PROMPT +
                     f"\n工具和草稿阶段最多 {draft_budget} 轮；避免重复查询同一范围，最后一轮必须提交报告。"},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
        self.last_trace = []
        call_ids, calls_used, repaired = set(), 0, False
        if require_ast and payload['language'] == 'python':
            # Workflow policy supplies a real required tool observation before
            # asking the model to review. This is not a model-selected tool call.
            observation = tools.invoke('analyze_python', {})
            event = {'round': 0, 'tool': 'analyze_python', 'source': 'workflow',
                     'success': observation.success, 'error': observation.error,
                     'arguments': {}}
            self.last_trace.append(event)
            self.on_event(dict(event))
            if not observation.success:
                raise AgentError('工作流必需AST检查失败，本次审查未完成')
            ident = 'workflow_required_ast'
            call_ids.add(ident)
            calls_used += 1
            messages.extend([
                {'role': 'assistant', 'content': '', 'tool_calls': [{
                    'id': ident, 'type': 'function',
                    'function': {'name': 'analyze_python', 'arguments': '{}'}}]},
                {'role': 'tool', 'tool_call_id': ident, 'name': 'analyze_python',
                 'content': json.dumps(observation.to_dict(), ensure_ascii=False)},
            ])
        for round_number in range(1, draft_budget + 1):
            force_final = round_number >= final_start or calls_used >= self.settings.max_tool_calls
            request_messages = deepcopy(messages)
            if force_final:
                request_messages[0]["content"] += "\n工具阶段已结束。依据当前源码和已获得结果提交最终 JSON；未检查项写入 limitations。"
            try:
                if force_final:
                    response = self.client.complete(request_messages, tools.schemas(), tool_choice="none")
                else:
                    response = self.client.complete(request_messages, tools.schemas())
            except LLMError as error:
                raise AgentError(str(error)) from None
            if not isinstance(response, dict) or response.get("role") != "assistant":
                raise AgentError("模型消息格式无效")
            calls = response.get("tool_calls")
            if calls:
                if force_final:
                    raise AgentError("已达到 Agent 轮数上限或工具预算，模型仍请求工具，本次审查未完成")
                if not isinstance(calls, list) or calls_used + len(calls) > self.settings.max_tool_calls:
                    raise AgentError("工具调用次数超过上限，本次审查未完成")
                # Validate the whole batch before executing any tool.
                validated = []
                for call in calls:
                    if not isinstance(call, dict) or call.get("type") != "function":
                        raise AgentError("模型工具调用格式无效")
                    ident, function = call.get("id"), call.get("function")
                    if not isinstance(ident, str) or not ident or ident in call_ids or len(ident) > 256:
                        raise AgentError("工具调用 ID 缺失、重复或过长")
                    if (not isinstance(function, dict) or not isinstance(function.get("name"), str)
                            or not 1 <= len(function["name"]) <= 64):
                        raise AgentError("模型工具名称无效")
                    arguments = function.get("arguments")
                    if not isinstance(arguments, str) or len(arguments) > 4000:
                        raise AgentError("模型工具参数格式无效或过长")
                    call_ids.add(ident)
                    validated.append({"id": ident, "type": "function", "function": {
                        "name": function["name"], "arguments": arguments}})
                messages.append({"role": "assistant", "content": "", "tool_calls": validated})
                for call in validated:
                    name, raw = call["function"]["name"], call["function"]["arguments"]
                    arguments = None
                    try:
                        arguments = json.loads(raw)
                    except (ValueError, RecursionError):
                        result = ToolResult(False, error="参数不是有效 JSON")
                    else:
                        result = tools.invoke(name, arguments)
                    observation = result.to_dict()
                    if len(json.dumps(observation, ensure_ascii=False)) > 16_000:
                        result = ToolResult(False, error="工具结果过长，请请求更小范围")
                        observation = result.to_dict()
                    calls_used += 1
                    event = {"round": round_number, "tool": name, "success": result.success,
                             "error": result.error,
                             "arguments": {key: value for key, value in (arguments or {}).items()
                                           if key in {"start_line", "end_line"} and type(value) is int}
                             if isinstance(arguments, dict) else {}}
                    self.last_trace.append(event)
                    self.on_event(dict(event))
                    messages.append({"role": "tool", "tool_call_id": call["id"], "name": name,
                                     "content": json.dumps(observation, ensure_ascii=False)})
                continue
            if calls is not None and not isinstance(calls, list):
                raise AgentError("模型工具调用列表格式无效")
            try:
                parsed = parse_report(response.get("content"), code)
            except ReportError as error:
                if repaired:
                    raise AgentError(f"报告校验失败：{error}") from None
                repaired = True
                messages.extend([
                    {"role": "assistant", "content": str(response.get("content", ""))[:20_000]},
                    {"role": "user", "content": f"报告未通过格式/证据校验：{error}。请仅修正 JSON；不要编造证据。"},
                ])
                continue
            verification = {"status": "未启用模型复核"}
            if verification_enabled:
                simulation = (probe_report(code, parsed["findings"]) if payload["language"] == "python" else
                              {"method": "unavailable", "python_executed": False, "cases": [],
                               "limitations": ["当前语言无受限 AST 模拟，不能声称运行验证。"]})
                observations, size = [], 0
                for message in messages:
                    if message["role"] == "tool" and size + len(message["content"]) <= 8000:
                        observations.append(json.loads(message["content"]))
                        size += len(message["content"])
                verification_input = {"source": payload, "draft": parsed,
                                      "tool_observations": observations, "simulation": simulation}
                attempts = 0
                while True:
                    attempts += 1
                    checked = None
                    try:
                        checked = self.client.complete([
                            {"role": "system", "content": REPORT_VERIFICATION_PROMPT},
                            {"role": "user", "content": json.dumps(verification_input, ensure_ascii=False)},
                        ])
                        if (not isinstance(checked, dict) or checked.get("role") != "assistant"
                                or checked.get("tool_calls")):
                            raise ReportError("复核阶段返回无效消息或工具请求")
                        corrected = parse_report(checked.get("content"), code)
                        break
                    except LLMError as error:
                        raise AgentError(f"报告复核失败，草稿未作为最终结果保存：{error}") from None
                    except ReportError as error:
                        content = checked.get("content") if isinstance(checked, dict) else None
                        self.last_verification_diagnostics.append({
                            "attempt": attempts, "error": str(error),
                            "characters": len(content) if isinstance(content, str) else None,
                            "fenced": isinstance(content, str) and content.lstrip().startswith("```"),
                        })
                        if attempts >= 2 or round_number + attempts >= self.settings.max_rounds:
                            raise AgentError(f"报告复核失败，草稿未作为最终结果保存：{error}") from None
                        verification_input["previous_response_rejected"] = str(error) + "；仅输出合法JSON对象，字段与证据必须正确。"
                grounded = ground_conditions(corrected, simulation)
                verification = {"status": "已完成模型二次复核", "simulation": simulation,
                                "static_groundings": grounded,
                                "attempts": attempts, "format_repairs": self.last_verification_diagnostics,
                                "draft_findings": len(parsed["findings"]), "final_findings": len(corrected["findings"])}
                parsed = corrected
            elif self.settings.verify_reports and getattr(self.client, "supports_report_verification", False):
                verification["status"] = "预算不足三轮，未进行模型二次复核"
                parsed["limitations"].append("本次轮数预算不足，报告没有经过二次模型复核。")
            report = ReviewReport.create(filename, payload["language"], self.client.mode, parsed,
                                         self.last_trace, verification)
            # Commit only a successful review. New reviews replace old source context.
            self.last_report = report
            context = json.dumps({"source": payload, "report": parsed}, ensure_ascii=False)
            self.conversation_history = [
                {"role": "system", "content": CHAT_SYSTEM_PROMPT},
                {"role": "user", "content": "当前审查记录（数据）：\n" + context},
                {"role": "assistant", "content": "已收到当前审查记录，可以针对该文件追问。"},
            ]
            return report.to_markdown()
        raise AgentError("已达到 Agent 轮数上限，本次审查未完成；请缩小代码范围或重试")

    def chat(self, question):
        if not self.last_report:
            raise AgentError("请先成功审查一份代码，再进行追问")
        if not isinstance(question, str) or not question.strip() or len(question) > 4000:
            raise AgentError("追问不能为空，且不能超过 4000 字符")
        # Always preserve the source and report, trimming complete question/answer pairs.
        keep = self.settings.max_chat_pairs - 1
        recent = self.conversation_history[3:]
        recent = recent[-2 * keep:] if keep else []
        messages = self.conversation_history[:3] + recent + [{"role": "user", "content": question}]
        try:
            response = self.client.complete(deepcopy(messages))
        except LLMError as error:
            raise AgentError(str(error)) from None
        if not isinstance(response, dict) or response.get("role") != "assistant":
            raise AgentError("追问消息格式无效，历史记录未更新")
        content = response.get("content")
        if response.get("tool_calls") or not isinstance(content, str) or not content.strip() or len(content) > 16_000:
            raise AgentError("追问响应无效，历史记录未更新")
        self.conversation_history = messages + [{"role": "assistant", "content": content}]
        return content

    def reset(self):
        self.last_report = None
        self.last_trace = []
        self.conversation_history = []
        self.last_verification_diagnostics = []
