"""Bounded interpretation of a small pure-data AST subset, never exec/eval.

This is not a Python sandbox or a complete Python implementation. No imports,
filesystem, network, user-defined calls, attributes other than list mutations,
or arbitrary objects are available. Unsupported constructs stay unsupported.
"""
import ast
import json
import math
import operator
import re
from copy import deepcopy


class Unsupported(ValueError):
    pass


class Returned(Exception):
    def __init__(self, value):
        self.value = value


def check_data(value, depth=0, budget=None):
    budget = [256] if budget is None else budget
    budget[0] -= 1
    if depth > 8 or budget[0] < 0:
        raise Unsupported("数据嵌套或总量超限")
    kind = type(value)
    if value is None or kind is bool:
        return
    if kind in (int, float):
        if not math.isfinite(value) or abs(value) > 10 ** 12:
            raise Unsupported("数值超出受限模拟范围")
        return
    if kind is str and len(value) <= 256:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise Unsupported("字符串无法表示为 UTF-8") from None
        return
    if kind is list and len(value) <= 32:
        for item in value:
            check_data(item, depth + 1, budget)
        return
    if kind is dict and len(value) <= 32 and all(type(key) is str for key in value):
        for key, item in value.items():
            check_data(key, depth + 1, budget)
            check_data(item, depth + 1, budget)
        return
    raise Unsupported("只支持有界 JSON 纯数据")


