"""Every setting the app writes is read back at the next start.

load_config reads only the keys utils/config.py lists, so one missing there works
until the app is closed and is then forgotten, without a word. It happened to the
keyboard shortcuts, then to Library > Free up space (found 2026-12-22).

Run with: py -m unittest tests.test_settings_kept
"""
import ast
import glob
import os
import unittest

__import__("tests")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _is_settings(node):
    return isinstance(node, ast.Name) and node.id == "app_settings"


def settings_used():
    """{key: file}: app_settings["key"], .get("key"), and through a constant
    (app_settings[storage.KEEP_SETTING])."""
    trees, constants = {}, {}
    for path in [os.path.join(ROOT, "main.py")] + [
            p for d in ("ui", "core", "utils") for p in glob.glob(os.path.join(ROOT, d, "*.py"))]:
        with open(path, encoding="utf-8") as f:
            trees[path] = ast.parse(f.read())
        module = os.path.splitext(os.path.basename(path))[0]
        for node in trees[path].body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                    and isinstance(node.value.value, str):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        constants[(module, target.id)] = node.value.value
    used = {}
    for path, tree in trees.items():
        module = os.path.splitext(os.path.basename(path))[0]
        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript) and _is_settings(node.value):
                key = node.slice
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and _is_settings(node.func.value) and node.func.attr in ("get", "setdefault") and node.args:
                key = node.args[0]
            else:
                continue
            if isinstance(key, ast.Constant):
                used[key.value] = module
            elif isinstance(key, ast.Name) and (module, key.id) in constants:
                used[constants[(module, key.id)]] = module
            elif isinstance(key, ast.Attribute) and isinstance(key.value, ast.Name) \
                    and (key.value.id, key.attr) in constants:
                used[constants[(key.value.id, key.attr)]] = module
    return used


def settings_listed():
    """The keys of app_settings as utils/config.py writes them: the live dict
    loses some to other tests (an ended download pops "unfinished_session")."""
    with open(os.path.join(ROOT, "utils", "config.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    listed = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                  and any(_is_settings(t) for t in node.targets))
    return {key.value for key in listed.keys if isinstance(key, ast.Constant)}


class EverySettingIsKept(unittest.TestCase):
    def test_all_are_listed(self):
        used, listed = settings_used(), settings_listed()
        self.assertIn("cleanup_keep", used)              # found through its constant
        self.assertIn("download_dir", used)
        self.assertEqual({}, {k: where for k, where in used.items() if k not in listed})


if __name__ == "__main__":
    unittest.main()
