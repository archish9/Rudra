"""Call a project's declared console-script entry point the way the script would.

argv: <package root> <module:function> <cli args...>
"""

import importlib
import sys

root, target, *args = sys.argv[1:]
sys.path.insert(0, root)
module, func = target.split(":")
sys.argv = ["unitbox", *args]
result = getattr(importlib.import_module(module), func)()
sys.exit(result)
