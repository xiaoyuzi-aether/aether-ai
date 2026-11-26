"""沙箱子进程隔离测试。"""
from ether_ai.agent.sandbox import run_expression, _validate_ast


def test_basic_arithmetic():
    assert "5050" in run_expression("sum(range(1,101))")


def test_blocks_import():
    out = run_expression("__import__('os').system('echo hi')")
    assert "错误" in out


def test_blocks_dunder_attribute():
    out = run_expression("().__class__.__base__.__subclasses__()")
    assert "错误" in out


def test_blocks_type_trampoline():
    out = run_expression("type.__getattribute__(object, '__subclasses__')()")
    assert "错误" in out


def test_timeout():
    out = run_expression("sum(range(10**12))", timeout=1)
    assert "超时" in out or "错误" in out


def test_syntax_error():
    out = run_expression("1 +")
    assert "错误" in out


def test_output_truncation():
    out = run_expression("sorted(range(1000))")
    assert len(out) <= 4096 + 20


def test_validate_ast_pass():
    assert _validate_ast("sum(range(1,10))") is None


def test_validate_ast_reject():
    assert _validate_ast("__import__('os')") is not None
