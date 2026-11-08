"""The network guard (tests/__init__.py): nothing in the run reached for the
internet. Named to run last in `unittest discover`, so it sees every test's
attempts; run on its own it checks the guard itself.

Run with: py -m unittest discover -s tests
"""

import os
import socket
import sys
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tests  # noqa: E402


class NoNetworkTests(unittest.TestCase):
    def test_the_guard_blocks_the_internet_and_allows_this_machine(self):
        before = len(tests.NETWORK_ATTEMPTS)
        with self.assertRaises(tests.NetworkBlocked):
            socket.getaddrinfo("graphql.anilist.co", 443)
        s = socket.socket()
        try:
            with self.assertRaises(tests.NetworkBlocked):
                s.connect(("93.184.216.34", 80))
        finally:
            s.close()
        with self.assertRaises((urllib.error.URLError, tests.NetworkBlocked)):
            urllib.request.urlopen("https://graphql.anilist.co", timeout=2)
        socket.getaddrinfo("127.0.0.1", 80)                      # this machine is fine
        self.assertGreaterEqual(len(tests.NETWORK_ATTEMPTS) - before, 3)
        del tests.NETWORK_ATTEMPTS[before:]                      # these were on purpose

    def test_nothing_in_the_run_reached_for_the_internet(self):
        tried = sorted({f"{host} (during {test})" for host, test, _where in tests.NETWORK_ATTEMPTS})
        self.assertEqual([], tried, "a test tried to reach the network; see the "
                                    "'[tests] blocked a network call' output above")


if __name__ == "__main__":
    unittest.main()
