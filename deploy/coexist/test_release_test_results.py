from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from release_test_results import ABORT_MESSAGE, ABORT_TYPE, LINUX_REQUIRED_METHODS, NATIVE_METHODS, validate_java_results


class NarrowJavaReleaseGateTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root = Path(self.temp.name)
        self.paths = {}
        for suite in NATIVE_METHODS:
            cases = []
            for method in sorted(NATIVE_METHODS[suite] | LINUX_REQUIRED_METHODS[suite]):
                cases.append((method, self.skip(suite, method) if method in NATIVE_METHODS[suite] else None))
            self.paths[suite] = self.report('test', suite, cases)
        self.other = self.report('test', 'synthetic.OtherTest', [('ordinary()', None)])
        self.integration = self.report('integrationTest', 'synthetic.DatabaseIntegrationTest', [('realQueryFixture()', None)])

    @staticmethod
    def skip(suite, method):
        return {'type': ABORT_TYPE, 'message': ABORT_MESSAGE, 'text': ABORT_TYPE + ': ' + ABORT_MESSAGE + '\n'
            '\tat org.junit.jupiter.api.Assumptions.assumeTrue(Assumptions.java:1)\n'
            '\tat ' + suite + '.' + method[:-2] + '(SyntheticTest.java:1)\n'}

    def report(self, phase, suite, cases):
        path = self.root / phase / ('TEST-' + suite + '.xml'); path.parent.mkdir(exist_ok=True)
        root = ET.Element('testsuite', {'name': suite, 'tests': str(len(cases)), 'errors': '0', 'failures': '0', 'skipped': str(sum(value is not None for _, value in cases))})
        for method, value in cases:
            case = ET.SubElement(root, 'testcase', {'name': method, 'classname': suite})
            if value is not None:
                node = ET.SubElement(case, 'skipped', {key: value[key] for key in ('type', 'message')}); node.text = value['text']
        ET.ElementTree(root).write(path, encoding='utf-8', xml_declaration=True); return path

    @staticmethod
    def edit(path, action):
        tree = ET.parse(path); action(tree.getroot()); tree.write(path, encoding='utf-8', xml_declaration=True)

    def validate(self, host='Linux'):
        with patch('release_test_results.platform.system', return_value=host):
            return validate_java_results(self.root)

    def test_exact_eleven_linux_native_assumption_skips_are_recorded_as_not_executed(self):
        result = self.validate(); skipped = result['platform_skipped_tests']
        self.assertEqual(len(skipped), 11); self.assertEqual(result['reported_tests'], 17); self.assertEqual(result['executed_tests'], 6)
        self.assertEqual({(row['suite'], row['testcase']) for row in skipped}, {(suite, method) for suite, methods in NATIVE_METHODS.items() for method in methods})
        self.assertTrue(all(row['status'] == 'SKIPPED_PLATFORM_ASSUMPTION' and row['executed'] is False and row['exception_type'] == ABORT_TYPE for row in skipped))
        self.assertEqual(len(result['reports_sha256']), 4)

    def test_arbitrary_or_non_native_skip_cannot_impersonate_allowed_assumption(self):
        suite = next(iter(NATIVE_METHODS)); denied = next(iter(LINUX_REQUIRED_METHODS[suite]))
        for phase, name, method in (('test', 'synthetic.OtherTest', 'ordinary()'), ('test', suite, denied), ('integrationTest', 'synthetic.DatabaseIntegrationTest', 'realQueryFixture()')):
            with self.subTest(suite=name):
                original = (self.root / phase / ('TEST-' + name + '.xml')).read_bytes()
                path = self.report(phase, name, [(method, self.skip(name, method))])
                try:
                    with self.assertRaises(ValueError): self.validate()
                finally: path.write_bytes(original)

    def test_wrong_abort_type_message_or_stack_cannot_disguise_skip(self):
        path = next(iter(self.paths.values())); original = path.read_bytes()
        for change in ('type', 'message', 'stack', 'method_frame'):
            path.write_bytes(original)
            def tamper(root):
                node = next(node for node in root.iter('skipped'))
                if change == 'type': node.set('type', 'org.junit.jupiter.api.Disabled')
                elif change == 'message': node.set('message', 'disabled by operator')
                elif change == 'stack': node.text = ABORT_TYPE + ': ' + ABORT_MESSAGE + '\n'
                else: node.text = (node.text or '').replace('WindowsDpapiSyntheticVaultTest.', 'OtherTest.')
            self.edit(path, tamper)
            with self.subTest(change=change), self.assertRaises(ValueError): self.validate()
        path.write_bytes(original)

    def test_the_same_skips_on_windows_or_unknown_platform_are_rejected(self):
        for host in ('Windows', 'Darwin', ''):
            with self.subTest(host=host), self.assertRaises(ValueError): self.validate(host)

    def test_failure_or_error_blocks_release_even_with_forged_zero_summary(self):
        original = self.other.read_bytes()
        for outcome in ('failure', 'error'):
            self.other.write_bytes(original)
            self.edit(self.other, lambda root: ET.SubElement(root.find('testcase'), outcome))
            with self.subTest(outcome=outcome), self.assertRaises(ValueError): self.validate()
        self.other.write_bytes(original)

    def test_missing_native_suite_method_or_integration_results_are_rejected(self):
        path = next(iter(self.paths.values())); original = path.read_bytes(); path.unlink()
        with self.assertRaises(ValueError): self.validate()
        path.write_bytes(original)
        def drop_case(root):
            root.remove(root.find('testcase')); root.set('tests', str(int(root.get('tests')) - 1))
            root.set('skipped', str(len(list(root.iter('skipped')))))
        self.edit(path, drop_case)
        with self.assertRaises(ValueError): self.validate()
        path.write_bytes(original); self.integration.unlink()
        with self.assertRaises(ValueError): self.validate()

    def test_inconsistent_count_duplicate_case_and_changed_classname_are_rejected(self):
        original = self.other.read_bytes()
        for change in ('count', 'duplicate', 'classname'):
            self.other.write_bytes(original)
            def tamper(root):
                if change == 'count': root.set('skipped', '1')
                elif change == 'duplicate': root.append(ET.fromstring(ET.tostring(root.find('testcase')))); root.set('tests', '2')
                else: root.find('testcase').set('classname', 'different.Test')
            self.edit(self.other, tamper)
            with self.subTest(change=change), self.assertRaises(ValueError): self.validate()
        self.other.write_bytes(original)

    def test_required_linux_denial_and_boundary_cases_cannot_be_missing_or_skipped(self):
        for suite, mandatory in LINUX_REQUIRED_METHODS.items():
            path = self.paths[suite]; original = path.read_bytes()
            for method in mandatory:
                def remove(root):
                    for case in root.findall('testcase'):
                        if case.get('name') == method: root.remove(case)
                    root.set('tests', str(len(root.findall('testcase'))))
                self.edit(path, remove)
                with self.subTest(method=method, outcome='missing'), self.assertRaises(ValueError): self.validate()
                path.write_bytes(original)
                def skip_required(root):
                    case=next(case for case in root.findall('testcase') if case.get('name')==method)
                    value=self.skip(suite,method)
                    node=ET.SubElement(case,'skipped',{'type':value['type'],'message':value['message']});node.text=value['text']
                    root.set('skipped',str(len(list(root.iter('skipped')))))
                self.edit(path,skip_required)
                with self.subTest(method=method, outcome='skipped'), self.assertRaisesRegex(ValueError,'Unapproved Java test skip'): self.validate()
                path.write_bytes(original)


if __name__ == '__main__': unittest.main()
