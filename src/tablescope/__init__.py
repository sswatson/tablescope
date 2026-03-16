from tablescope.engine import TableEngine
from tablescope.widget import TableScopeWidget, view, widget

__all__ = ["TableEngine", "TableScopeWidget", "view", "widget", "main"]


def main() -> None:
    print("tablescope is a library. Use tablescope.view(...) inside a marimo notebook.")
