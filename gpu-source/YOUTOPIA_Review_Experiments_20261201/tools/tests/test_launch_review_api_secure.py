"""Credential handoff tests use synthetic strings and never start a live API job."""
import contextlib
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('api_secure_launch', Path(__file__).resolve().parents[1] / 'launch_review_api_secure.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


class SecureLaunchTest(unittest.TestCase):
    def call(self, argv, values=('synthetic-openai-key', 'synthetic-gemini-key'), environment=None, tty=True):
        captured = io.StringIO()
        captured.isatty = lambda: tty
        with patch.dict(r.os.environ, environment or {}, clear=True), patch.object(r.sys.stdin, 'isatty', return_value=tty), \
                patch.object(r.sys.stderr, 'isatty', return_value=tty), patch.object(r.getpass, 'getpass', side_effect=values) as prompt, \
                patch.object(r.os, 'execve') as execute, contextlib.redirect_stderr(captured), contextlib.redirect_stdout(captured):
            result = r.main(argv)
        return result, captured.getvalue(), prompt, execute

    def test_explicit_live_flag_hides_keys_from_arguments_and_output(self):
        code, output, prompt, execute = self.call(['--run'])
        self.assertEqual(code, 0)
        binary, arguments, env = execute.call_args.args
        self.assertEqual(binary, '/bin/bash')
        self.assertEqual(arguments[-1], 'run')
        self.assertEqual(env['OPENAI_API_KEY'], 'synthetic-openai-key')
        self.assertEqual(env['GEMINI_API_KEY'], 'synthetic-gemini-key')
        self.assertEqual(env['CUDA_VISIBLE_DEVICES'], '')
        self.assertEqual(env['OMP_NUM_THREADS'], '1')
        self.assertNotIn('synthetic-openai-key', str(arguments) + output)
        self.assertNotIn('synthetic-gemini-key', str(arguments) + output)
        self.assertEqual(prompt.call_count, 2)

    def test_default_is_check_and_authorized_environment_keys_are_inherited(self):
        code, output, prompt, execute = self.call([], environment={'OPENAI_API_KEY': 'already-openai', 'GEMINI_API_KEY': 'already-gemini'})
        self.assertEqual(code, 0)
        self.assertEqual(execute.call_args.args[1][-1], 'check')
        prompt.assert_not_called()
        self.assertNotIn('already-openai', output)

    def test_non_tty_never_falls_back_to_echoing_input(self):
        code, output, prompt, execute = self.call(['--run'], tty=False)
        self.assertEqual(code, 2)
        prompt.assert_not_called()
        execute.assert_not_called()

    def test_blank_or_multiline_keys_do_not_launch(self):
        for value in ('', 'unsafe\nsecret'):
            code, output, _, execute = self.call(['--run'], values=[value])
            self.assertEqual(code, 2)
            execute.assert_not_called()
            self.assertNotIn(value if value else 'unused-sentinel', output)


if __name__ == '__main__':
    unittest.main()