class Machine:
    def __init__(self):
        self.steps = 0
        self.line = 1
        self.trace = []

    def tick(self, node):
        self.line = getattr(node, "lineno", self.line)
        self.steps += 1
        if self.steps > 500:
            raise Unsupported("模拟步骤超限")

    def record(self, node, operation, env):
        if len(self.trace) < 16:
            self.trace.append({"line": node.lineno, "operation": operation,
                               "locals": deepcopy(env)})

    def expression(self, node, env):
        self.tick(node)
        if isinstance(node, ast.Constant):
            value = node.value
        elif isinstance(node, ast.Name):
            if node.id not in env:
                raise Unsupported("不读取模块全局变量或外部对象")
            value = env[node.id]
        elif isinstance(node, ast.List):
            value = [self.expression(item, env) for item in node.elts]
        elif isinstance(node, ast.Dict):
            value = {self.expression(key, env): self.expression(item, env)
                     for key, item in zip(node.keys, node.values) if key is not None}
            if any(key is None for key in node.keys):
                raise Unsupported("不支持字典展开")
        elif isinstance(node, ast.Subscript):
            value = self.expression(node.value, env)[self.expression(node.slice, env)]
        elif isinstance(node, ast.UnaryOp):
            functions = {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Not: operator.not_}
            if type(node.op) not in functions:
                raise Unsupported("不支持该一元操作")
            value = functions[type(node.op)](self.expression(node.operand, env))
        elif isinstance(node, ast.BinOp):
            left, right = self.expression(node.left, env), self.expression(node.right, env)
            functions = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
                         ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
            if type(node.op) not in functions:
                raise Unsupported("不支持幂、位运算或其他复杂运算")
            if isinstance(node.op, ast.Mult) and (type(left) in (list, str) or type(right) in (list, str)):
                sequence, number = (left, right) if type(left) in (list, str) else (right, left)
                if type(number) is not int or len(sequence) * max(number, 0) > 32:
                    raise Unsupported("序列重复超限")
            if isinstance(node.op, ast.Add) and type(left) in (list, str) and type(right) is type(left):
                if len(left) + len(right) > 32:
                    raise Unsupported("序列拼接超限")
            if isinstance(node.op, ast.Mod) and (type(left) is str or type(right) is str):
                raise Unsupported("不支持格式化字符串")
            value = functions[type(node.op)](left, right)
        elif isinstance(node, ast.Compare):
            functions = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
                         ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
                         ast.Is: operator.is_, ast.IsNot: operator.is_not}
            left, value = self.expression(node.left, env), True
            for op, expression in zip(node.ops, node.comparators):
                if type(op) not in functions:
                    raise Unsupported("不支持该比较")
                right = self.expression(expression, env)
                if isinstance(op, (ast.Is, ast.IsNot)) and not (
                        left is None or right is None or type(left) in (bool, list, dict)
                        or type(right) in (bool, list, dict)):
                    raise Unsupported("不模拟数值或字符串驻留造成的身份比较")
                if not functions[type(op)](left, right):
                    value = False
                    break
                left = right
        elif isinstance(node, ast.IfExp):
            value = self.expression(node.body if self.expression(node.test, env) else node.orelse, env)
        elif isinstance(node, ast.Call):
            if node.keywords or any(isinstance(arg, ast.Starred) for arg in node.args):
                raise Unsupported("不支持关键字或展开调用")
            args = [self.expression(arg, env) for arg in node.args]
            if isinstance(node.func, ast.Name) and node.func.id in {"len", "sum", "abs", "range"}:
                if node.func.id in env:
                    raise Unsupported("不假设被遮蔽的名称仍为内置函数")
                if node.func.id == "range":
                    if not 1 <= len(args) <= 3 or any(type(arg) is not int for arg in args):
                        raise Unsupported("range 参数无效")
                    sequence = range(*args)
                    if len(sequence) > 32:
                        raise Unsupported("range 长度超限")
                    value = sequence
                else:
                    if len(args) != 1:
                        raise Unsupported("内置函数参数数量不支持")
                    value = {"len": len, "sum": sum, "abs": abs}[node.func.id](*args)
            elif isinstance(node.func, ast.Attribute) and node.func.attr in {"append", "remove", "clear"}:
                if not isinstance(node.func.value, ast.Name):
                    raise Unsupported("列表方法只允许直接的局部名称接收者")
                target = self.expression(node.func.value, env)
                if type(target) is not list:
                    raise Unsupported("仅允许有界列表操作")
                required = 0 if node.func.attr == "clear" else 1
                if len(args) != required or (node.func.attr == "append" and len(target) >= 32):
                    raise Unsupported("列表操作参数或长度超限")
                # Explicit builtins on validated plain data, never arbitrary getattr.
                if node.func.attr == "append":
                    target.append(args[0])
                elif node.func.attr == "remove":
                    target.remove(args[0])
                else:
                    target.clear()
                check_data(target)
                self.record(node, node.func.attr, env)
                value = None
            else:
                raise Unsupported("禁止外部调用、递归、文件或网络操作")
        else:
            raise Unsupported("该表达式不在受限 AST 子集中")
        if type(value) is range:
            return value
        check_data(value)
        return value

    def assign(self, target, value, env):
        if not isinstance(target, ast.Name):
            raise Unsupported("仅支持局部名称赋值")
        env[target.id] = value
        check_data(env)

    def statements(self, body, env):
        for node in body:
            self.tick(node)
            if isinstance(node, ast.Assign):
                value = self.expression(node.value, env)
                for target in node.targets:
                    self.assign(target, value, env)
            elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
                if type(env.get(node.target.id)) not in (int, float):
                    raise Unsupported("复合赋值只支持数值，避免错误模拟容器别名")
                combined = ast.BinOp(left=ast.Name(id=node.target.id), op=node.op, right=node.value)
                ast.copy_location(combined, node)
                self.assign(node.target, self.expression(combined, env), env)
            elif isinstance(node, ast.Expr):
                self.expression(node.value, env)
            elif isinstance(node, ast.If):
                self.statements(node.body if self.expression(node.test, env) else node.orelse, env)
            elif isinstance(node, ast.For):
                values = self.expression(node.iter, env)
                if type(values) not in (list, range):
                    raise Unsupported("仅支持有界列表或range迭代")
                index = 0
                # Keep the same list object: copying it would model mutation during
                # iteration incorrectly and repeat the original reporting error.
                while index < len(values):
                    self.tick(node)
                    self.assign(node.target, values[index], env)
                    self.record(node, "iteration", env)
                    self.statements(node.body, env)
                    index += 1
                self.statements(node.orelse, env)
            elif isinstance(node, ast.Return):
                value = self.expression(node.value, env) if node.value else None
                self.record(node, "return", env)
                raise Returned(value)
            elif not isinstance(node, ast.Pass):
                raise Unsupported("该语句不在受限 AST 子集中")


