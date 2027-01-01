"""Execute a validated pure-data Python subset in a bounded worker process.

This is a small acceptance runner, not a sandbox for arbitrary Python programs.
Unsupported syntax never reaches exec. The worker receives no API credentials.
"""
import ast
import builtins
from copy import deepcopy
import json
import math
import operator
import os
from pathlib import Path
import subprocess
import sys
import typing
from types import MappingProxyType
from tempfile import TemporaryDirectory


class Unsupported(ValueError):
    pass


SUITES = {
    'append': ('add_item', [([1], [1]), ([2], [2]), ([4, [3]], [3, 4])]),
    'average': ('average', [([[]], None), ([[4]], 4), ([[1, 2, 3]], 2), ([[-3, 0, 3]], 0), ([[0, 1]], 0.5), ([[-4, -2]], -3)]),
    'deduplicate': ('unique', [([[]], []), ([[3, 1, 3, 2, 1]], [3, 1, 2]), ([[0, 0, -1]], [0, -1])]),
    'clamp': ('clamp', [([5, 0, 10], 5), ([-2, 0, 10], 0), ([12, 0, 10], 10), ([3, 3, 3], 3)]),
    'word_count': ('word_count', [([''], {}), (['a b a'], {'a': 2, 'b': 1}), (['猫  狗\n猫'], {'猫': 2, '狗': 1})]),
    'flatten': ('flatten', [([[]], []), ([[[], [1, 2], [], [3]]], [1, 2, 3]), ([[[0], [-1]]], [0, -1])]),
    'transpose': ('transpose', [([[]], []), ([[[1, 2], [3, 4]]], [[1, 3], [2, 4]]), ([[[]]], [])]),
    'binary_search': ('binary_search', [([[], 1], -1), ([[1, 3, 5], 3], 1), ([[1, 3, 5], 4], -1), ([[1], 1], 0)]),
}
# Each test is (positional argument list, expected result). Keep calls in one
# namespace so mutable defaults and unintended cross-call state are observable.


def _data(value, depth=0):
    if depth > 8:
        raise Unsupported('数据嵌套超限')
    kind = type(value)
    if value is None or kind is bool:
        return
    if kind is int and abs(value) <= 10**12:
        return
    if kind is float and math.isfinite(value) and abs(value) <= 10**12:
        return
    if kind is str and len(value) <= 256:
        return
    if kind in (list, tuple, set, dict) and len(value) <= 128:
        for item in value:
            _data(item, depth + 1)
            if kind is dict:
                _data(value[item], depth + 1)
        return
    raise Unsupported('仅允许有界纯数据')


SAFE_CALLS = {'len', 'sum', 'abs', 'range', 'min', 'max', 'list', 'tuple', 'set',
              'dict', 'sorted', 'reversed', 'enumerate', 'zip', 'int', 'float', 'bool'}
_BUILTIN_DISPATCH = MappingProxyType({name: getattr(builtins, name) for name in SAFE_CALLS})
ERRORS = {'ValueError', 'TypeError', 'ZeroDivisionError', 'ArithmeticError', 'Exception'}
METHODS = {'append', 'extend', 'add', 'remove', 'clear', 'copy', 'get', 'items', 'keys',
           'values', 'fromkeys', 'split', 'lower', 'casefold', 'strip'}
ALLOWED = {ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Assign,
           ast.Expr, ast.If, ast.For, ast.While, ast.Break, ast.Continue, ast.Pass,
           ast.Try, ast.ExceptHandler, ast.Raise, ast.Name, ast.Load, ast.Store,
           ast.Constant, ast.List, ast.Tuple, ast.Set, ast.Dict, ast.Subscript,
           ast.Slice, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp,
           ast.Call, ast.keyword, ast.Attribute, ast.Starred, ast.ListComp,
           ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension,
           ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod,
           ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or, ast.Eq, ast.NotEq,
           ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot}


class Prepare(ast.NodeTransformer):
    def visit_FunctionDef(self, node):
        if node.decorator_list or node.args.vararg or node.args.kwarg:
            raise Unsupported('不支持装饰器或可变参数定义')
        node.returns = None
        if (node.body and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)):
            node.body.pop(0)
            if not node.body:
                node.body.append(ast.Pass())
        for argument in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
            argument.annotation = None
        for default in node.args.defaults + [v for v in node.args.kw_defaults if v is not None]:
            try:
                _data(ast.literal_eval(default))
            except (ValueError, TypeError):
                raise Unsupported('默认参数必须为有界字面量') from None
        return self.generic_visit(node)

    def visit_AnnAssign(self, node):
        return ast.copy_location(ast.Assign(targets=[node.target], value=node.value), node) if node.value else ast.copy_location(ast.Pass(), node)

    def visit_AugAssign(self, node):
        if not isinstance(node.target, ast.Name):
            raise Unsupported('复合赋值仅支持局部名称')
        return ast.copy_location(ast.Assign(targets=[node.target], value=ast.BinOp(
            left=ast.Name(id=node.target.id, ctx=ast.Load()), op=node.op, right=node.value)), node)


