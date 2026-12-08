"""Run the iOS app's cheats default (main.m cheats_default) with a private environment, on any platform (pure C, no Foundation): the cheats folder the host gets when no env file
names one, and the values that stay as they are."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[3]


@unittest.skipUnless(shutil.which(os.environ.get('CC', 'clang')), 'a C compiler required')
class CheatsDefault(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools = tempfile.TemporaryDirectory(); cls.addClassCleanup(tools.cleanup)
        main = (REPO / 'dm/ios/Sources/main.m').read_text()
        default = main[main.index('static void cheats_default'):main.index('static int boot_env(void)')]
        source = Path(tools.name) / 'cheats_default.c'
        source.write_text('#include <stdio.h>\n#include <stdlib.h>\n' + default +
                          '\nint main(void) { cheats_default(); const char *e = getenv("DM_CHEATS"); puts(e ? e : "(unset)"); return 0; }\n')
        cls.exe = Path(tools.name) / 'cheats_default'
        subprocess.run([os.environ.get('CC', 'clang'), '-std=gnu11', '-Wall', '-Werror', str(source), '-o', str(cls.exe)], check=True)

    def boot(self, **values):
        env = {k: v for k, v in os.environ.items() if k not in ('DM_CHEATS', 'DM_ROOT')}
        env.update(values)
        return subprocess.run([str(self.exe)], capture_output=True, text=True, env=env)

    def test_no_folder_named_is_the_apps_documents_cheats(self):
        result = self.boot()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'cheats')
        # The log says where the value comes from
        self.assertIn('boot: env DM_CHEATS=cheats (default: neither DM_CHEATS nor DM_ROOT is set; Documents/cheats)', result.stderr)

    def test_a_folder_that_is_set_stays(self):
        self.assertEqual(self.boot(DM_CHEATS='my-cheats').stdout.strip(), 'my-cheats')
        self.assertEqual(self.boot(DM_ROOT='/elsewhere').stdout.strip(), '(unset)')
        for set_root in ({}, {'DM_ROOT': '/elsewhere'}):
            result = self.boot(DM_CHEATS='off', **set_root)   # the way to turn cheats off: DM_ROOT does not switch them back on
            self.assertEqual(result.stdout.strip(), 'off')
            self.assertNotIn('default:', result.stderr)

    def test_an_empty_value_counts_as_not_set(self):
        self.assertEqual(self.boot(DM_CHEATS='').stdout.strip(), 'cheats')
        self.assertEqual(self.boot(DM_ROOT='').stdout.strip(), 'cheats')
        self.assertEqual(self.boot(DM_CHEATS='', DM_ROOT='/elsewhere').stdout.strip(), '')   # the empty value stays; the host then takes <DM_ROOT>/cheats, its own rule
        self.assertNotIn('default:', self.boot(DM_CHEATS='', DM_ROOT='/elsewhere').stderr)


if __name__ == '__main__': unittest.main()