def simulate_function(function, arguments):
    machine = Machine()
    try:
        check_data(arguments)
        if type(arguments) is not list or len(arguments) > 8:
            raise Unsupported("参数必须为有界位置参数列表")
        if function.decorator_list or function.args.vararg or function.args.kwarg or function.args.kwonlyargs:
            raise Unsupported("不支持装饰器、可变参数或仅关键字参数")
        parameters = function.args.posonlyargs + function.args.args
        bound = {parameter.arg for parameter in parameters}
        bound.update(node.id for node in ast.walk(function)
                     if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)))
        if bound.intersection({"len", "sum", "abs", "range"}):
            raise Unsupported("存在内置名称局部绑定，无法确认内置调用语义")
        required = len(parameters) - len(function.args.defaults)
        if not required <= len(arguments) <= len(parameters):
            raise Unsupported("参数数量不匹配")
        env = {parameter.arg: deepcopy(value) for parameter, value in zip(parameters, arguments)}
        for parameter, default in zip(parameters[required:], function.args.defaults):
            if parameter.arg not in env:
                env[parameter.arg] = machine.expression(default, {})
        try:
            machine.statements(function.body, env)
            value = None
        except Returned as returned:
            value = returned.value
        check_data(value)
        if len(json.dumps(value, ensure_ascii=False)) > 4000:
            raise Unsupported("模拟输出体积超限")
        trace = machine.trace
        truncated = len(json.dumps(trace, ensure_ascii=False)) > 12000
        return {"status": "ok", "result": deepcopy(value), "trace": [] if truncated else trace,
                "trace_truncated": truncated or len(trace) >= 16}
    except Unsupported as error:
        return {"status": "unsupported", "detail": str(error)}
    except (ArithmeticError, TypeError, ValueError, IndexError, KeyError) as error:
        return {"status": "error", "error_type": type(error).__name__, "line": machine.line,
                "trace": machine.trace}


def closure_fact(function):
    """Recognize only the exact list-building late-bound lambda factory shape."""
    parameters = function.args.posonlyargs + function.args.args
    if (len(parameters) != 1 or function.decorator_list or function.args.vararg
            or function.args.kwarg or function.args.kwonlyargs):
        return None
    body = list(function.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and type(body[0].value.value) is str:
        body = body[1:]
    if len(body) != 3:
        return None
    initial, loop, returned = body
    if not (isinstance(initial, ast.Assign) and len(initial.targets) == 1
            and isinstance(initial.targets[0], ast.Name) and isinstance(initial.value, ast.List)
            and not initial.value.elts and isinstance(loop, ast.For) and not loop.orelse
            and isinstance(loop.target, ast.Name) and isinstance(loop.iter, ast.Call)
            and isinstance(loop.iter.func, ast.Name) and loop.iter.func.id == "range"
            and not loop.iter.keywords and len(loop.iter.args) == 1
            and isinstance(loop.iter.args[0], ast.Name) and loop.iter.args[0].id == parameters[0].arg
            and len(loop.body) == 1 and isinstance(loop.body[0], ast.Expr)
            and isinstance(returned, ast.Return) and isinstance(returned.value, ast.Name)):
        return None
    container = initial.targets[0].id
    if returned.value.id != container or len({container, loop.target.id, parameters[0].arg}) != 3:
        return None
    call = loop.body[0].value
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name) and call.func.value.id == container
            and call.func.attr == "append" and not call.keywords and len(call.args) == 1
            and isinstance(call.args[0], ast.Lambda)):
        return None
    callback = call.args[0]
    if (callback.args.args or callback.args.posonlyargs or callback.args.kwonlyargs
            or callback.args.vararg or callback.args.kwarg or callback.args.defaults
            or not isinstance(callback.body, ast.Name) or callback.body.id != loop.target.id):
        return None
    return {"rule": "late_bound_closure", "function": function.name,
            "line_start": loop.lineno, "line_end": callback.end_lineno,
            "scope": "标准内置range未被改写，参数为非负整数；在工厂函数返回后调用这些无参回调。",
            "examples": [{"arguments": [count], "callback_values_after_return": [count - 1] * count,
                          "positions_whose_value_equals_index": [count - 1] if count else []}
                         for count in (0, 1, 3)]}


