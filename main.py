from agent import CodingAgent, ReviewAgent, FixAgent
from workflow import WorkflowEngine
from prompts import FIX_PROMPT, CHAT_PROMPT


def print_banner():
    """打印欢迎横幅"""
    print("""
============================================================
        Code Review Workflow v2.0
        智能代码 编写-审查-修复 工作流系统
============================================================
    """)


def print_help():

    print("""
使用说明：

  Workflow模式（核心功能）：
  /workflow            - 启动完整工作流（编码 -> 审查 -> 修复）

  单独功能：
  /code                - 单独使用编码Agent生成代码
  /review <文件路径>   - 单独使用审查Agent审查文件
  /paste               - 粘贴代码让审查Agent审查

  工作流管理：
  /log                 - 查看上次工作流的执行日志
  /state               - 查看工作流的共享状态

  对话功能：
  /chat                - 针对结果进行追问
  直接输入文字          - 也会当作追问处理

  其他：
  /reset               - 重置所有Agent的对话历史
  /help                - 显示帮助
  /quit                - 退出程序
    """)


def create_workflow(coding_agent, review_agent, fix_agent):

    workflow = WorkflowEngine(name="代码编写-审查-修复流程")

    workflow.add_step(
        step_name="代码生成",
        agent_name="编码Agent",
        execute_func=coding_agent.generate_code,
        input_key="user_requirement",
        output_key="generated_code"
    )

    workflow.add_step(
        step_name="代码审查",
        agent_name="审查Agent",
        execute_func=review_agent.review_code,
        input_key="generated_code",
        output_key="review_report"
    )

    workflow.add_step(
        step_name="代码修复",
        agent_name="修复Agent",
        execute_func=fix_agent.fix_code,
        input_key="fix_input",
        output_key="fixed_code"
    )

    return workflow


def run_workflow(workflow):

    print("\n请输入你的需求（描述你想要的程序功能）：")
    requirement = input("> ").strip()

    if not requirement:
        print("需求不能为空")
        return

    workflow.shared_state = {}
    workflow.execution_log = []


    workflow.shared_state["user_requirement"] = requirement

    total_steps = len(workflow.steps)
    print("\n" + "=" * 60)
    print(f"工作流 [{workflow.name}] 开始执行")
    print(f"共 {total_steps} 个步骤")
    print("=" * 60)


    step1 = workflow.steps[0]
    print(f"\n{'─' * 60}")
    print(f"步骤 1/{total_steps}：{step1['step_name']} ({step1['agent_name']})")
    print(f"{'─' * 60}")

    try:
        step_input = workflow.shared_state.get(step1["input_key"], "")
        result = step1["execute_func"](step_input)
        workflow.shared_state[step1["output_key"]] = result
        workflow.execution_log.append({
            "step_num": 1,
            "step_name": step1["step_name"],
            "agent_name": step1["agent_name"],
            "status": "success",
            "input_key": step1["input_key"],
            "output_key": step1["output_key"]
        })
        print(f"\n[成功] 步骤 1 完成")
    except Exception as e:
        print(f"\n[失败] 步骤 1 失败：{e}")
        workflow.execution_log.append({
            "step_num": 1,
            "step_name": step1["step_name"],
            "agent_name": step1["agent_name"],
            "status": "failed",
            "error": str(e)
        })
        return


    step2 = workflow.steps[1]
    print(f"\n{'─' * 60}")
    print(f"步骤 2/{total_steps}：{step2['step_name']} ({step2['agent_name']})")
    print(f"{'─' * 60}")

    try:
        step_input = workflow.shared_state.get(step2["input_key"], "")
        result = step2["execute_func"](step_input)
        workflow.shared_state[step2["output_key"]] = result
        workflow.execution_log.append({
            "step_num": 2,
            "step_name": step2["step_name"],
            "agent_name": step2["agent_name"],
            "status": "success",
            "input_key": step2["input_key"],
            "output_key": step2["output_key"]
        })
        print(f"\n[成功] 步骤 2 完成")
    except Exception as e:
        print(f"\n[失败] 步骤 2 失败：{e}")
        workflow.execution_log.append({
            "step_num": 2,
            "step_name": step2["step_name"],
            "agent_name": step2["agent_name"],
            "status": "failed",
            "error": str(e)
        })
        return


    generated_code = workflow.shared_state.get("generated_code", "")
    review_report = workflow.shared_state.get("review_report", "")
    fix_input = FIX_PROMPT.format(code=generated_code, review_report=review_report)
    workflow.shared_state["fix_input"] = fix_input


    step3 = workflow.steps[2]
    print(f"\n{'─' * 60}")
    print(f"步骤 3/{total_steps}：{step3['step_name']} ({step3['agent_name']})")
    print(f"{'─' * 60}")

    try:
        step_input = workflow.shared_state.get(step3["input_key"], "")
        result = step3["execute_func"](step_input)
        workflow.shared_state[step3["output_key"]] = result
        workflow.execution_log.append({
            "step_num": 3,
            "step_name": step3["step_name"],
            "agent_name": step3["agent_name"],
            "status": "success",
            "input_key": step3["input_key"],
            "output_key": step3["output_key"]
        })
        print(f"\n[成功] 步骤 3 完成")
    except Exception as e:
        print(f"\n[失败] 步骤 3 失败：{e}")
        workflow.execution_log.append({
            "step_num": 3,
            "step_name": step3["step_name"],
            "agent_name": step3["agent_name"],
            "status": "failed",
            "error": str(e)
        })
        return


    print("\n" + "=" * 60)
    print("工作流执行完成 - 最终结果")
    print("=" * 60)

    print("\n--- 1. 编码Agent生成的代码 ---")
    print(workflow.shared_state.get("generated_code", "无"))

    print("\n--- 2. 审查Agent的审查报告 ---")
    print(workflow.shared_state.get("review_report", "无"))

    print("\n--- 3. 修复Agent修复后的代码 ---")
    print(workflow.shared_state.get("fixed_code", "无"))


    workflow.print_log()


