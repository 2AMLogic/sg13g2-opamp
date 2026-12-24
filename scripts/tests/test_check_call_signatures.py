"""Offline tests for scripts/check_call_signatures.py (stdlib only)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check_call_signatures as chk  # noqa: E402


class CheckTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.n = 0
        self.asserted = []

    def tearDown(self):
        self._td.cleanup()

    def reset(self):
        """Drop the modules earlier assertions wrote; fixtures written with
        ``write()`` directly stay."""
        for rel in self.asserted:
            (self.root / rel).unlink(missing_ok=True)
        self.asserted = []

    def write(self, source, rel=None):
        """Write a module under the scanned roots; returns its relative path."""
        self.n += 1
        rel = rel or f"signoff/mod{self.n}.py"
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(source)
        return rel

    def run_check(self):
        return chk.check(self.root)

    def assertClean(self, source, rel=None):
        self.reset()
        self.asserted.append(self.write(source, rel))
        out = self.run_check()
        self.assertEqual(out, [], "expected no problems, got:\n" + "\n".join(out))

    def assertFlagged(self, source, *fragments, rel=None):
        self.reset()
        path = self.write(source, rel)
        self.asserted.append(path)
        out = self.run_check()
        self.assertTrue(out, "expected a problem, got none")
        for fragment in fragments:
            self.assertTrue(
                any(fragment in p for p in out),
                f"no problem mentions {fragment!r}:\n" + "\n".join(out),
            )
        for p in out:
            self.assertTrue(p.startswith(path + ":"), f"problem does not name the calling file:\n{p}")
        return out


class ArityTest(CheckTest):
    def test_matching_call_is_clean(self):
        self.assertClean(
            "def _f(key, state, phrase, spec, env):\n"
            "    return key\n"
            "_f('k', {}, 'p', {}, {})\n"
        )

    def test_too_many_positional_arguments(self):
        # The #734 shape: PR #731 changed a shared helper's parameter list
        # while PR #729 added a call site in the old shape; git saw no
        # conflict and each PR's own CI was green.
        self.assertFlagged(
            "def _carry(key, state, phrase, spec, env):\n"
            "    return key\n"
            "_carry('k', {}, 'p', {}, {}, [])\n",
            "_carry", "at most 5 positional", "6 were given",
        )

    def test_missing_required_argument(self):
        self.assertFlagged(
            "def _f(key, state, phrase):\n    return key\n_f('k')\n",
            "missing argument(s)", "state", "phrase",
        )

    def test_defaults_allow_omission(self):
        self.assertClean("def _f(a, b=1, *, c=2):\n    return a\n_f(1)\n_f(1, 2, c=3)\n")

    def test_keyword_only_parameter(self):
        self.assertFlagged(
            "def _f(a, *, b):\n    return a\n_f(1)\n",
            "missing argument(s)", "'b'",
        )
        self.assertFlagged(
            "def _f(a, *, b):\n    return a\n_f(1, 2)\n",
            "at most 1 positional", "2 were given",
        )
        self.assertClean("def _f(a, *, b):\n    return a\n_f(1, b=2)\n")

    def test_unknown_keyword_argument(self):
        self.assertFlagged(
            "def _f(a, b):\n    return a\n_f(1, 2, errors=[])\n",
            "accepts no argument(s) named", "'errors'",
        )
        self.assertClean("def _f(a, b, **kw):\n    return a\n_f(1, 2, errors=[])\n")

    def test_keyword_repeats_positional(self):
        self.assertFlagged(
            "def _f(a, b):\n    return a\n_f(1, a=2)\n",
            "multiple values", "'a'",
        )

    def test_var_positional_and_var_keyword_accept_anything(self):
        self.assertClean("def _f(*args, **kw):\n    return args\n_f(1, 2, 3, x=4)\n")

    def test_positional_only_parameter_rejects_keyword(self):
        self.assertFlagged(
            "def _f(a, /, b):\n    return a\n_f(1, a=2)\n",
            "accepts no argument(s) named", "'a'",
        )

    def test_async_def_and_lambda(self):
        self.assertFlagged(
            "async def _f(a):\n    return a\n_f()\n",
            "missing argument(s)", "'a'",
        )
        self.assertFlagged("_g = lambda x: x\n_g()\n", "missing argument(s)", "'x'")

    def test_conditional_definitions_any_match(self):
        source = (
            "import sys\n"
            "if sys.version_info >= (3, 9):\n"
            "    def _f(a, b=None):\n        return a\n"
            "else:\n"
            "    def _f(a, b):\n        return a\n"
        )
        self.assertClean(source + "_f(1)\n")
        self.assertFlagged(source + "_f(1, 2, 3)\n", "at most 2 positional")


class UncertainTargetTest(CheckTest):
    def test_star_args_call_site_is_not_guessed(self):
        self.assertClean("def _f(a, b):\n    return a\nargs = (1, 2, 3)\n_f(*args)\n")

    def test_star_args_site_still_rejects_unknown_keyword(self):
        self.assertFlagged(
            "def _f(a, b):\n    return a\nargs = (1,)\n_f(*args, bogus=2)\n",
            "accepts no argument(s) named", "'bogus'",
        )

    def test_double_star_call_site_is_not_guessed(self):
        self.assertClean("def _f(a, b):\n    return a\nkw = {'b': 1, 'nope': 2}\n_f(1, **kw)\n")

    def test_parameter_shadows_module_function(self):
        self.assertClean("def _f(a):\n    return a\ndef g(_f):\n    return _f(1, 2, 3)\n")

    def test_local_assignment_shadows_module_function(self):
        self.assertClean("def _f(a):\n    return a\ndef g():\n    _f = print\n    return _f(1, 2, 3)\n")

    def test_for_and_with_targets_shadow_module_function(self):
        self.assertClean("def _f(a):\n    return a\ndef g(items):\n    for _f in items:\n        _f(1, 2)\n")

    def test_nested_def_shadows_module_function(self):
        self.assertClean(
            "def _f(a):\n    return a\ndef g():\n    def _f(x, y):\n        return x\n    return _f(1, 2)\n"
        )

    def test_closure_shadows_module_function(self):
        self.assertClean(
            "def _f(a):\n    return a\ndef outer():\n    def _f(x, y):\n        return x\n"
            "    def inner():\n        return _f(1, 2)\n    return inner\n"
        )

    def test_function_local_import_shadows_module_function(self):
        self.assertClean("def _f(a):\n    return a\ndef g():\n    import json as _f\n    return _f(1, 2)\n")

    def test_global_declaration_skips(self):
        self.assertClean("def _f(a):\n    return a\ndef g():\n    global _f\n    return _f(1, 2)\n")

    def test_lambda_parameter_shadows_module_function(self):
        self.assertClean("def _f(a):\n    return a\ng = lambda _f: _f(1, 2)\n")

    def test_rebound_name_is_skipped(self):
        self.assertClean("def _f(a):\n    return a\n_f = _f.__call__\n_f(1, 2)\n")

    def test_name_assigned_instead_of_defined_is_skipped(self):
        self.assertClean("_f = print\n_f(1, 2, 3)\n")

    def test_opaque_decorator_skips(self):
        self.assertClean(
            "def takes_extra(fn):\n    return fn\n@takes_extra\ndef _f(a):\n    return a\n_f(1, 2)\n"
        )

    def test_any_opaque_definition_skips_the_name(self):
        self.assertClean(
            "def deco(fn):\n    return fn\nimport sys\n"
            "if sys.platform == 'win32':\n    @deco\n    def _f(a, b):\n        return a\n"
            "else:\n    def _f(a):\n        return a\n"
            "_f(1, 2)\n"
        )

    def test_transparent_decorator_is_checked(self):
        self.assertFlagged(
            "import functools\n@functools.lru_cache(maxsize=None)\ndef _f(a):\n    return a\n_f(1, 2)\n",
            "at most 1 positional",
        )
        self.assertClean("import functools\n@functools.cache\ndef _f(a):\n    return a\n_f(1)\n")

    def test_attribute_calls_are_not_checked(self):
        self.assertClean(
            "def _f(a):\n    return a\nclass C:\n    def m(self):\n        return self._f(1, 2, 3)\n"
            "obj = C()\nobj._f(1, 2)\n_f(1)\n"
        )

    def test_method_name_does_not_shadow_module_function_for_bare_call(self):
        # A method is not a module-level binding: a bare call still reaches the
        # module function.
        self.assertFlagged(
            "def _f(a):\n    return a\nclass C:\n    def _f(self, a, b):\n        return a\n"
            "    def m(self):\n        self._f(1, 2)\n        return _f(1, 2)\n",
            "at most 1 positional",
        )

    def test_class_body_scope(self):
        self.assertFlagged(
            "def _f(a):\n    return a\nclass C:\n    x = _f(1, 2)\n",
            "at most 1 positional",
        )
        self.assertClean(
            "def _f(a):\n    return a\nclass C:\n    def _f(x, y, z):\n        return x\n    x = _f(1, 2)\n"
        )
        # Class scope is not visible inside methods or lambdas in the body.
        self.assertFlagged(
            "def _f(a):\n    return a\nclass C:\n    def _f(x, y, z):\n        return x\n"
            "    def m(self):\n        return _f(1, 2)\n",
            "at most 1 positional",
        )

    def test_star_import_is_not_guessed(self):
        self.write("def _f(a):\n    return a\n", "signoff/helper.py")
        self.assertClean("from helper import *\n_f(1, 2, 3)\n")

    def test_call_in_default_and_decorator_expressions(self):
        self.assertFlagged(
            "def _f(a):\n    return a\ndef g(x=_f(1, 2)):\n    return x\n",
            "at most 1 positional",
        )
        self.assertFlagged(
            "def _f(a):\n    return a\ndef deco(fn):\n    return fn\n@deco(_f(1, 2))\ndef g():\n    return 1\n",
            "at most 1 positional",
        )

    def test_enclosing_scope_of_method_defaults(self):
        # A default is evaluated where the def executes, not inside the method.
        self.assertFlagged(
            "def _f(a):\n    return a\nclass C:\n    def m(self, x=_f(1, 2)):\n        return x\n",
            "at most 1 positional",
        )


class CrossModuleTest(CheckTest):
    def helper(self, name="helper.py", body="def _f(a, b):\n    return a\n"):
        return self.write(body, f"signoff/{name}")

    def test_from_import_same_directory(self):
        self.helper()
        self.assertFlagged(
            "from helper import _f\n_f(1, 2, 3)\n", "at most 2 positional", rel="signoff/caller.py"
        )
        self.reset()
        self.asserted.append(self.write("from helper import _f\n_f(1, 2)\n", "signoff/ok.py"))
        self.assertEqual(self.run_check(), [])

    def test_from_import_with_alias(self):
        self.helper()
        self.assertFlagged(
            "from helper import _f as carrier\ncarrier(1)\n",
            "missing argument(s)",
            "'b'",
            rel="signoff/caller.py",
        )

    def test_import_alias_attribute_call(self):
        self.helper()
        self.assertFlagged(
            "import helper\nhelper._f(1)\n", "missing argument(s)", "'b'", rel="signoff/caller.py"
        )
        self.assertFlagged(
            "import helper as h\nh._f(1)\n", "missing argument(s)", "'b'", rel="signoff/caller.py"
        )

    def test_import_resolves_to_package_init(self):
        self.write("def _f(a, b):\n    return a\n", "signoff/pkg/__init__.py")
        self.assertFlagged("import pkg\npkg._f(1)\n", "missing argument(s)", "'b'", rel="signoff/caller.py")

    def test_multi_level_attribute_call_is_skipped(self):
        self.write("def _f(a, b):\n    return a\n", "signoff/pkg/mod.py")
        self.write("", "signoff/pkg/__init__.py")
        self.assertClean("import pkg.mod\npkg.mod._f(1)\n", rel="signoff/caller.py")

    def test_from_dotted_module_import(self):
        self.write("def _f(a, b):\n    return a\n", "signoff/pkg/mod.py")
        self.write("", "signoff/pkg/__init__.py")
        self.assertFlagged(
            "from pkg.mod import _f\n_f(1)\n", "missing argument(s)", "'b'", rel="signoff/caller.py"
        )

    def test_relative_import(self):
        self.write("def _f(a, b):\n    return a\n", "signoff/pkg/helper.py")
        self.write("", "signoff/pkg/__init__.py")
        self.assertFlagged(
            "from .helper import _f\n_f(1)\n", "missing argument(s)", "'b'", rel="signoff/pkg/mod.py"
        )
        self.assertFlagged(
            "from . import helper\nhelper._f(1)\n", "missing argument(s)", "'b'", rel="signoff/pkg/mod.py"
        )
        self.write("", "signoff/pkg/sub/__init__.py")
        self.assertFlagged(
            "from ..helper import _f\n_f(1)\n", "missing argument(s)", "'b'", rel="signoff/pkg/sub/mod.py"
        )

    PARENT = "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"

    def test_directory_the_module_puts_on_sys_path(self):
        self.write("def _f(a, b):\n    return a\n", "scripts/target.py")
        self.assertFlagged(
            "from pathlib import Path\nimport sys\n" + self.PARENT + "import target\ntarget._f(1)\n",
            "missing argument(s)",
            "'b'",
            rel="scripts/tests/test_x.py",
        )

    def test_directory_outside_the_search_path_is_not_assumed(self):
        # Python finds a module in the importing file's own directory and on
        # sys.path, never in an ancestor for free; neither does the check.
        self.write("def _f(a, b):\n    return a\n", "scripts/target.py")
        self.assertClean("import target\ntarget._f(1)\n", rel="scripts/tests/test_x.py")
        self.write("def _f(a, b):\n    return a\n", "signoff/other.py")
        self.assertClean("import other\nother._f(1)\n", rel="scripts/caller.py")

    def test_ambiguous_module_name_is_skipped(self):
        self.write("def _f(a, b):\n    return a\n", "scripts/target.py")
        self.write("def _f(a, b, c):\n    return a\n", "scripts/tests/target.py")
        self.assertClean(
            "from pathlib import Path\nimport sys\n" + self.PARENT + "import target\ntarget._f(1)\n",
            rel="scripts/tests/test_x.py",
        )

    def test_sys_path_idioms(self):
        # The forms this repo's benches use to reach sim/tools from sim/<bench>/klt.
        self.write("def _f(a, b):\n    return a\n", "sim/tools/klt_envelope.py")
        head = "import os\nimport sys\nfrom pathlib import Path\n"
        idioms = [
            "HERE = os.path.dirname(os.path.abspath(__file__))\n"
            "_TOOLS = os.path.normpath(os.path.join(HERE, '..', '..', 'tools'))\n"
            "if _TOOLS not in sys.path:\n    sys.path.insert(0, _TOOLS)\n",
            "HERE = os.path.dirname(os.path.abspath(__file__))\n"
            "sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..', '..', 'tools')))\n",
            "_TOOLS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools'))\n"
            "sys.path.insert(0, _TOOLS)\n",
            "HERE = Path(__file__).resolve().parent\n"
            "sys.path.insert(0, str(HERE.parents[1] / 'tools'))\n",
            "TOOLS_DIR = Path(__file__).resolve().parents[2] / 'tools'\n"
            "sys.path.insert(0, str(TOOLS_DIR))\n",
            "REPO = Path(__file__).resolve().parents[3]\n"
            "sys.path.append(str(REPO / 'sim' / 'tools'))\n",
        ]
        for i, idiom in enumerate(idioms):
            self.reset()
            self.asserted.append(
                self.write(
                    head + idiom + "import klt_envelope as E\nE._f(1)\n",
                    f"sim/bench{i}/klt/mod.py",
                )
            )
            out = self.run_check()
            self.assertEqual(len(out), 1, f"idiom {i} not resolved:\n" + "\n".join(out))
            self.assertIn("'b'", out[0])

    def test_sys_path_entry_that_does_not_follow_from_the_file_is_skipped(self):
        self.write("def _f(a, b):\n    return a\n", "sim/tools/klt_envelope.py")
        head = "import os\nimport sys\nfrom pathlib import Path\n"
        for i, setup in enumerate(
            [
                "sys.path.insert(0, os.environ['TOOLS'])\n",
                "sys.path.insert(0, 'tools')\n",
                # assigned twice: which value holds is not known
                "HERE = os.path.dirname(os.path.abspath(__file__))\n"
                "if os.sep == '/':\n    TOOLS = os.path.join(HERE, '..', '..', 'tools')\n"
                "else:\n    TOOLS = os.path.join(HERE, '..', 'tools')\n"
                "sys.path.insert(0, TOOLS)\n",
            ]
        ):
            self.reset()
            self.asserted.append(
                self.write(head + setup + "import klt_envelope as E\nE._f(1)\n", f"sim/bench{i}/klt/mod.py")
            )
            self.assertEqual(self.run_check(), [], f"setup {i} should be skipped")

    def test_module_does_not_resolve_an_import_to_itself(self):
        # setuptools/_distutils/sysconfig.py does `import sysconfig` for the
        # stdlib module; a file never means itself by a bare import.
        self.assertClean(
            "import sysconfig\nsysconfig.parse_config_h(1, 2, 3)\n", rel="signoff/sysconfig.py"
        )
        self.write("def parse_config_h(fp):\n    return {}\n", "signoff/sysconfig.py")
        self.assertClean("import sysconfig\nsysconfig.parse_config_h(1, 2)\n", rel="signoff/sysconfig.py")

    def test_module_inside_a_package_does_not_see_its_own_directory(self):
        # Without a sys.path entry, a bare import in a package never reaches
        # a sibling of the importing file.
        self.write("", "signoff/pkg/__init__.py")
        self.write("def _f(a, b):\n    return a\n", "signoff/pkg/helper.py")
        self.assertClean("import helper\nhelper._f(1)\n", rel="signoff/pkg/mod.py")
        self.assertFlagged(
            "import os\nimport sys\n"
            "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n"
            "import helper\nhelper._f(1)\n",
            "missing argument(s)",
            "'b'",
            rel="signoff/pkg/mod.py",
        )

    def test_unresolvable_module_is_skipped(self):
        self.assertClean("from no_such_module import _f\n_f(1, 2, 3)\n", rel="signoff/caller.py")
        self.assertClean("import os\nos._f(1)\n", rel="signoff/caller.py")

    def test_imported_name_that_is_not_a_def_is_skipped(self):
        self.write("_f = print\n", "signoff/helper.py")
        self.assertClean("from helper import _f\n_f(1, 2, 3)\n", rel="signoff/caller.py")

    def test_imported_module_with_opaque_decorator_is_skipped(self):
        self.write("def deco(fn):\n    return fn\n@deco\ndef _f(a):\n    return a\n", "signoff/helper.py")
        self.assertClean("from helper import _f\n_f(1, 2)\n", rel="signoff/caller.py")

    def test_unparseable_imported_module(self):
        self.write("def broken(:\n    pass\n", "signoff/helper.py")
        self.write("from helper import _f\n_f(1, 2, 3)\n", "signoff/caller.py")
        out = self.run_check()
        self.assertEqual(len(out), 1, out)
        self.assertTrue(out[0].startswith("signoff/helper.py: cannot parse"), out)


class EnvironmentTest(CheckTest):
    def test_syntax_error_is_reported(self):
        self.write("def broken(:\n    pass\n", "sim/broken.py")
        out = self.run_check()
        self.assertEqual(len(out), 1, out)
        self.assertTrue(out[0].startswith("sim/broken.py: cannot parse"), out)

    def test_files_outside_the_roots_are_ignored(self):
        self.write("def _f(a):\n    return a\n_f(1, 2)\n", "elsewhere/mod.py")
        self.assertEqual(chk.find_modules(self.root), [])
        self.assertEqual(self.run_check(), [])

    def test_main_exit_codes(self):
        self.write("def _f(a):\n    return a\n_f(1)\n", "signoff/mod.py")
        self.assertEqual(chk.main(["--root", str(self.root)]), 0)
        self.write("def _f(a):\n    return a\n_f(1, 2)\n", "signoff/bad.py")
        self.assertEqual(chk.main(["--root", str(self.root)]), 1)

    def test_empty_scan_is_a_usage_error(self):
        self.assertEqual(chk.main(["--root", str(self.root)]), 2)

    def test_missing_root_is_a_usage_error(self):
        self.assertEqual(chk.main(["--root", str(self.root / "nope")]), 2)

    def test_problem_names_the_call_and_the_definition(self):
        self.write("def _f(a):\n    return a\n\n\n_f(1, 2)\n", "signoff/mod.py")
        out = self.run_check()
        self.assertEqual(len(out), 1, out)
        self.assertTrue(out[0].startswith("signoff/mod.py:5:"), out)
        self.assertIn("_f(1, 2)", out[0])
        self.assertIn("signoff/mod.py:1", out[0])


if __name__ == "__main__":
    unittest.main()
