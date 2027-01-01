"""Environment-based settings; secrets live only in ignored .env or environment."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse


def read_env_file(path: Path) -> dict:
    if not path.exists():
        return {}
    values = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key.isidentifier():
            raise ValueError(f".env 第 {number} 行格式无效，请参考 .env.example")
        if value.startswith('"'):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                raise ValueError(f".env 第 {number} 行引号格式无效") from None
            if not isinstance(value, str):
                raise ValueError(f".env 第 {number} 行必须为字符串")
        values[key] = value
    return values


@dataclass(frozen=True)
class Settings:
    api_key: str = field(default="", repr=False)
    model: str = "qwen-plus"
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    temperature: float = 0.3
    timeout: float = 45.0
    max_retries: int = 2
    max_rounds: int = 6
    max_tool_calls: int = 10
    max_source_bytes: int = 24_000
    max_source_lines: int = 600
    max_chat_pairs: int = 3
    verify_reports: bool = True

    @classmethod
    def from_env(cls, environ=None, env_path=None):
        values = read_env_file(env_path or Path(__file__).with_name(".env"))
        values.update(os.environ if environ is None else environ)
        verification = values.get("VERIFY_REPORTS", "true").strip().lower()
        if verification not in {"true", "false"}:
            raise ValueError("VERIFY_REPORTS 只能填写 true 或 false")
        try:
            settings = cls(
                api_key=values.get("DASHSCOPE_API_KEY", "").strip(),
                model=values.get("MODEL_NAME", "qwen-plus").strip(),
                base_url=values.get("DASHSCOPE_BASE_URL", cls.base_url).rstrip("/"),
                temperature=float(values.get("TEMPERATURE", "0.3")),
                timeout=float(values.get("REQUEST_TIMEOUT", "45")),
                max_retries=int(values.get("MAX_RETRIES", "2")),
                verify_reports=verification == "true",
            )
        except (TypeError, ValueError):
            raise ValueError("配置中的数值无效，请参考 .env.example") from None
        settings.validate()
        return settings

    def validate(self):
        if type(self.verify_reports) is not bool:
            raise ValueError("verify_reports 必须为布尔值")
        url = urlparse(self.base_url)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.query or url.fragment):
            raise ValueError("DASHSCOPE_BASE_URL 必须是不含凭据和查询参数的 HTTPS 地址")
        if not self.model or not 0 < self.temperature < 2:
            raise ValueError("模型不能为空，温度必须在 0 与 2 之间")
        if not 1 <= self.timeout <= 120 or not 0 <= self.max_retries <= 3:
            raise ValueError("超时范围为 1–120 秒，重试次数范围为 0–3")
        for value in (self.max_rounds, self.max_tool_calls, self.max_source_bytes,
                      self.max_source_lines, self.max_chat_pairs):
            if type(value) is not int or value < 1:
                raise ValueError("资源上限必须是正整数")