def main():

    print_banner()

    try:
        print("正在初始化Agent...")
        coding_agent = CodingAgent()
        review_agent = ReviewAgent()
        fix_agent = FixAgent()
    except Exception as e:
        print(f"Agent初始化失败：{e}")
        return

    workflow = create_workflow(coding_agent, review_agent, fix_agent)

    print_help()


    while True:
        try:
            user_input = input("\n请输入命令 > ").strip()

            if not user_input:
                continue

            if user_input in ["/quit", "/exit", "/q"]:
                print("再见！")
                break


            elif user_input == "/help":
                print_help()


            elif user_input == "/workflow":
                run_workflow(workflow)


            elif user_input == "/code":
                print("\n请输入你的需求：")
                req = input("> ").strip()
                if req:
                    result = coding_agent.generate_code(req)
                    print("\n" + "=" * 50)
                    print(result)
                    print("=" * 50)


            elif user_input.startswith("/review"):
                parts = user_input.split(maxsplit=1)
                if len(parts) < 2:
                    print("请指定文件路径，例如：/review examples/sample.py")
                    continue
                file_path = parts[1]
                report = review_agent.review_file(file_path)
                print("\n" + "=" * 50)
                print(report)
                print("=" * 50)


            elif user_input == "/paste":
                print("请粘贴代码（输入 'END' 结束）：")
                lines = []
                while True:
                    line = input()
                    if line.strip() == "END":
                        break
                    lines.append(line)
                code = "\n".join(lines)
                if not code.strip():
                    print("代码为空")
                    continue
                report = review_agent.review_code(code)
                print("\n" + "=" * 50)
                print(report)
                print("=" * 50)


            elif user_input == "/log":
                if workflow.execution_log:
                    workflow.print_log()
                else:
                    print("暂无执行日志，请先运行 /workflow")


            elif user_input == "/state":
                if workflow.shared_state:
                    workflow.print_state()
                else:
                    print("暂无状态数据，请先运行 /workflow")


            elif user_input.startswith("/chat"):
                question = user_input.replace("/chat", "").strip()
                if not question:
                    question = input("请输入你的问题：").strip()
                if question:
                    response = review_agent.chat(
                        CHAT_PROMPT.format(question=question)
                    )
                    print(f"\n{response}")

            elif user_input == "/reset":
                coding_agent.reset()
                review_agent.reset()
                fix_agent.reset()
                workflow.shared_state = {}
                workflow.execution_log = []
                print("所有Agent和工作流状态已重置")

            else:
                response = review_agent.chat(
                    CHAT_PROMPT.format(question=user_input)
                )
                print(f"\n{response}")

        except KeyboardInterrupt:
            print("\n再见！")
            break
        except Exception as e:
            print(f"发生错误：{e}")
            print("请重试...")


if __name__ == "__main__":
    main()