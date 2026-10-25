import os

DASHSCOPE_API_KEY = ""

env_path = os.path.join(os.path.dirname(__file__), ".env")
if os.path.exists(env_path):
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("DASHSCOPE_API_KEY"):
                DASHSCOPE_API_KEY = line.split("=", 1)[1].strip()

if not DASHSCOPE_API_KEY:
    print("未找到API Key！请在项目根目录创建 .env 文件")
    print("文件内容为：DASHSCOPE_API_KEY=sk-你的Key")

MODEL_NAME = "qwen-plus"
TEMPERATURE = 0.3