def accumulator_fact(function):
    """Exact zero-initialized one-loop forms, with integer-list conditions only."""
    parameters = function.args.posonlyargs + function.args.args
    if (len(parameters) != 1 or function.decorator_list or function.args.vararg
            or function.args.kwarg or function.args.kwonlyargs):
        return None
    body = list(function.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and type(body[0].value.value) is str:
        body = body[1:]
    if len(body) != 3:
        return None
    initial, loop, returned = body
    if not (isinstance(initial, ast.Assign) and len(initial.targets) == 1
            and isinstance(initial.targets[0], ast.Name) and isinstance(initial.value, ast.Constant)
            and type(initial.value.value) is int and initial.value.value == 0
            and isinstance(loop, ast.For) and not loop.orelse and isinstance(loop.target, ast.Name)
            and isinstance(loop.iter, ast.Name) and loop.iter.id == parameters[0].arg
            and isinstance(returned, ast.Return) and isinstance(returned.value, ast.Name)):
        return None
    total, item = initial.targets[0].id, loop.target.id
    if returned.value.id != total or len({total, item, parameters[0].arg}) != 3:
        return None
    first = loop.body[0] if loop.body else None
    if (len(loop.body) == 1 and isinstance(first, ast.Assign) and len(first.targets) == 1
            and isinstance(first.targets[0], ast.Name) and first.targets[0].id == total
            and isinstance(first.value, ast.Name) and first.value.id == item):
        return {"rule": "overwrite_accumulator", "function": function.name,
                "line_start": first.lineno, "line_end": first.end_lineno,
                "scope": "整数列表；契约要求全部元素之和。",
                "condition": "总和与返回值之差为末元素之前的前缀和，而非前缀中是否存在非零元素。"}
    if (len(loop.body) == 2 and isinstance(first, ast.AugAssign) and isinstance(first.op, ast.Add)
            and isinstance(first.target, ast.Name) and first.target.id == total
            and isinstance(first.value, ast.Name) and first.value.id == item
            and isinstance(loop.body[1], ast.Return) and isinstance(loop.body[1].value, ast.Name)
            and loop.body[1].value.id == total):
        return {"rule": "early_sum_return", "function": function.name,
                "line_start": loop.lineno, "line_end": loop.body[1].end_lineno,
                "scope": "整数列表；契约要求全部元素之和。",
                "condition": "总和与返回值之差为首元素之后的尾部和，而非尾部中是否存在非零元素。"}
    return None


def ground_conditions(parsed, simulation):
    """Replace only a recognized closure finding's condition with a proven template."""
    changes = []
    for fact in simulation.get("static_facts", []):
        for index, finding in enumerate(parsed["findings"], 1):
            text = finding["title"] + finding["explanation"]
            if finding["line_start"] > fact["line_end"] or finding["line_end"] < fact["line_start"]:
                continue
            if fact.get("evidence_anchor"):
                anchor = re.sub(r"\s+", "", fact["evidence_anchor"])
                quoted = re.sub(r"\s+", "", finding.get("evidence", ""))
                if anchor not in quoted:
                    continue
            if fact["rule"] == "late_bound_closure" and any(term in text for term in ("lambda", "闭包", "绑定", "回调")):
                finding["explanation"] = (
                "该函数返回后，各个无参回调读取同一个循环变量的最终值。设参数为非负整数 n："
                "n=0 时没有回调；n=1 时唯一回调返回0。n>=2 时所有回调都返回 n-1，"
                "只有最后一个回调的返回值等于自身下标，前 n-1 个回调不等于各自下标。"
                "因此，如果契约要求第 i 个回调返回 i，错误影响出现在 n>=2 时的前 n-1 个回调，"
                "不能说第一个正确或最后一个也必然错误。该结论来自受支持的精确 AST 模式推导，"
                "不是实际执行 Python 文件或对其他闭包写法的普遍证明。")
            elif fact["rule"] == "overwrite_accumulator":
                finding["explanation"] = (
                    "此函数从0初始化结果，但循环中将其直接设为当前元素，未进行累加；"
                    "所以空列表返回0，非空列表返回最后一个元素。如果契约要求所有元素之和，"
                    "这种实现不满足一般求和需求。对于整数列表，真实总和与返回值之差恰为"
                    "除末元素以外其余元素之和：该和非零时结果错误，该和为零时结果碰巧正确。"
                    "前缀中存在非零元素并不足以断定错误，因为正负项可以相消；"
                    "空列表和单元素列表也符合求和结果。该条件由精确 AST 结构推导，"
                    "不把非整数、自定义数值类型或浮点舍入细节纳入这一整数条件的证明范围。")
            elif fact["rule"] == "early_sum_return":
                finding["explanation"] = (
                    "return 位于累加循环内，非空列表在处理首个元素后就返回，因此返回值等于首元素；"
                    "空列表不进入循环，返回初始值0。如果契约要求所有元素之和，这会遗漏后续元素。"
                    "对于整数列表，真实总和与返回值之差恰为首项之后的尾部元素之和："
                    "尾部和非零时结果错误，尾部和为零时结果碰巧正确。尾部全部为0只是正确情形之一，"
                    "尾部存在非零但正负相消时也正确，不能把存在非零尾项等同于尾部和非零。"
                    "空列表与单元素列表的求和结果正确。该条件由精确 AST 结构推导，"
                    "不对其他返回结构或非整数类型作相同保证。")
            else:
                continue
            changes.append({"finding": index, "rule": fact["rule"], "function": fact["function"]})
    return changes


def probe_report(code, findings):
    """Probe relevant one-list-argument functions, without an expected-output oracle."""
    result = {"method": "bounded_ast_interpretation", "python_executed": False, "cases": [], "static_facts": [],
              "limitations": ["仅模拟受支持的函数体和给定输入；不执行模块、导入、装饰器或系统操作。",
                              "不完整实现 Python；有限输入结果不构成全输入正确性证明。"]}
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        result["limitations"].append("语法无效或无法解析，未进行模拟。")
        return result
    builtin_names = {"len", "sum", "abs", "range"}
    ambiguous = any(isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in builtin_names
                    or isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) and node.id in builtin_names
                    or isinstance(node, ast.arg) and node.arg in builtin_names
                    or isinstance(node, ast.alias) and (node.asname or node.name.split(".")[0]) in builtin_names
                    for node in ast.walk(tree))
    if ambiguous:
        result["limitations"].append("源码存在内置名称遮蔽，未模拟可能受影响的函数。")
        return result
    examples = [[], [0], [1], [0, 5], [2, 0], [1, -1, 5], [-1, -2, -3]]
    for function in (node for node in tree.body if isinstance(node, ast.FunctionDef)):
        if not any(item["line_start"] <= function.end_lineno and item["line_end"] >= function.lineno
                   for item in findings):
            continue
        fact = closure_fact(function)
        if fact:
            callback = next(node for node in ast.walk(function) if isinstance(node, ast.Lambda))
            fact["evidence_anchor"] = ast.get_source_segment(code, callback)
            result["static_facts"].append(fact)
        fact = accumulator_fact(function)
        if fact:
            kind = ast.Assign if fact["rule"] == "overwrite_accumulator" else ast.Return
            line = fact["line_start"] if kind is ast.Assign else fact["line_end"]
            anchor = next(node for node in ast.walk(function) if isinstance(node, kind) and node.lineno == line)
            fact["evidence_anchor"] = ast.get_source_segment(code, anchor)
            result["static_facts"].append(fact)
        parameters = function.args.posonlyargs + function.args.args
        if len(parameters) != 1:
            continue
        parameter = parameters[0].arg
        list_use = any(
            isinstance(node, ast.For) and isinstance(node.iter, ast.Name) and node.iter.id == parameter
            or isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"sum", "len"}
            and any(isinstance(arg, ast.Name) and arg.id == parameter for arg in node.args)
            for node in ast.walk(function))
        if not list_use:
            continue
        for example in examples:
            if len(result["cases"]) >= 21:
                result["limitations"].append("模拟输入总量上限为21组，其他函数未覆盖。")
                return result
            outcome = simulate_function(function, [example])
            if len(json.dumps(result, ensure_ascii=False)) + len(json.dumps(outcome, ensure_ascii=False)) > 24000:
                # Preserve results over detailed traces, with an explicit boundary.
                for case in result["cases"]:
                    case["trace"] = []
                    case["trace_truncated"] = True
                outcome["trace"] = []
                outcome["trace_truncated"] = True
                if len(json.dumps(result, ensure_ascii=False)) + len(json.dumps(outcome, ensure_ascii=False)) > 24000:
                    result["limitations"].append("模拟证据达到24,000字符上限，剩余输入未覆盖。")
                    return result
            result["cases"].append({"function": function.name, "arguments": [example], **outcome})
    return result
