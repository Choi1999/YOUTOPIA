"""Narrow Java release gate: only named Windows-native assumptions may skip on Linux.

These cases remain NOT EXECUTED. No general allow-skip switch exists; the other
Linux denial/boundary methods in both suites must be present and successful.
"""
import hashlib
from pathlib import Path
import platform
import re
import xml.etree.ElementTree as ET

ABORT_TYPE = 'org.opentest4j.TestAbortedException'
ABORT_MESSAGE = 'Assumption failed: assumption is not true'
NATIVE_METHODS = {
    'com.youtopia.youtube.metadata.WindowsDpapiSyntheticVaultTest': frozenset({
        'directJavaDpapiRoundtripNeverOutputsPlaintextToCiphertextOrLeavesSecretInCallback()',
        'rotationUsesAtomicReplaceAndReopenWorksForCurrentUser()',
        'rejectsRealKeyShapedInputsWithoutReplacingExistingEncryptedData()',
        'corruptedCiphertextFailsClosedWithNoResponseOrProviderRequest()',
        'rejectsSymlinkVaultRootOrUnknownOutputDirectory()',
        'fileAclsNeverGrantExplicitAllowToOtherPrincipals()',
        'absentVaultNeverInventsSecretOrSilentlyFallsBack()',
    }),
    'com.youtopia.youtube.metadata.WindowsSyntheticEnrollmentSessionTest': frozenset({
        'enrollmentRotationDeletionAndSameUserReopenAreSyntheticOnly()',
        'oneTimeTicketCannotBeReplayedOrBorrowedByAnotherSession()',
        'realShapedKeyIsDeniedAndTicketConsumedBeforeAnyRotation()',
        'wrongOperationsNeverInventMissingVaultOrPermitNullPayload()',
    }),
}
LINUX_REQUIRED_METHODS = {
    'com.youtopia.youtube.metadata.WindowsDpapiSyntheticVaultTest': frozenset({
        'offWindowsOperatingSystemsCannotRunNativeCredentialStore()',
        'sourceClassIsNotAServiceControllerOrExportedCredentialReader()',
    }),
    'com.youtopia.youtube.metadata.WindowsSyntheticEnrollmentSessionTest': frozenset({
        'nonWindowsCannotCreateEnrollmentSession()',
        'coreIsNotSpringServiceOrGeneralCredentialInputSurface()',
    }),
}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _count(suite, name):
    value = suite.get(name)
    _require(isinstance(value, str) and re.fullmatch(r'0|[1-9][0-9]*', value), 'Java result count missing or invalid')
    return int(value)


def validate_java_results(results_root):
    root = Path(results_root); host = platform.system()
    skipped = []; reports = {}; found_native_suites = set(); seen_suites = set(); total = 0
    for phase in ('test', 'integrationTest'):
        directory = root / phase
        _require(directory.is_dir() and not directory.is_symlink(), 'Required Java test results missing')
        files = sorted(directory.glob('TEST-*.xml'))
        _require(bool(files), 'Required Java test results missing')
        for path in files:
            _require(path.is_file() and not path.is_symlink(), 'Java result must be a regular report')
            try:
                suite = ET.parse(path).getroot()
            except (ET.ParseError, OSError):
                raise ValueError('Malformed Java test report') from None
            name = suite.get('name')
            _require(suite.tag == 'testsuite' and isinstance(name, str) and name and name not in seen_suites,
                     'Java suite missing or duplicated')
            seen_suites.add(name)
            tests, failures, errors, count_skipped = [_count(suite, key) for key in ('tests', 'failures', 'errors', 'skipped')]
            cases = suite.findall('testcase')
            _require(tests > 0 and tests == len(cases), 'Java testcase count mismatch or missing cases')
            _require(failures == 0 and errors == 0 and not list(suite.iter('failure')) and not list(suite.iter('error')),
                     'Java test failure/error blocks release')
            actual_skips = [node for case in cases for node in case.findall('skipped')]
            _require(count_skipped == len(actual_skips) == len(list(suite.iter('skipped'))), 'Java skip summary mismatch')
            case_names = [case.get('name') for case in cases]
            _require(all(isinstance(value, str) and value for value in case_names) and len(case_names) == len(set(case_names))
                     and all(case.get('classname') == name for case in cases), 'Java testcase identity missing or duplicated')
            if name in NATIVE_METHODS:
                _require(phase == 'test' and path.name == 'TEST-' + name + '.xml', 'Native-suite report location changed')
                expected = NATIVE_METHODS[name] | LINUX_REQUIRED_METHODS[name]
                _require(set(case_names) == expected, 'Required native/denial Java methods missing or changed')
                found_native_suites.add(name)
            for case in cases:
                nodes = case.findall('skipped')
                _require(len(nodes) <= 1, 'Duplicated Java skip outcome')
                if not nodes:
                    continue
                method = case.get('name'); node = nodes[0]; text = node.text or ''
                _require(host == 'Linux' and phase == 'test' and method in NATIVE_METHODS.get(name, ()),
                         'Unapproved Java test skip blocks release')
                source_method = method[:-2]
                _require(node.get('type') == ABORT_TYPE and node.get('message') == ABORT_MESSAGE
                         and text.startswith(ABORT_TYPE + ': ' + ABORT_MESSAGE + '\n')
                         and '\tat org.junit.jupiter.api.Assumptions.assumeTrue(' in text
                         and '\tat ' + name + '.' + source_method + '(' in text,
                         'Only named Windows-native assumption aborts are allowed')
                skipped.append({'phase': phase, 'suite': name, 'testcase': method, 'platform': host,
                    'status': 'SKIPPED_PLATFORM_ASSUMPTION', 'executed': False, 'exception_type': ABORT_TYPE,
                    'reason': 'Windows-native synthetic DPAPI/enrollment check is not executed on Linux.'})
            reports[phase + '/' + path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
            total += tests
    _require(found_native_suites == set(NATIVE_METHODS), 'Required native-suite Java reports missing')
    return {'schema': 'youtopia-java-release-test-results-v1', 'platform': host,
            'reported_tests': total, 'executed_tests': total - len(skipped),
            'platform_skipped_tests': sorted(skipped, key=lambda row: (row['suite'], row['testcase'])),
            'reports_sha256': reports}
