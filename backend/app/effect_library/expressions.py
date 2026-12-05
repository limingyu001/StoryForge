from __future__ import annotations

import ast
import math
from dataclasses import dataclass
from typing import Mapping

MAX_EXPRESSION_LENGTH = 512
MAX_AST_NODES = 128
MAX_CALL_ARGS = 4

_CONSTANTS = {"PI": math.pi, "E": math.e}


class ExpressionError(ValueError):
    pass


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _smoothstep(edge0: float, edge1: float, value: float) -> float:
    if abs(edge1 - edge0) < 1e-9:
        return 0.0 if value < edge0 else 1.0
    t = _clamp((value - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _safe_sqrt(value: float) -> float:
    return math.sqrt(value) if value > 0 else 0.0


def _safe_log(value: float) -> float:
    return math.log(value) if value > 0 else 0.0


def _safe_pow(base: float, exponent: float) -> float:
    if abs(exponent) > 16 or abs(base) > 1e6:
        return 0.0
    try:
        return math.pow(base, exponent)
    except (OverflowError, ValueError):
        return 0.0


_FUNCTIONS = {
    "clamp": lambda value, low, high: _clamp(value, low, high),
    "min": lambda *args: min(args),
    "max": lambda *args: max(args),
    "abs": abs,
    "floor": math.floor,
    "ceil": math.ceil,
    "round": lambda value: float(round(value)),
    "sqrt": _safe_sqrt,
    "pow": _safe_pow,
    "exp": lambda value: math.exp(value) if value < 20 else math.exp(20),
    "log": _safe_log,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "mix": lambda a, b, t: a + (b - a) * t,
    "step": lambda edge, value: 1.0 if value >= edge else 0.0,
    "smoothstep": _smoothstep,
}


@dataclass(frozen=True)
class CompiledExpression:
    source: str
    tree: ast.Expression
    variables: frozenset[str]


def _check_node(node: ast.AST, allowed_vars: set[str]) -> None:
    if isinstance(node, ast.Expression):
        for child in ast.iter_child_nodes(node):
            _check_node(child, allowed_vars)
        return
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, (int, float)) or isinstance(node.value, bool):
            raise ExpressionError("表达式只支持数字常量")
        return
    if isinstance(node, ast.Name):
        if node.id not in allowed_vars and node.id not in _CONSTANTS:
            raise ExpressionError(f"不支持的变量：{node.id}")
        return
    if isinstance(node, ast.BinOp):
        if not isinstance(
            node.op,
            (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow),
        ):
            raise ExpressionError("不支持的运算符")
        _check_node(node.left, allowed_vars)
        _check_node(node.right, allowed_vars)
        return
    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)):
            raise ExpressionError("不支持的一元运算符")
        _check_node(node.operand, allowed_vars)
        return
    if isinstance(node, ast.BoolOp):
        if not isinstance(node.op, (ast.And, ast.Or)):
            raise ExpressionError("不支持的布尔运算符")
        for value in node.values:
            _check_node(value, allowed_vars)
        return
    if isinstance(node, ast.Compare):
        for operator in node.ops:
            if not isinstance(
                operator,
                (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq),
            ):
                raise ExpressionError("不支持的比较运算符")
        _check_node(node.left, allowed_vars)
        for comparator in node.comparators:
            _check_node(comparator, allowed_vars)
        return
    if isinstance(node, ast.IfExp):
        _check_node(node.test, allowed_vars)
        _check_node(node.body, allowed_vars)
        _check_node(node.orelse, allowed_vars)
        return
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            raise ExpressionError("不支持的函数")
        if node.keywords:
            raise ExpressionError("函数不支持关键字参数")
        if len(node.args) > MAX_CALL_ARGS:
            raise ExpressionError("函数参数过多")
        for argument in node.args:
            _check_node(argument, allowed_vars)
        return
    raise ExpressionError(f"不支持的语法：{type(node).__name__}")


def compile_expression(
    source: str, allowed_variables: set[str]
) -> CompiledExpression:
    if not isinstance(source, str) or not source.strip():
        raise ExpressionError("表达式不能为空")
    if len(source) > MAX_EXPRESSION_LENGTH:
        raise ExpressionError("表达式过长")
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"表达式语法错误：{exc.msg}") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
        raise ExpressionError("表达式过于复杂")
    _check_node(tree, allowed_variables)
    return CompiledExpression(
        source=source,
        tree=tree,
        variables=frozenset(allowed_variables),
    )


def _number(value: object) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        number = float(value)
        if math.isfinite(number):
            return number
    return 0.0


def evaluate_expression(
    expression: CompiledExpression, variables: Mapping[str, float]
) -> float:
    def walk(node: ast.AST) -> float | bool:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant):
            return _number(node.value)
        if isinstance(node, ast.Name):
            if node.id in _CONSTANTS:
                return _CONSTANTS[node.id]
            return _number(variables.get(node.id, 0.0))
        if isinstance(node, ast.BinOp):
            left = _number(walk(node.left))
            right = _number(walk(node.right))
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right if abs(right) > 1e-9 else 0.0
            if isinstance(node.op, ast.Mod):
                return left % right if abs(right) > 1e-9 else 0.0
            if isinstance(node.op, ast.Pow):
                return _safe_pow(left, right)
            return 0.0
        if isinstance(node, ast.UnaryOp):
            value = _number(walk(node.operand))
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.Not):
                return not bool(value)
            return value
        if isinstance(node, ast.BoolOp):
            values = [bool(walk(value)) for value in node.values]
            return all(values) if isinstance(node.op, ast.And) else any(values)
        if isinstance(node, ast.Compare):
            left = walk(node.left)
            for operator, comparator in zip(node.ops, node.comparators):
                right = walk(comparator)
                if isinstance(operator, ast.Lt):
                    passed = left < right
                elif isinstance(operator, ast.LtE):
                    passed = left <= right
                elif isinstance(operator, ast.Gt):
                    passed = left > right
                elif isinstance(operator, ast.GtE):
                    passed = left >= right
                elif isinstance(operator, ast.Eq):
                    passed = left == right
                else:
                    passed = left != right
                if not passed:
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return walk(node.body) if bool(walk(node.test)) else walk(node.orelse)
        if isinstance(node, ast.Call):
            assert isinstance(node.func, ast.Name)
            function = _FUNCTIONS[node.func.id]
            arguments = [_number(walk(argument)) for argument in node.args]
            try:
                return function(*arguments)
            except (TypeError, ValueError, ZeroDivisionError, OverflowError):
                return 0.0
        return 0.0

    result = _number(walk(expression.tree))
    return _clamp(result, -1e6, 1e6)


def validate_expression(
    source: str, allowed_variables: set[str], variables: Mapping[str, float]
) -> float:
    compiled = compile_expression(source, allowed_variables)
    return evaluate_expression(compiled, variables)