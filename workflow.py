class WorkflowEngine:

    def __init__(self, name="默认工作流"):

        self.name = name

        self.steps = []

        self.shared_state = {}

        self.execution_log = []

        print(f"工作流引擎 [{self.name}] 已创建")

    def add_step(self, step_name, agent_name, execute_func, input_key, output_key):

        step = {
            "step_name": step_name,
            "agent_name": agent_name,
            "execute_func": execute_func,
            "input_key": input_key,
            "output_key": output_key
        }
        self.steps.append(step)
        print(f"  已添加步骤：{step_name} ({agent_name})")

    def run(self, user_input, input_key="user_requirement"):

        self.shared_state = {}
        self.execution_log = []

        self.shared_state[input_key] = user_input

        total_steps = len(self.steps)
        print("\n" + "=" * 60)
        print(f"工作流 [{self.name}] 开始执行")
        print(f"共 {total_steps} 个步骤")
        print(f"用户输入：{user_input[:50]}...")
        print("=" * 60)

        for i, step in enumerate(self.steps):
            step_num = i + 1
            print(f"\n{'─' * 60}")
            print(f"步骤 {step_num}/{total_steps}：{step['step_name']}")
            print(f"执行者：{step['agent_name']}")
            print(f"输入来源：{step['input_key']}")
            print(f"{'─' * 60}")

            try:
                step_input = self.shared_state.get(step["input_key"], "")

                if not step_input:
                    raise ValueError(f"输入数据 '{step['input_key']}' 为空")

                result = step["execute_func"](step_input)

                self.shared_state[step["output_key"]] = result

                self.execution_log.append({
                    "step_num": step_num,
                    "step_name": step["step_name"],
                    "agent_name": step["agent_name"],
                    "status": "success",
                    "input_key": step["input_key"],
                    "output_key": step["output_key"]
                })

                print(f"\n[成功] 步骤 {step_num} ({step['step_name']}) 执行完成")

            except Exception as e:
                error_msg = str(e)
                print(f"\n[失败] 步骤 {step_num} ({step['step_name']}) 执行失败：{error_msg}")

                self.execution_log.append({
                    "step_num": step_num,
                    "step_name": step["step_name"],
                    "agent_name": step["agent_name"],
                    "status": "failed",
                    "error": error_msg
                })

                self.shared_state[step["output_key"]] = f"[上一步失败] {error_msg}"

        print("\n" + "=" * 60)
        print(f"工作流 [{self.name}] 执行完成")
        print("=" * 60)

        return self.shared_state

    def get_result(self, key):
        return self.shared_state.get(key, None)

    def print_log(self):
        print("\n" + "=" * 60)
        print("执行日志")
        print("=" * 60)

        for log in self.execution_log:
            if log["status"] == "success":
                status_str = "成功"
            else:
                status_str = "失败"

            print(f"  步骤{log['step_num']}  [{status_str}]  "
                  f"{log['step_name']} ({log['agent_name']})")

            if log["status"] == "failed":
                print(f"         错误信息：{log['error']}")

        total = len(self.execution_log)
        success = sum(1 for log in self.execution_log if log["status"] == "success")
        failed = total - success
        print(f"\n  总计：{total} 步 | 成功：{success} | 失败：{failed}")
        print("=" * 60)

    def print_state(self):
        print("\n" + "=" * 60)
        print("共享状态")
        print("=" * 60)

        for key, value in self.shared_state.items():
            preview = str(value)[:200]
            if len(str(value)) > 200:
                preview += "..."
            print(f"\n  [{key}]:")
            print(f"  {preview}")

        print("\n" + "=" * 60)