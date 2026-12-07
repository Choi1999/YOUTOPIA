"""Synthetic, offline checks for the restricted SSH sync protocol boundary."""
import copy
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import review_db_pipeline as pipeline
import review_sync_gateway as gateway
import review_sync_store as sync
from test_review_sync_store import make_job


class GatewayBoundary(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.saved, self.packet, _ = make_job(self.root / 'fixture')
        self.key = self.saved['modelKey']
        self.ident = self.saved['jobId']
        self.config = {'schema': gateway.CONFIG_SCHEMA, 'expectedModelKey': self.key,
                       'profilePath': '/private/profile.json',
                       'workerPath': '/private/worker.py', 'workDirectory': '/private/work'}
        self.store = Mock()
        self.status = {'jobId': self.ident, 'modelKey': self.key, 'state': 'PENDING',
                       'errorCode': None, 'hasResult': False}
        self.store.status.return_value = self.status

    def request(self, operation, **extra):
        return {'schema': gateway.REQUEST_SCHEMA, 'operation': operation,
                'modelKey': self.key, **extra}

    def serve(self, request=None, raw=None, command='review-sync', store=None):
        raw = raw if raw is not None else pipeline.canonical(request).encode()
        target = io.StringIO()
        result = gateway.serve(self.config, io.BytesIO(raw), target,
                               self.store if store is None else store, command)
        response = pipeline.parse(target.getvalue())
        self.assertEqual(response['schema'], gateway.RESPONSE_SCHEMA)
        return result, response, target.getvalue()

    def test_four_exact_operations_dispatch_to_only_the_expected_store_method(self):
        self.store.get_model.return_value = self.saved['model']
        code, response, _ = self.serve(self.request('MODEL'))
        self.assertEqual(code, 0)
        self.assertEqual(response['result'], self.saved['model'])
        self.store.get_model.assert_called_once_with(self.key)
        self.store.put_job.return_value = self.status
        code, response, _ = self.serve(self.request('PUT_JOB', packet=self.packet))
        self.assertEqual(code, 0)
        self.assertEqual(response['result'], self.status)
        self.store.put_job.assert_called_once_with(self.packet)
        code, response, _ = self.serve(self.request('STATUS', jobId=self.ident))
        self.assertEqual((code, response['result']), (0, self.status))
        self.store.get_result.return_value = {'syntheticResult': True}
        code, response, _ = self.serve(self.request('GET_RESULT', jobId=self.ident))
        self.assertEqual((code, response['result']), (0, {'syntheticResult': True}))
        self.store.get_result.assert_called_once_with(self.ident)

    def test_unknown_operations_and_extra_fields_never_reach_the_store(self):
        requests = [self.request(op) for op in ('SQL', 'COMMAND', 'DELETE', '', 'model')]
        requests += [self.request('MODEL', sql='DROP SCHEMA synthetic'),
                     self.request('STATUS'), self.request('PUT_JOB'),
                     self.request('GET_RESULT', jobId=self.ident, command='/bin/sh'),
                     [], None, {'schema': gateway.REQUEST_SCHEMA}]
        for request in requests:
            with self.subTest(request=request):
                code, response, _ = self.serve(request)
                self.assertEqual(code, 2)
                self.assertFalse(response['ok'])
        self.assertEqual(self.store.mock_calls, [])

    def test_model_gate_applies_to_all_operations_before_store_access(self):
        for operation in ('MODEL', 'PUT_JOB', 'STATUS', 'GET_RESULT'):
            request = self.request(operation)
            if operation == 'PUT_JOB': request['packet'] = self.packet
            if operation in ('STATUS', 'GET_RESULT'): request['jobId'] = self.ident
            for invalid in ('0' * 64, None, True, '../profile'):
                request['modelKey'] = invalid
                code, response, _ = self.serve(request)
                self.assertEqual(code, 2)
                self.assertEqual(response['errorCode'], 'SYNC_SELECTED_MODEL_REQUIRED')
        self.assertEqual(self.store.mock_calls, [])

    def test_packet_model_gate_and_tamper_reject_before_put(self):
        with patch.dict(self.config, expectedModelKey='0' * 64):
            request = self.request('PUT_JOB', packet=self.packet)
            request['modelKey'] = '0' * 64
            code, response, _ = self.serve(request)
            self.assertEqual((code, response['errorCode']), (2, 'SYNC_SELECTED_MODEL_REQUIRED'))
        packets = []
        changed = copy.deepcopy(self.packet); changed['modelKey'] = '0' * 64
        packets.append(changed)
        changed = copy.deepcopy(self.packet); changed['files']['inputs.jsonl']['base64'] = '!'
        packets.append(changed)
        changed = copy.deepcopy(self.packet); changed['files']['../private'] = {}
        packets.append(changed)
        for packet in packets:
            code, response, _ = self.serve(self.request('PUT_JOB', packet=packet))
            self.assertEqual(code, 2)
            self.assertFalse(response['ok'])
        self.store.put_job.assert_not_called()

    def test_replay_passes_identical_packet_without_mutation(self):
        self.store.put_job.return_value = self.status
        original = pipeline.canonical(self.packet)
        for _ in range(2):
            code, response, _ = self.serve(self.request('PUT_JOB', packet=self.packet))
            self.assertEqual((code, response['result']), (0, self.status))
        self.assertEqual(self.store.put_job.call_count, 2)
        self.assertTrue(all(call.args == (self.packet,)
                            for call in self.store.put_job.call_args_list))
        self.assertEqual(pipeline.canonical(self.packet), original)

    def test_invalid_job_ids_and_cross_model_status_block_result_access(self):
        for ident in ('../private', self.ident.upper(), True, None, 'not-a-uuid'):
            for operation in ('STATUS', 'GET_RESULT'):
                code, response, _ = self.serve(self.request(operation, jobId=ident))
                self.assertEqual(code, 2)
                self.assertFalse(response['ok'])
        self.assertEqual(self.store.mock_calls, [])
        self.store.status.return_value = {**self.status, 'modelKey': '0' * 64}
        code, response, _ = self.serve(self.request('GET_RESULT', jobId=self.ident))
        self.assertEqual(code, 2)
        self.assertEqual(response['errorCode'], 'SYNC_SELECTED_MODEL_REQUIRED')
        self.store.get_result.assert_not_called()

    def test_unknown_job_returns_null_without_asking_for_results(self):
        self.store.status.return_value = None
        for operation in ('STATUS', 'GET_RESULT'):
            code, response, _ = self.serve(self.request(operation, jobId=self.ident))
            self.assertEqual((code, response['result']), (0, None))
        self.store.get_result.assert_not_called()

    def test_forced_command_is_checked_before_stdin_is_read(self):
        source = Mock()
        source.read.side_effect = AssertionError('STDIN_MUST_NOT_BE_READ')
        for command in ('', 'review-sync ', 'review-sync; sh', 'review-sync\n',
                        'review-sync --sql', 'internal-sftp', '/bin/sh'):
            target = io.StringIO()
            self.assertEqual(gateway.serve(self.config, source, target,
                                          self.store, command), 2)
            self.assertEqual(pipeline.parse(target.getvalue())['errorCode'],
                             'SYNC_FORCED_COMMAND_REQUIRED')
        source.read.assert_not_called()
        self.assertEqual(self.store.mock_calls, [])

    def test_stdin_read_and_wire_size_are_bounded(self):
        source = Mock(); source.read.return_value = b'x' * 129
        target = io.StringIO()
        with patch.object(gateway, 'MAX_WIRE_BYTES', 128):
            code = gateway.serve(self.config, source, target, self.store, 'review-sync')
        self.assertEqual(code, 2)
        source.read.assert_called_once_with(129)
        self.assertEqual(pipeline.parse(target.getvalue())['errorCode'], 'SYNC_WIRE_SIZE_LIMIT')
        self.assertEqual(self.store.mock_calls, [])

    def test_invalid_json_utf8_and_exception_text_never_echo_raw_input(self):
        secret = 'SYNTHETIC private review password=never-echo'
        raw_cases = [secret.encode(), b'\xff' + secret.encode(),
                     ('{"schema":1,"schema":2,"private":' + json.dumps(secret) + '}').encode(),
                     (pipeline.canonical(self.request('MODEL')) + '\n' + secret).encode(),
                     ('{"private":' + json.dumps(secret) + ',"value":NaN}').encode()]
        for raw in raw_cases:
            code, response, text = self.serve(raw=raw)
            self.assertEqual(code, 2)
            self.assertFalse(response['ok'])
            self.assertNotIn(secret, text)
        self.store.get_model.side_effect = RuntimeError(secret)
        code, response, text = self.serve(self.request('MODEL'))
        self.assertEqual((code, response['errorCode']), (2, 'SYNC_GATEWAY_FAILED'))
        self.assertNotIn(secret, text)

    def test_status_does_not_publish_internal_packet_or_claim(self):
        store = sync.SyncStore(lambda _: self.fail('No database access expected'))
        record = {**self.status, 'packet': 'SYNTHETIC PRIVATE REVIEW',
                  'claimId': 'SYNTHETIC PRIVATE CLAIM', 'sha256': '0' * 64}
        with patch.object(store, '_record', return_value=record):
            code, response, text = self.serve(self.request('STATUS', jobId=self.ident), store=store)
        self.assertEqual((code, response['result']), (0, self.status))
        self.assertNotIn('SYNTHETIC PRIVATE', text)

    def test_config_is_exact_bounded_protected_and_has_absolute_runtime_paths(self):
        path = self.root / 'gpu.json'
        path.write_text(pipeline.canonical(self.config)); path.chmod(0o600)
        self.assertEqual(gateway.read_config(path), self.config)
        for mode in (0o620, 0o602, 0o666):
            path.chmod(mode)
            with self.assertRaisesRegex(ValueError, 'PROTECTED_CONFIG'):
                gateway.read_config(path)
        path.chmod(0o600)
        invalid = [{**self.config, 'extra': 'not-allowed'},
                   {**self.config, 'expectedModelKey': 'A' * 64},
                   {**self.config, 'workerPath': 'relative.py'},
                   {**self.config, 'profilePath': None},
                   {key: value for key, value in self.config.items() if key != 'workDirectory'}]
        for config in invalid:
            path.write_text(pipeline.canonical(config))
            with self.assertRaises(ValueError): gateway.read_config(path)
        path.write_text(' ' * 65537)
        with self.assertRaisesRegex(ValueError, 'PROTECTED_CONFIG'):
            gateway.read_config(path)
        path.write_text(pipeline.canonical(self.config))
        alias = self.root / 'alias.json'; alias.symlink_to(path)
        with self.assertRaisesRegex(ValueError, 'REGULAR_CONFIG'): gateway.read_config(alias)
        directory_alias = self.root / 'alias'; directory_alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'REGULAR_CONFIG'):
            gateway.read_config(directory_alias / path.name)
        with patch.object(gateway.os, 'geteuid', return_value=12345), \
                patch.object(Path, 'stat', return_value=Mock(st_uid=54321, st_mode=0o100600, st_size=1)):
            with self.assertRaises(ValueError): gateway.read_config(path)

    def test_peer_executor_uses_fixed_local_peer_identity_and_redacts_failures(self):
        sentinel = 'SYNTHETIC secret review with password=private'
        result = subprocess.CompletedProcess([], 0, stdout='null\n', stderr=sentinel)
        with patch.object(gateway.subprocess, 'run', return_value=result) as run:
            self.assertEqual(gateway.peer_executor('SELECT NULL;'), 'null\n')
        args, kwargs = run.call_args
        self.assertEqual(args[0], ['/usr/bin/psql', '-X', '-w', '-qAt', '-h',
            '/var/run/postgresql', '-U', 'ytp_review_sync', '-d', 'youtopia_analyzer',
            '-v', 'ON_ERROR_STOP=1'])
        self.assertNotIn('shell', kwargs)
        self.assertEqual(kwargs['input'], 'SELECT NULL;')
        self.assertEqual(set(kwargs['env']), {'PATH', 'LANG', 'PGPASSFILE', 'PGCONNECT_TIMEOUT', 'PGOPTIONS'})
        self.assertEqual(kwargs['env']['PGPASSFILE'], '/dev/null')
        self.assertEqual(kwargs['timeout'], 35)
        for failure in (subprocess.CompletedProcess([], 1, stdout=sentinel, stderr=sentinel),
                        OSError(sentinel), subprocess.TimeoutExpired('psql', 35, output=sentinel)):
            with patch.object(gateway.subprocess, 'run',
                              **({'side_effect': failure} if isinstance(failure, Exception)
                                 else {'return_value': failure})):
                with self.assertRaises((ValueError, RuntimeError)) as raised:
                    gateway.peer_executor('SELECT NULL;')
                self.assertNotIn(sentinel, str(raised.exception))


if __name__ == '__main__':
    unittest.main()