def _validated_tree(source):
    if not isinstance(source, str) or len(source.encode('utf-8')) > 24000:
        raise Unsupported('源码大小超限')
    tree = ast.parse(source)
    functions, constants = [], []
    type_names = {'int', 'float', 'str', 'bool', 'list', 'tuple', 'dict', 'set', 'None'}
    typing_modules = set()

    def annotation_alias(node):
        if isinstance(node, ast.Name):
            return node.id in type_names
        if isinstance(node, ast.Attribute):
            return isinstance(node.value, ast.Name) and node.value.id in typing_modules and hasattr(typing, node.attr)
        if isinstance(node, ast.Subscript):
            return annotation_alias(node.value) and annotation_alias(node.slice)
        if isinstance(node, ast.Tuple):
            return all(annotation_alias(item) for item in node.elts)
        if isinstance(node, ast.Constant):
            return node.value is None or node.value is Ellipsis or isinstance(node.value, str)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return annotation_alias(node.left) and annotation_alias(node.right)
        return False
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            functions.append(node)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            module = node.module if isinstance(node, ast.ImportFrom) else None
            if module != 'typing' and not (isinstance(node, ast.Import) and all(a.name == 'typing' for a in node.names)):
                raise Unsupported('功能验收不允许导入typing以外模块')
            for alias in node.names:
                bound = alias.asname or alias.name
                if '__' in bound or bound in SAFE_CALLS | ERRORS:
                    raise Unsupported('typing导入不能遮蔽受限名称')
                if isinstance(node, ast.ImportFrom):
                    if not hasattr(typing, alias.name):
                        raise Unsupported('typing导入名称不存在')
                    type_names.add(bound)
                else:
                    typing_modules.add(bound)
        elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
            try:
                _data(ast.literal_eval(node.value))
                constants.append(node)
            except (ValueError, TypeError):
                # Common typing aliases are unused after annotations are removed.
                if not annotation_alias(node.value):
                    raise Unsupported('模块级赋值必须为有界字面量') from None
                type_names.update(target.id for target in node.targets)
        else:
            raise Unsupported('模块级仅支持函数、字面量常量和typing导入')
    tree.body = constants + functions
    tree = Prepare().visit(tree)
    names = [node.name for node in functions]
    if len(names) != len(set(names)) or set(names).intersection(SAFE_CALLS | ERRORS):
        raise Unsupported('函数名称重复或遮蔽内置名称')
    nodes = list(ast.walk(tree))
    if len(nodes) > 5000:
        raise Unsupported('AST节点超限')
    for node in nodes:
        if type(node) not in ALLOWED:
            raise Unsupported('不支持的语法：' + type(node).__name__)
        if isinstance(node, ast.Name) and '__' in node.id:
            raise Unsupported('禁止双下划线名称')
        if isinstance(node, ast.arg) and '__' in node.arg:
            raise Unsupported('禁止双下划线参数')
        if ((isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id in SAFE_CALLS | ERRORS)
                or (isinstance(node, ast.arg) and node.arg in SAFE_CALLS | ERRORS)):
            raise Unsupported('不支持遮蔽受限内置名称')
        if isinstance(node, ast.FunctionDef) and ('__' in node.name or node not in tree.body):
            raise Unsupported('不支持双下划线名称或嵌套函数')
        if isinstance(node, ast.Constant):
            _data(node.value)
        if isinstance(node, ast.Attribute) and (node.attr not in METHODS or not isinstance(node.ctx, ast.Load)):
            raise Unsupported('不支持的属性访问')
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id not in set(names) | SAFE_CALLS | ERRORS:
                raise Unsupported('禁止外部或动态函数调用')
            if not isinstance(node.func, (ast.Name, ast.Attribute)) or any(k.arg is None for k in node.keywords):
                raise Unsupported('不支持动态调用或关键字展开')
    return tree


