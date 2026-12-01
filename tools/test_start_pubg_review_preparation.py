"""Orchestration regression: partial export is data, failed verification is not."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

class LauncherTests(unittest.TestCase):
    def test_partial_export_reaches_statistics_only_after_successful_corpus_check(self):
        original=Path(__file__).with_name('start_pubg_review_preparation.sh').read_text()
        for export_rc,check_rc,expected_calls in ((0,0,5),(2,0,5),(2,2,3)):
            with self.subTest(export_rc=export_rc,check_rc=check_rc),tempfile.TemporaryDirectory() as raw:
                root=Path(raw);data=root/'data';data.mkdir();launch=data/'launch';launch.mkdir()
                tools=root/'tools';tools.mkdir();calls=root/'calls';fake=root/'python-mock'
                fake.write_text('''#!/usr/bin/python3
import os,sys
from pathlib import Path
with open(os.environ['PUBG_TEST_CALLS'],'a') as f:f.write(' '.join(sys.argv[1:])+'\\n')
name=Path(sys.argv[2]).name
if name=='collect_steam_review_corpus.py':
    stage=sys.argv[sys.argv.index('--stage')+1]
    sys.exit(2 if stage=='collect' else int(os.environ['PUBG_TEST_EXPORT_RC']))
if name=='prepare_review_file_job.py':sys.exit(int(os.environ['PUBG_TEST_CHECK_RC']))
''');fake.chmod(0o700)
                hostname=tools/'hostname';hostname.write_text('#!/bin/sh\nprintf "youtopia-main\\n"\n');hostname.chmod(0o700)
                script=tools/'start_pubg_review_preparation.sh'
                script.write_text(original.replace('ROOT=/srv/youtopia-data/pubg-review-issue-v2-20261201','ROOT='+str(data))
                    .replace('PYTHON=/usr/bin/python3','PYTHON='+str(fake)))
                env=dict(os.environ,PATH=str(tools)+':'+os.environ['PATH'],PUBG_TEST_CALLS=str(calls),
                         PUBG_TEST_EXPORT_RC=str(export_rc),PUBG_TEST_CHECK_RC=str(check_rc))
                result=subprocess.run(['bash',str(script),'_collect',str(launch),'no'],env=env,capture_output=True,text=True)
                self.assertEqual(result.returncode,2,result.stderr)
                self.assertEqual((launch/'exit-code').read_text().strip(),'2')
                commands=calls.read_text().splitlines()
                self.assertEqual(len(commands),expected_calls)
                self.assertEqual(sum('summarize_review_issue_activity.py' in line for line in commands),2 if check_rc==0 else 0)

if __name__=='__main__':unittest.main()
