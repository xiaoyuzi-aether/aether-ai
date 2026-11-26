"""受限 Python 表达式沙箱 — 子进程隔离 + AST 白名单。

设计原则：
1. 主进程先做 AST 白名单检查（快速失败，拒绝明显危险语法）；
2. 通过后在独立子进程（-I 隔离模式）中执行，超时强制 kill；
3. 子进程工作目录为临时目录，环境变量清空，输出长度截断。

注意：这不是真正的安全沙箱（无 seccomp/gVisor），
生产环境应进一步放入容器或 gVisor 中运行。
"""
from __future__ import annotations

import ast
import subprocess
import sys
import tempfile
import textwrap

_ALLOWED_NODES = {
    ast.Expression, ast.Constant,
    ast.List, ast.Dict, ast.Tuple, ast.Set,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow,
    ast.USub, ast.UAdd, ast.And, ast.Or, ast.Not,
    ast.Eq, ast.NotEq, ast.Lt, ast.Gt,
    ast.Call, ast.Name, ast.Load,
}
_ALLOWED_FUNCS = {"sum", "range", "min", "max", "len", "abs", "round", "sorted"}

_MAX_OUTPUT = 4096
_DEFAULT_TIMEOUT = 5


def _validate_ast(expression: str) -> str | None:
    """返回错误信息；None 表示通过。"""
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as e:
        return f"语法错误: {e}"
    for node in ast.walk(tree):
        if type(node) not in _ALLOWED_NODES:
            return f"不允许的语法节点 {type(node).__name__}"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id not in _ALLOWED_FUNCS:
                return f"不允许调用 {node.func.id}"
    return None


def run_expression(expression: str, timeout: int = _DEFAULT_TIMEOUT) -> str:
    """在隔离子进程中执行受限表达式。"""
    err = _validate_ast(expression)
    if err:
        return f"错误: {err}"

    script = textwrap.dedent(f"""
        import builtins, sys
        _ALLOWED = {sorted(_ALLOWED_FUNCS)!r}
        _g = {{n: getattr(builtins, n) for n in _ALLOWED}}
        try:
            r = eval(compile({expression!r}, "<sandbox>", "eval"), _g, {{}})
            print(repr(r))
        except Exception as e:
            print(f"错误: {{e}}", file=sys.stderr)
            sys.exit(1)
    """).strip()

    try:
        with tempfile.TemporaryDirectory(prefix="aether-sandbox-") as tmpdir:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", script],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=tmpdir,
                env={"PATH": "", "PYTHONIOENCODING": "utf-8"},
            )
    except subprocess.TimeoutExpired:
        return f"错误: 执行超时（{timeout}s）"
    except Exception as e:
        return f"错误: 子进程启动失败: {e}"

    out = (proc.stdout or "").strip()
    err_out = (proc.stderr or "").strip()
    if proc.returncode != 0:
        return err_out or f"错误: 子进程退出码 {proc.returncode}"
    if len(out) > _MAX_OUTPUT:
        out = out[:_MAX_OUTPUT] + "...(截断)"
    return out or "结果: (空)"