class Instrument(ast.NodeTransformer):
    def visit_FunctionDef(self, node):
        self.generic_visit(node)
        node.body.insert(0, ast.Expr(ast.Call(ast.Name('__tick', ast.Load()), [], [])))
        return node

    def visit_While(self, node):
        self.generic_visit(node)
        node.body.insert(0, ast.Expr(ast.Call(ast.Name('__tick', ast.Load()), [], [])))
        return node

    def visit_For(self, node):
        self.generic_visit(node)
        node.iter = ast.Call(ast.Name('__iterate', ast.Load()), [node.iter], [])
        return node

    def visit_comprehension(self, node):
        self.generic_visit(node)
        node.iter = ast.Call(ast.Name('__iterate', ast.Load()), [node.iter], [])
        return node

    def visit_BinOp(self, node):
        self.generic_visit(node)
        return ast.copy_location(ast.Call(ast.Name('__binary', ast.Load()),
                                          [ast.Constant(type(node.op).__name__), node.left, node.right], []), node)

    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Attribute):
            receiver = node.func.value
            if isinstance(receiver, ast.Name) and receiver.id == 'dict' and node.func.attr == 'fromkeys':
                receiver = ast.Name('__safe_dict', ast.Load())
            return ast.copy_location(ast.Call(ast.Name('__method', ast.Load()),
                                              [receiver, ast.Constant(node.func.attr)] + node.args, node.keywords), node)
        return node


class Runtime:
    def __init__(self):
        self.steps = 0

    def tick(self):
        self.steps += 1
        if self.steps > 4000:
            raise Unsupported('功能验收步骤超限')

    def iterate(self, values):
        for index, value in enumerate(values):
            self.tick()
            if index >= 128:
                raise Unsupported('迭代长度超限')
            _data(value)
            yield value

    def binary(self, operation, left, right):
        _data(left)
        _data(right)
        if operation == 'Mult' and type(left) in (str, list, tuple):
            if type(right) is not int or len(left) * max(right, 0) > 128:
                raise Unsupported('序列重复超限')
        if operation == 'Mult' and type(right) in (str, list, tuple):
            if type(left) is not int or len(right) * max(left, 0) > 128:
                raise Unsupported('序列重复超限')
        if operation == 'Add' and type(left) in (str, list, tuple) and type(left) is type(right) and len(left) + len(right) > 128:
            raise Unsupported('序列拼接超限')
        if operation == 'Mod' and type(left) is str:
            raise Unsupported('不支持字符串格式化')
        functions = {'Add': operator.add, 'Sub': operator.sub, 'Mult': operator.mul,
                     'Div': operator.truediv, 'FloorDiv': operator.floordiv, 'Mod': operator.mod}
        result = functions[operation](left, right)
        _data(result)
        return result

    def call(self, name, /, *args, **kwargs):
        if not isinstance(name, str) or name not in _BUILTIN_DISPATCH:
            raise Unsupported('不允许调用该内置函数')
        self.tick()
        if name in {'sum', 'list', 'tuple', 'set', 'sorted', 'reversed', 'enumerate'} and args:
            args = (list(self.iterate(args[0])),) + args[1:]
        if name == 'zip':
            args = tuple(list(self.iterate(arg)) for arg in args)
        if name == 'range':
            result = range(*args)
            if len(result) > 128:
                raise Unsupported('range长度超限')
            return list(result)
        result = _BUILTIN_DISPATCH[name](*args, **kwargs)
        if name in {'zip', 'reversed', 'enumerate'}:
            result = list(self.iterate(result))
        _data(result)
        return result

    def method(self, value, name, *args, **kwargs):
        self.tick()
        if value is dict and name == 'fromkeys':
            result = dict.fromkeys(*args, **kwargs)
        else:
            allowed = {list: {'append', 'extend', 'remove', 'clear', 'copy'},
                       set: {'add', 'remove', 'clear', 'copy'},
                       dict: {'get', 'items', 'keys', 'values', 'copy', 'clear'},
                       str: {'split', 'lower', 'casefold', 'strip'}}
            if name not in allowed.get(type(value), set()):
                raise Unsupported('方法接收者必须为明确的纯数据类型')
            _data(value)
            if name in {'append', 'add'} and len(value) >= 128:
                raise Unsupported('容器长度超限')
            if name == 'extend':
                if len(args) != 1 or kwargs:
                    raise Unsupported('extend需要一个位置参数')
                added = list(self.iterate(args[0]))
                if len(value) + len(added) > 128:
                    raise Unsupported('容器扩展超限')
                args = (added,)
            result = getattr(value, name)(*args, **kwargs)
            if name in {'items', 'keys', 'values'}:
                result = list(result)
            _data(value)
        _data(result)
        return result


def _equivalent(actual, expected):
    if type(actual) in (int, float) and type(expected) in (int, float):
        return math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-9)
    if type(actual) is not type(expected):
        return False
    if type(actual) is list:
        return len(actual) == len(expected) and all(_equivalent(a, b) for a, b in zip(actual, expected))
    if type(actual) is dict:
        return actual.keys() == expected.keys() and all(_equivalent(actual[k], expected[k]) for k in actual)
    return actual == expected


def _bind_builtin(runtime, name):
    """Capture dispatch in a closure with no user-overridable selector argument."""
    if name not in _BUILTIN_DISPATCH:
        raise Unsupported('不允许绑定该内置函数')

    def invoke(*args, **kwargs):
        return runtime.call(name, *args, **kwargs)

    return invoke


