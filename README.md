# Code Review Workflow v2.0 - 智能代码编写-审查-修复工作流系统

## 项目简介

本项目是一个基于多Agent协作的智能代码工作流系统。通过3个Agent（编码Agent、审查Agent、修复Agent）的协作，实现从需求到高质量代码的自动化流程。

用户只需输入自然语言描述的需求，系统会自动完成：代码编写 → 代码审查 → 代码修复，最终输出高质量的代码。

## 核心特性

- **多Agent协作**：3个Agent各司其职，通过Workflow引擎协作
- **工作流编排**：支持顺序执行的流程控制
- **状态共享**：Agent间通过共享状态传递数据
- **执行日志**：完整记录每一步的执行情况
- **工具集成**：审查Agent集成了代码执行、文件读取等工具
- **上下文记忆**：每个Agent独立维护对话历史，支持追问
- **错误处理**：某一步失败不会导致整个流程崩溃

## 系统架构

用户输入需求 --> 编码Agent(生成代码) --> 审查Agent(审查代码) --> 修复Agent(修复代码) --> 高质量代码

三个Agent通过Workflow引擎管理的共享状态(Shared State)进行数据传递。

## Agent说明

| Agent     | 角色           | 输入                 | 输出                        |
| --------- | -------------- | -------------------- | --------------------------- |
| 编码Agent | Python编程专家 | 用户需求（自然语言） | 完整的Python代码            |
| 审查Agent | 代码审查专家   | 编码Agent生成的代码  | 审查报告（Bug、安全、规范） |
| 修复Agent | 代码修复专家   | 原始代码 + 审查报告  | 修复后的高质量代码          |

## 技术栈

- **编程语言**：Python 3.9+
- **LLM服务**：通义千问（qwen-plus）
- **LLM SDK**：dashscope（阿里云官方SDK）
- **Agent框架**：自研Agent基类 + Workflow引擎
- **工具集成**：文件读取、代码执行、代码统计、语言检测
- **界面**：命令行交互（CLI）

## 快速开始

### 1. 安装依赖

pip install dashscope

### 2. 配置API Key

在项目根目录创建 .env 文件，写入：

DASHSCOPE_API_KEY=sk-你的通义千问APIKey

API Key获取方式：
1. 访问 https://dashscope.console.aliyun.com/
2. 注册并登录阿里云账号
3. 开通百炼大模型服务
4. 在API-KEY管理中创建Key

### 3. 运行程序

python main.py

## 使用方法

| 命令             | 说明                                 |
| ---------------- | ------------------------------------ |
| /workflow        | 启动完整工作流（编码 - 审查 - 修复） |
| /code            | 单独使用编码Agent生成代码            |
| /review 文件路径 | 单独审查代码文件                     |
| /paste           | 粘贴代码进行审查                     |
| /log             | 查看工作流执行日志                   |
| /state           | 查看工作流共享状态                   |
| /chat 问题       | 针对结果追问                         |
| /reset           | 重置所有Agent                        |
| /help            | 显示帮助                             |
| /quit            | 退出程序                             |

### 使用示例

请输入命令 > /workflow

请输入你的需求（描述你想要的程序功能）：
> 写一个学生成绩管理系统，支持添加学生、查询成绩、计算平均分

步骤 1/3：代码生成 (编码Agent)
[成功] 步骤 1 完成

步骤 2/3：代码审查 (审查Agent)
[成功] 步骤 2 完成

步骤 3/3：代码修复 (修复Agent)
[成功] 步骤 3 完成

## 项目结构

code-review-workflow/
├── main.py            # 主程序入口（命令行交互）
├── agent.py           # 3个Agent的定义（编码、审查、修复）
├── workflow.py        # Workflow引擎（流程编排、状态管理）
├── prompts.py         # 所有Prompt模板
├── tools.py           # 工具定义（文件读取、代码执行等）
├── config.py          # 配置文件（API Key、模型选择）
├── requirements.txt   # 项目依赖
├── README.md          # 项目说明（本文件）
├── Design.md          # 设计文档
├── .env               # API Key
├── .gitignore         # Git忽略配置
└── examples/          # 示例代码
    └── sample.py      # 测试用的示例代码