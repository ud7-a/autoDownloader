"""utils/leave.py: the app ends before PyQt's own clean-up, which crashed now and
then, but not before its own work is done.

Run with: py -m unittest discover -s tests
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
__import__("tests")

CHILD = """
import atexit, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, sys.argv[1])
from utils import leave
def note(name, wait):
    time.sleep(wait)
    open(sys.argv[2] + "/" + name, "w").close()
atexit.register(note, "atexit", 0)                         # where PyQt's clean-up runs
threading.Thread(target=note, args=("download", .3)).start()
ThreadPoolExecutor(1).submit(note, "pool", .3)
threading.Thread(target=note, args=("browser", .6), name=leave.BROWSER_CLOSER, daemon=True).start()
threading.Thread(target=time.sleep, args=(60,), daemon=True).start()
print("said", end="")
leave.leave(7)
"""


class LeaveTests(unittest.TestCase):
    def test_the_work_is_finished_and_the_cleanup_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "-c", CHILD, ROOT, d], capture_output=True, text=True,
                               timeout=40, stdin=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.assertEqual((7, "said"), (r.returncode, r.stdout), r.stderr)
            self.assertEqual(["browser", "download", "pool"], sorted(os.listdir(d)))

    def test_a_failing_step_still_ends_the_app(self):
        from utils import leave
        with mock.patch.object(leave, "_wait_for_threads", side_effect=RuntimeError), \
                mock.patch.object(leave, "_wait_for_browser"), mock.patch.object(leave, "_keep_clipboard"), \
                mock.patch.object(leave, "_flush") as flush, mock.patch.object(leave.os, "_exit") as end:
            leave.leave(3)
        flush.assert_called_once()
        end.assert_called_once_with(3)

    def test_main_leaves_this_way_once_qt_is_up(self):
        with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as f:
            running = f.read().split("app = QApplication(", 1)[1]
        self.assertIsNone(re.search(r"\bsys\.exit\(", running))
        self.assertTrue(running.rstrip().endswith("leave(exit_code)"))


if __name__ == "__main__":
    unittest.main()