def _execute(source, suite):
    runtime = Runtime()
    namespace = {'__builtins__': {name: _bind_builtin(runtime, name)
                                  for name in SAFE_CALLS}, '__tick': runtime.tick,
                 '__iterate': runtime.iterate, '__binary': runtime.binary, '__method': runtime.method,
                 '__safe_dict': dict}
    namespace['__builtins__'].update({name: getattr(builtins, name) for name in ERRORS})
    tree = ast.fix_missing_locations(Instrument().visit(_validated_tree(source)))
    exec(compile(tree, '<acceptance>', 'exec'), namespace)
    function, cases = SUITES[suite]
    if function not in namespace:
        return {'status': 'failed', 'cases': [], 'error': '缺少约定函数' + function}
    results = []
    for number, (arguments, expected) in enumerate(cases, 1):
        runtime.steps = 0
        args = deepcopy(arguments)
        try:
            actual = namespace[function](*args)
            _data(actual)
            ok = _equivalent(actual, expected)
            actual_type = type(actual).__name__
            # Preserve the result at call completion before subsequent mutation.
            actual = json.loads(json.dumps(actual, allow_nan=False))
            result = {'case': number, 'arguments': arguments, 'expected': expected,
                      'actual': actual, 'actual_type': actual_type, 'ok': ok}
        except Unsupported:
            raise
        except Exception as error:
            result = {'case': number, 'arguments': arguments, 'expected': expected,
                      'ok': False, 'error': type(error).__name__ + ': ' + str(error)[:200]}
        results.append(result)
    return {'status': 'passed' if all(item['ok'] for item in results) else 'failed', 'cases': results, 'error': ''}


def run_acceptance(source, suite, timeout=5):
    if suite not in SUITES:
        raise ValueError('未知功能验收套件')
    if not 0 < timeout <= 15:
        raise ValueError('功能验收超时必须在0到15秒之间')
    try:
        _validated_tree(source)
    except (Unsupported, SyntaxError, ValueError, RecursionError) as error:
        return {'suite': suite, 'status': 'unsupported', 'executed': False, 'cases': [], 'error': str(error)[:200]}
    try:
        with TemporaryDirectory(prefix='workflow-acceptance-') as temporary:
            env = {key: os.environ[key] for key in ('SystemRoot', 'SYSTEMROOT') if key in os.environ}
            result = subprocess.run([sys.executable, '-I', '-S', str(Path(__file__).resolve()), '--worker'],
                                    input=json.dumps({'source': source, 'suite': suite}), text=True,
                                    encoding='utf-8', capture_output=True, timeout=timeout,
                                    cwd=temporary, env=env,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode != 0 or len(result.stdout) > 200000:
            raise ValueError('功能验收子进程异常')
        report = json.loads(result.stdout)
        return {'suite': suite, **report}
    except subprocess.TimeoutExpired:
        return {'suite': suite, 'status': 'timeout', 'executed': True, 'cases': [], 'error': '功能验收超时'}
    except (OSError, ValueError):
        return {'suite': suite, 'status': 'error', 'executed': False, 'cases': [], 'error': '功能验收进程失败'}


def functional_findings(source, report):
    if report['status'] != 'failed':
        return []
    function = SUITES[report['suite']][0]
    tree = ast.parse(source)
    node = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == function), None)
    line = node.lineno if node else next((number for number, text in enumerate(source.split('\n'), 1)
                                         if text.strip()), 1)
    failures = [item for item in report['cases'] if not item['ok']]
    evidence = source.split('\n')[line - 1].strip()
    return [{'severity': 'high', 'line_start': line, 'line_end': line,
             'origin': 'functional_acceptance',
             'title': '功能验收失败：' + function, 'evidence': evidence,
             'explanation': json.dumps(failures, ensure_ascii=False)[:3000] or report['error'],
             'suggestion': '按原需求修复约定函数，并使上述输入、输出断言通过。'}]


if __name__ == '__main__' and sys.argv[1:] == ['--worker']:
    executed = False
    try:
        payload = json.load(sys.stdin)
        _validated_tree(payload['source'])
        executed = True
        report = _execute(payload['source'], payload['suite'])
        report['executed'] = True
    except (Unsupported, SyntaxError, ValueError, RecursionError) as error:
        report = {'status': 'unsupported', 'executed': executed, 'cases': [], 'error': str(error)[:200]}
    except Exception as error:
        report = {'status': 'failed', 'executed': True, 'cases': [], 'error': type(error).__name__ + ': ' + str(error)[:200]}
    print(json.dumps(report, ensure_ascii=True, allow_nan=False))
