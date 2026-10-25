import dashscope
from dashscope import Generation
from config import DASHSCOPE_API_KEY, MODEL_NAME, TEMPERATURE
from prompts import (
    CODING_SYSTEM_PROMPT, REVIEW_SYSTEM_PROMPT, FIX_SYSTEM_PROMPT,
    CODING_PROMPT, REVIEW_PROMPT, FIX_PROMPT, CHAT_PROMPT
)
from tools import read_file, execute_code, count_lines, detect_language


class BaseAgent:
    def __init__(self, system_prompt, agent_name="Agent"):
        dashscope.api_key = DASHSCOPE_API_KEY

        self.agent_name = agent_name

        self.conversation_history = []

        self.conversation_history.append({
            "role": "system",
            "content": system_prompt
        })

        print(f"[{self.agent_name}] 已初始化")

    def call_llm(self, messages: list) -> str:
        try:
            response = Generation.call(
                model=MODEL_NAME,
                messages=messages,
                temperature=TEMPERATURE,
                result_format='message'
            )

            if response.status_code == 200:
                return response.output.choices[0].message.content
            else:
                return f"LLM调用失败：{response.code} - {response.message}"

        except Exception as e:
            return f"LLM调用异常：{str(e)}"

    def chat(self, user_message: str) -> str:

        self.conversation_history.append({
            "role": "user",
            "content": user_message
        })


        response = self.call_llm(self.conversation_history)


        self.conversation_history.append({
            "role": "assistant",
            "content": response
        })

        return response

    def reset(self):

        system_msg = self.conversation_history[0]
        self.conversation_history = [system_msg]
        print(f"[{self.agent_name}] 对话历史已重置")


class CodingAgent(BaseAgent):

    def __init__(self):
        # 调用父类的初始化方法，传入编码Agent专用的系统提示词
        super().__init__(CODING_SYSTEM_PROMPT, "编码Agent")

    def generate_code(self, requirement: str) -> str:
        print(f"\n[编码Agent] 收到需求，开始生成代码...")

        message = CODING_PROMPT.format(requirement=requirement)

        result = self.chat(message)

        print(f"[编码Agent] 代码生成完成")
        return result


class ReviewAgent(BaseAgent):

    def __init__(self):
        super().__init__(REVIEW_SYSTEM_PROMPT, "审查Agent")

        self.tools = {
            "read_file": read_file,
            "execute_code": execute_code,
            "count_lines": count_lines,
            "detect_language": detect_language
        }

    def use_tool(self, tool_name: str, **kwargs):
        if tool_name in self.tools:
            print(f"  [审查Agent] 调用工具：{tool_name}")
            result = self.tools[tool_name](**kwargs)
            return result
        else:
            return f"未找到工具：{tool_name}"

    def extract_code(self, text: str) -> str:

        if "```python" in text:
            parts = text.split("```python")
            if len(parts) > 1:
                code_part = parts[1].split("```")[0]
                return code_part.strip()

        if "```" in text:
            parts = text.split("```")
            if len(parts) > 1:
                return parts[1].strip()

        return text

    def review_code(self, code_text: str) -> str:
        print(f"\n[审查Agent] 收到代码，开始审查...")

        pure_code = self.extract_code(code_text)

        stats = self.use_tool("count_lines", code=pure_code)
        print(f"  [审查Agent] 代码统计：{stats}")

        exec_result = self.use_tool("execute_code", code=pure_code, language="python")
        print(f"  [审查Agent] 执行结果：{exec_result[:80]}...")

        message = REVIEW_PROMPT.format(code=code_text)
        message += f"\n\n--- 工具分析结果 ---\n"
        message += f"代码统计：{stats}\n"
        message += f"执行结果：{exec_result}\n"

        result = self.chat(message)

        print(f"[审查Agent] 审查完成")
        return result

    def review_file(self, file_path: str) -> str:

        print(f"\n[审查Agent] 读取文件：{file_path}")
        code = self.use_tool("read_file", file_path=file_path)

        if code.startswith("错误"):
            return code

        return self.review_code(code)


class FixAgent(BaseAgent):

    def __init__(self):

        super().__init__(FIX_SYSTEM_PROMPT, "修复Agent")

    def fix_code(self, workflow_input: str) -> str:
        print(f"\n[修复Agent] 收到审查报告，开始修复代码...")

        result = self.chat(workflow_input)

        print(f"[修复Agent] 代码修复完成")
        return result