"""Source-local exception aliases and bounded direct-call analysis, without exec."""
import ast
import builtins
from collections import defaultdict

UNKNOWN = object()


class Context:
    def __init__(self, tree):
        self.tree = tree
        self.parents = {child: parent for parent in ast.walk(tree)
                        for child in ast.iter_child_nodes(parent)}
        self.bindings = defaultdict(lambda: defaultdict(list))
        self.limitations = []
        self.dynamic = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {
                    'exec', 'eval', 'globals', 'locals', 'vars', 'setattr', 'delattr', '__import__'}:
                self.dynamic = True
                self.limitations.append({'line': node.lineno, 'reason': '动态名称访问或修改，保持保守判断'})
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
                targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
                for target in targets:
                    if any(isinstance(n, (ast.Attribute, ast.Subscript)) for n in ast.walk(target)):
                        # Mutating a container is not necessarily namespace mutation.
                        if any(isinstance(n, ast.Attribute) for n in ast.walk(target)):
                            self.dynamic = True
                            self.limitations.append({'line': node.lineno, 'reason': '属性写入可能改变异常名称，保持保守判断'})
            scope = self.scope(node)
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                self.bindings[scope][node.id].append(node)
            elif isinstance(node, ast.arg):
                self.bindings[scope][node.arg].append(node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.bindings[self.scope(node)][node.name].append(node)
            elif isinstance(node, ast.alias):
                self.bindings[scope][node.asname or node.name.split('.')[0]].append(node)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                self.bindings[scope][node.name].append(node)
            elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
                self.bindings[scope][node.name].append(node)
            elif isinstance(node, ast.MatchMapping) and node.rest:
                self.bindings[scope][node.rest].append(node)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                self.dynamic = True
                self.limitations.append({'line': node.lineno, 'reason': 'global/nonlocal名称关系未作运行时推断'})

    def scope(self, node):
        child = node
        while child in self.parents:
            child = self.parents[child]
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                return child
        return self.tree

    def binding(self, name, node):
        scope = self.scope(node)
        while True:
            entries = self.bindings[scope].get(name, [])
            if entries:
                return entries[0] if len(entries) == 1 else UNKNOWN
            if scope is self.tree:
                return None
            scope = self.scope(scope)

    def resolve(self, expression, seen=None):
        seen = set() if seen is None else seen
        if self.dynamic:
            return UNKNOWN
        if isinstance(expression, ast.Tuple):
            values = [self.resolve(item, set(seen)) for item in expression.elts]
            return UNKNOWN if any(v is UNKNOWN for v in values) else tuple(values)
        if isinstance(expression, ast.Attribute):
            base = self.resolve(expression.value, seen)
            return getattr(builtins, expression.attr, UNKNOWN) if base is builtins else UNKNOWN
        if not isinstance(expression, ast.Name):
            return UNKNOWN
        bound = self.binding(expression.id, expression)
        if bound is None:
            return getattr(builtins, expression.id, UNKNOWN)
        if bound is UNKNOWN or bound in seen:
            return UNKNOWN
        seen.add(bound)
        if isinstance(bound, ast.alias):
            owner = self.parents[bound]
            if isinstance(owner, ast.ImportFrom) and owner.module == 'builtins':
                return getattr(builtins, bound.name, UNKNOWN)
            if isinstance(owner, ast.Import) and bound.name == 'builtins':
                return builtins
        if isinstance(bound, ast.Name):
            assignment = self.parents.get(bound)
            if isinstance(assignment, (ast.Assign, ast.AnnAssign)) and assignment.value is not None:
                scope = self.scope(bound)
                # Only unconditional, preceding assignments are resolved.
                if self.parents.get(assignment) is scope and bound.lineno < expression.lineno:
                    return self.resolve(assignment.value, seen)
        return UNKNOWN

    def match(self, handler):
        if handler.type is None:
            return True
        value = self.resolve(handler.type)
        values = value if isinstance(value, tuple) else (value,)
        if any(not isinstance(v, type) or not issubclass(v, BaseException) for v in values):
            self.limitations.append({'line': handler.lineno, 'reason': '异常类型无法静态解析'})
            return None
        return any(issubclass(ZeroDivisionError, v) for v in values)

    def call_sites(self, function):
        if function.decorator_list or isinstance(function, ast.AsyncFunctionDef):
            return None
        if any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(function)):
            return None
        calls = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and self.binding(node.id, node) is function:
                parent = self.parents[node]
                if not isinstance(parent, ast.Call) or parent.func is not node:
                    self.limitations.append({'line': node.lineno, 'reason': '函数被作为值传递，未推断间接调用'})
                    return None
                calls.append(parent)
        return calls or None

    def handlers(self, operation, seen=None):
        seen = set() if seen is None else seen
        child = operation
        while child in self.parents:
            parent = self.parents[child]
            if isinstance(parent, ast.FunctionDef):
                if parent in seen or len(seen) >= 8:
                    return None
                calls = self.call_sites(parent)
                if calls is None:
                    return None
                results = [self.handlers(call, seen | {parent}) for call in calls]
                if any(result is None for result in results):
                    return None
                self.limitations.append({'line': parent.lineno, 'reason': '跨函数结论仅覆盖本源码中可见的直接调用'})
                return set().union(*results)
            if isinstance(parent, (ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef, ast.GeneratorExp)):
                return None
            if isinstance(parent, ast.Try) and child in parent.body:
                if _has_raise(parent.finalbody):
                    return None
                for handler in parent.handlers:
                    matches = self.match(handler)
                    if matches is None:
                        return None
                    if matches:
                        return None if _has_raise(handler.body) else {handler.lineno}
            child = parent
        return None


def _has_raise(statements):
    return any(isinstance(node, ast.Raise) for statement in statements for node in ast.walk(statement))


def analyze_exception_context(code):
    try:
        context = Context(ast.parse(code))
    except (SyntaxError, ValueError, RecursionError):
        return {'handled': {}, 'limitations': [{'line': 1, 'reason': '源码无法解析'}]}
    lines = defaultdict(list)
    for node in ast.walk(context.tree):
        if (isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod))
                and isinstance(node.right, ast.Constant) and type(node.right.value) in (int, float)
                and node.right.value == 0):
            lines[node.lineno].append(context.handlers(node))
    handled = {line: sorted(set().union(*groups)) for line, groups in lines.items()
               if all(group is not None for group in groups)}
    unique = {(item['line'], item['reason']): item for item in context.limitations}
    return {'handled': handled, 'limitations': list(unique.values())}


def handled_zero_divisions(code):
    return analyze_exception_context(code)['handled']
