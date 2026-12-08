import contextlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import reconnect_chat_key as keytool

OLD_KEY = "sk-SYNTHETIC_OLD_KEY_000000000000"
NEW_KEY = "sk-SYNTHETIC_REUSED_KEY_000000000"


class Response:
    def __init__(self, body, status=200):
        self.body = body
        self.status = status
        self.read_limit = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        self.read_limit = limit
        return self.body[:limit]


class Opener:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.owner = (os.geteuid(), os.getegid())
        self.env = self.folder / "app.env"
        self.out = self.folder / "records"
        self.original = ("# synthetic fixture only\r\nYOUTOPIA_CHAT_OPENAI_API_KEY='" + OLD_KEY + "'\r\n"
                         "YOUTOPIA_CHAT_MODEL=\"gpt-synthetic-a\"\r\n"
                         "YOUTOPIA_INSIGHT_CHAT_MODEL=gpt-synthetic-b\r\n"
                         "YOUTOPIA_EDA_CHAT_MODEL=gpt-synthetic-b\r\n"
                         "YOUTOPIA_CHAT_BUDGET_EPOCH=unchanged-epoch\r\n"
                         "YOUTOPIA_CHAT_BUDGET_FILE=/synthetic/budget.json\r\n"
                         "YOUTOPIA_INSIGHT_CHAT_OPENAI_API_KEY=unused-keep-exact\r\n"
                         "OTHER_SETTING='한글과 공백'" ).encode()
        self.write(self.original)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, raw):
        self.env.write_bytes(raw)
        self.env.chmod(0o600)

    def run_tool(self, **kwargs):
        return keytool.reconnect(self.env, NEW_KEY, self.out, owner=self.owner, **kwargs)

    def assert_error(self, code, **kwargs):
        with self.assertRaises(keytool.ReconnectError) as raised:
            self.run_tool(**kwargs)
        self.assertEqual(raised.exception.code, code)
        return raised.exception

    def test_replaces_only_shared_value_and_preserves_every_other_byte(self):
        result = self.run_tool()
        expected = self.original.replace(("'" + OLD_KEY + "'").encode(), NEW_KEY.encode(), 1)
        self.assertEqual(self.env.read_bytes(), expected)
        self.assertEqual((self.out / "app.env.before").read_bytes(), self.original)
        self.assertEqual(result["changedKeys"], ["YOUTOPIA_CHAT_OPENAI_API_KEY"])
        self.assertEqual(result["metadataCheck"], "NOT_REQUESTED")
        self.assertEqual(result["modelMetadataRequests"], 0)
        self.assertFalse(result["appRestarted"])
        self.assertFalse(result["responsesGenerationVerified"])
        for path in (self.env, self.out / "app.env.before", self.out / "receipt.json"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        receipt = (self.out / "receipt.json").read_text()
        self.assertNotIn(OLD_KEY, receipt)
        self.assertNotIn(NEW_KEY, receipt)

    def test_already_connected_key_does_not_rewrite_the_environment(self):
        self.write(self.original.replace(OLD_KEY.encode(), NEW_KEY.encode()))
        inode = self.env.stat().st_ino
        result = self.run_tool()
        self.assertFalse(result["envChanged"])
        self.assertEqual(self.env.stat().st_ino, inode)
        self.assertFalse((self.out / "app.env.before").exists())

    def test_root_owned_service_group_directory_is_safe_without_group_write(self):
        info = SimpleNamespace(st_uid=self.owner[0], st_gid=self.owner[1] + 1,
                               st_mode=stat.S_IFDIR | 0o750)
        with patch.object(Path, "lstat", return_value=info):
            keytool.safe_directory(self.folder, self.owner)
            info.st_mode = stat.S_IFDIR | 0o770
            with self.assertRaises(keytool.ReconnectError) as raised:
                keytool.safe_directory(self.folder, self.owner)
            self.assertEqual(raised.exception.code, "UNSAFE_PARENT_DIRECTORY")
            info.st_mode = stat.S_IFDIR | 0o750
            info.st_uid += 1
            with self.assertRaises(keytool.ReconnectError):
                keytool.safe_directory(self.folder, self.owner)

    def test_private_file_group_does_not_grant_access_or_relax_0600(self):
        info = SimpleNamespace(st_uid=self.owner[0], st_gid=self.owner[1] + 1,
                               st_mode=stat.S_IFREG | 0o600, st_nlink=1)
        keytool.check_file(info, self.owner)
        info.st_mode = stat.S_IFREG | 0o640
        with self.assertRaises(keytool.ReconnectError):
            keytool.check_file(info, self.owner)

    def test_atomic_replacement_preserves_the_observed_private_file_group(self):
        real_fstat = os.fstat
        existing_group = self.owner[1] + 1
        def observed(fd):
            real = real_fstat(fd)
            fields = ("st_mode", "st_uid", "st_nlink", "st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
            return SimpleNamespace(**{name: getattr(real, name) for name in fields}, st_gid=existing_group)
        with patch.object(keytool.os, "fstat", side_effect=observed), patch.object(keytool.os, "fchown") as chown:
            result = self.run_tool()
        self.assertTrue(result["envChanged"])
        self.assertTrue(any(call.args[1:] == (self.owner[0], existing_group) for call in chown.call_args_list))
        self.assertEqual(self.env.read_bytes(), self.original.replace(("'" + OLD_KEY + "'").encode(), NEW_KEY.encode(), 1))

    def test_duplicate_any_setting_is_rejected_before_writing(self):
        raw = self.original + b"\nYOUTOPIA_CHAT_BUDGET_EPOCH=second"
        self.write(raw)
        self.assert_error("DUPLICATE_ENV_KEY")
        self.assertEqual(self.env.read_bytes(), raw)
        self.assertFalse(self.out.exists())

    def test_actual_relaxed_binding_overrides_fail_and_unused_names_are_preserved(self):
        for name in (b"YOUTOPIA_CHAT_APIKEY", b"YOUTOPIA_INSIGHTS_CHAT_API_KEY", b"YOUTOPIA_EDA_CHAT_APIKEY"):
            with self.subTest(name=name):
                raw = self.original + b"\n" + name + b"=synthetic-override"
                self.write(raw)
                self.assert_error("CONFLICTING_CHAT_KEY_OVERRIDE")
                self.assertEqual(self.env.read_bytes(), raw)

    def test_json_and_jvm_property_overrides_fail_safely(self):
        for extra in (b"SPRING_APPLICATION_JSON='{\"youtopia\":{\"insights\":{\"chat\":{\"api-key\":\"synthetic\"}}}}'", b"JAVA_TOOL_OPTIONS=-Dyoutopia.eda.chat.api-key=synthetic"):
            with self.subTest(extra=extra):
                self.write(self.original + b"\n" + extra)
                self.assert_error("CONFLICTING_CHAT_KEY_OVERRIDE")

    def test_symlinks_shared_permissions_and_hardlinks_are_rejected(self):
        self.env.chmod(0o644)
        self.assert_error("ENV_FILE_NOT_PRIVATE_REGULAR_ROOT_FILE")
        self.env.chmod(0o600)
        other = self.folder / "other"
        os.link(self.env, other)
        self.assert_error("ENV_FILE_NOT_PRIVATE_REGULAR_ROOT_FILE")
        other.unlink()
        self.env.rename(other)
        self.env.symlink_to(other)
        self.assert_error("ENV_FILE_OPEN_REJECTED")
        self.assertEqual(other.read_bytes(), self.original)

    def test_external_change_during_metadata_check_aborts_without_overwriting_it(self):
        external = self.original + b"\nEXTERNAL_CHANGE=keep"
        def mutate(*args):
            self.write(external)
            return 1
        with patch.object(keytool, "check_models", side_effect=mutate):
            self.assert_error("ENV_CHANGED_CONCURRENTLY", check_model_access=True)
        self.assertEqual(self.env.read_bytes(), external)
        self.assertNotIn(NEW_KEY.encode(), self.env.read_bytes())

    def test_final_compare_and_swap_failure_leaves_no_staged_secret_file(self):
        with patch.object(keytool, "check_unchanged", side_effect=[None, keytool.ReconnectError("ENV_CHANGED_CONCURRENTLY")]):
            error = self.assert_error("ENV_CHANGED_CONCURRENTLY")
        self.assertFalse(error.metadata["envChanged"])
        self.assertEqual(self.env.read_bytes(), self.original)
        self.assertEqual(list(self.folder.glob(".app.env.key-*")), [])

    def test_backup_failure_reports_no_environment_change(self):
        with patch.object(keytool, "private_write", side_effect=OSError(NEW_KEY)):
            error = self.assert_error("PRIVATE_WRITE_FAILED")
        self.assertFalse(error.metadata["envChanged"])
        self.assertEqual(self.env.read_bytes(), self.original)

    def test_receipt_failure_reports_the_completed_environment_change(self):
        original_write = keytool.private_write
        def fail_receipt(path, raw, owner):
            if path.name == "receipt.json":
                raise OSError(NEW_KEY)
            original_write(path, raw, owner)
        with patch.object(keytool, "private_write", side_effect=fail_receipt):
            error = self.assert_error("PRIVATE_WRITE_FAILED")
        self.assertTrue(error.metadata["envChanged"])
        self.assertIn(NEW_KEY.encode(), self.env.read_bytes())

    def test_short_file_read_is_rejected_instead_of_truncating_other_settings(self):
        with patch.object(keytool.os, "read", return_value=b"short"):
            self.assert_error("ENV_INCOMPLETE_READ")
        self.assertEqual(self.env.read_bytes(), self.original)

    def test_optional_metadata_checks_deduplicate_models_and_only_issue_bounded_gets(self):
        responses = [Response(json.dumps({"id": model, "object": "model"}).encode()) for model in ("gpt-synthetic-a", "gpt-synthetic-b")]
        client = Opener(responses)
        result = self.run_tool(check_model_access=True, opener=client)
        self.assertEqual(result["modelMetadataRequests"], 2)
        self.assertEqual(result["metadataCheck"], "PASSED_MODELS_METADATA_ONLY")
        self.assertEqual(len(client.requests), 2)
        for request, timeout in client.requests:
            self.assertEqual(request.method, "GET")
            self.assertTrue(request.full_url.startswith("https://api.openai.com/v1/models/"))
            self.assertIsNone(request.data)
            self.assertEqual(timeout, 10)
        self.assertTrue(all(response.read_limit == keytool.MAX_BODY_BYTES + 1 for response in responses))

    def test_401_and_403_never_write_and_do_not_expose_response_bodies(self):
        for status, code in ((401, "EXISTING_KEY_AUTH_REJECTED"), (403, "MODEL_METADATA_FORBIDDEN_RESPONSES_PERMISSION_UNKNOWN")):
            with self.subTest(status=status):
                error = HTTPError("https://api.openai.com/v1/models/gpt-synthetic-a", status, NEW_KEY, {}, io.BytesIO(NEW_KEY.encode()))
                caught = self.assert_error(code, check_model_access=True, opener=Opener([error]))
                self.assertEqual(caught.metadata["modelMetadataRequests"], 1)
                self.assertEqual(self.env.read_bytes(), self.original)
                self.assertFalse(self.out.exists())
                self.assertNotIn(NEW_KEY, str(caught))

    def test_redirects_oversized_bodies_and_wrong_model_identity_are_rejected(self):
        with self.assertRaises(keytool.ReconnectError) as caught:
            keytool.NoRedirect().redirect_request(None, None, 302, "", {}, "https://untrusted.invalid/")
        self.assertEqual(caught.exception.code, "MODEL_METADATA_REDIRECT_REJECTED")
        for body, code in ((b"x" * (keytool.MAX_BODY_BYTES + 1), "MODEL_METADATA_BODY_TOO_LARGE"), (b'{"id":"other","object":"model"}', "MODEL_METADATA_RESPONSE_INVALID")):
            with self.subTest(code=code):
                self.assert_error(code, check_model_access=True, opener=Opener([Response(body)]))
                self.assertEqual(self.env.read_bytes(), self.original)

    def test_cli_rejects_secret_arguments_and_redacts_unexpected_errors(self):
        captured = io.StringIO()
        with patch("sys.argv", ["reconnect_chat_key.py", "--out", str(self.out)]), patch.object(keytool.os, "geteuid", return_value=0), patch.object(keytool, "safe_directory"), patch.object(keytool, "snapshot", side_effect=RuntimeError(NEW_KEY)), contextlib.redirect_stdout(captured):
            self.assertEqual(keytool.main(), 2)
        result = json.loads(captured.getvalue())
        self.assertEqual(result["errorCode"], "RECONNECT_ABORTED")
        self.assertFalse(result["envChanged"])
        self.assertNotIn(NEW_KEY, captured.getvalue())
        captured = io.StringIO()
        with patch("sys.argv", ["reconnect_chat_key.py", "--out", str(self.out), "--key", NEW_KEY]), contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            self.assertEqual(keytool.main(), 2)
        self.assertEqual(json.loads(captured.getvalue())["errorCode"], "INVALID_COMMAND_ARGUMENTS")
        self.assertNotIn(NEW_KEY, captured.getvalue())


if __name__ == "__main__":
    unittest.main()
