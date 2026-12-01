"""A tool takes ctx only when it uses it for more than finding its client.

get_client() reads the caller from the request's contextvar and ignores any
ctx, so a ctx used only as get_client(ctx) is a parameter upstream's tool does
not have: it changes the signature line every upstream merge has to reconcile
(FORK.md, "Tool signatures are upstream's").
"""
import ast
import pathlib

SOURCE = pathlib.Path(__file__).resolve().parents[2] / "src" / "garmin_mcp"


def _tools():
    for path in sorted(SOURCE.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                "tool" in ast.unparse(d) for d in node.decorator_list
            ):
                yield path.name, node


def _only_resolves_a_client(node) -> bool:
    uses = [n for n in ast.walk(node) if isinstance(n, ast.Name) and n.id == "ctx"]
    resolving = [
        call for call in ast.walk(node)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        and call.func.id == "get_client" and len(call.args) == 1 and not call.keywords
        and isinstance(call.args[0], ast.Name) and call.args[0].id == "ctx"
    ]
    return len(uses) == len(resolving)


def test_no_tool_takes_a_ctx_it_uses_only_to_find_its_client():
    offenders = [
        f"{module}:{node.name}" for module, node in _tools()
        if node.args.args and node.args.args[0].arg == "ctx" and _only_resolves_a_client(node)
    ]
    assert not offenders, offenders


def test_the_tools_that_keep_ctx_use_it():
    kept = sorted(node.name for _, node in _tools()
                  if node.args.args and node.args.args[0].arg == "ctx")
    assert kept == [
        "list_health_report_metrics", "list_saved_health_reports",
        "run_custom_health_report", "save_custom_health_report",
    ]
