"""Minimal Qwen HTTPS adapter and an explicitly scripted offline demonstration."""
import json
import socket
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .config import Settings


class LLMError(RuntimeError):
    """Safe user-facing error; never includes response bodies or credentials."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Do not forward a bearer token to a different endpoint through a redirect.
        return None


class QwenClient:
    mode = "通义千问在线审查"
    supports_report_verification = True

    def __init__(self, settings: Settings, transport=None, sleep=time.sleep):
        settings.validate()
        if not settings.api_key:
            raise LLMError("未配置 DASHSCOPE_API_KEY。请设置环境变量或 .env；可先用 --demo 离线演示。")
        self.settings = settings
        self.transport = transport or build_opener(NoRedirect()).open
        self.sleep = sleep

    def complete(self, messages, tools=None, tool_choice="auto"):
        if tool_choice not in ("auto", "none"):
            raise LLMError("工具选择策略无效")
        body = {"model": self.settings.model, "messages": messages,
                "temperature": self.settings.temperature, "max_tokens": 4096,
                "stream": False, "enable_thinking": False}
        if tools:
            body.update(tools=tools, tool_choice=tool_choice)
        request = Request(
            self.settings.base_url + "/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": "Bearer " + self.settings.api_key,
                     "Content-Type": "application/json"}, method="POST",
        )
        for attempt in range(self.settings.max_retries + 1):
            try:
                with self.transport(request, timeout=self.settings.timeout) as response:
                    raw = response.read(1_000_001)
                if len(raw) > 1_000_000:
                    raise LLMError("模型响应过大，已停止处理")
                result = json.loads(raw)
                if not isinstance(result, dict) or not isinstance(result.get("choices"), list) or not result["choices"]:
                    raise LLMError("模型返回的数据格式无效：缺少 choices 列表")
                choice = result["choices"][0]
                if not isinstance(choice, dict):
                    raise LLMError("模型返回的数据格式无效：choice 不是对象")
                if not isinstance(choice.get("finish_reason"), str) or choice["finish_reason"] not in {"stop", "tool_calls"}:
                    raise LLMError("模型响应被截断或未正常完成，请缩小输入后重试")
                message = choice["message"]
                if not isinstance(message, dict) or message.get("role") != "assistant":
                    raise LLMError("模型返回了无效消息")
                return message
            except HTTPError as error:
                status = error.code
                error.close()
                retryable = status == 429 or 500 <= status <= 599
                if not retryable or attempt == self.settings.max_retries:
                    hint = "请检查密钥、地域与权限" if status in {401, 403} else "请检查服务配置或稍后重试"
                    raise LLMError(f"模型请求失败（HTTP {status}），{hint}") from None
            except (URLError, TimeoutError, socket.timeout, ConnectionError, HTTPException, OSError):
                if attempt == self.settings.max_retries:
                    raise LLMError("模型连接失败或超时，已达到重试上限；请检查网络") from None
            except (ValueError, KeyError, IndexError, TypeError, UnicodeDecodeError, RecursionError):
                raise LLMError("模型返回的数据格式无效，请重试或检查模型配置") from None
            self.sleep(min(2 ** attempt, 4))
        raise LLMError("模型请求未完成")


class DemoClient:
    """Scripted protocol fixture; does NOT simulate model intelligence or quality."""
    mode = "离线演示（固定策略 + 本地静态规则，未调用大模型）"
    supports_report_verification = False

    def complete(self, messages, tools=None, tool_choice="auto"):
        if not tools:
            return {"role": "assistant", "content":
                    "当前为离线演示，不生成模型追问回答。请查看报告中的行号和建议；"
                    "配置 DASHSCOPE_API_KEY 后去掉 --demo 即可体验真实追问。"}
        payload = json.loads(messages[1]["content"])
        observations = {m["name"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
        name = None
        if payload["language"] == "python" and "analyze_python" not in observations:
            name = "analyze_python"
        elif "code_stats" not in observations:
            name = "code_stats"
        if name and tool_choice != "none":
            return {"role": "assistant", "content": "", "tool_calls": [{
                "id": "demo_" + name, "type": "function",
                "function": {"name": name, "arguments": "{}"},
            }]}
        analysis = observations.get("analyze_python", {})
        data = analysis.get("data") or {}
        findings = [{k: f[k] for k in ("severity", "line_start", "line_end", "title",
                                      "evidence", "explanation", "suggestion")}
                    for f in data.get("findings", [])]
        limitations = ["离线固定策略仅展示工具调用协议和静态规则，不代表真实模型能力。",
                       "没有执行代码；没有命中规则也不能证明程序正确或安全。"]
        if payload["language"] != "python":
            limitations.append("当前语言没有对应 AST 检查，离线模式只统计代码。")
        elif not analysis:
            limitations.append("预算结束前未完成 Python AST 检查，不能将无发现解释为检查通过。")
        if analysis and not analysis["success"]:
            limitations.append("Python 静态检查失败：" + analysis["error"])
        if data.get("truncated"):
            limitations.append("静态发现超过 30 条，结果已截断。")
        return {"role": "assistant", "content": json.dumps({
            "summary": f"离线静态检查发现 {len(findings)} 个待核对的问题。",
            "findings": findings, "limitations": limitations,
        }, ensure_ascii=False)}
