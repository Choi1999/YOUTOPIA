"""Separate transport readiness from quarantinable source rows, without HTTP."""
from contextlib import redirect_stdout
import io
import json
import unittest
from unittest.mock import patch
import probe_review_service as p

class ProbeTests(unittest.TestCase):
    def run_page(self, rows):
        stamp=p.c.instant(p.c.now())
        class FakeClient:
            def __init__(self, **kwargs): pass
            def page(self, *args): return {'reviews':rows,'cursor':'next'},stamp,'unused'
        captured=io.StringIO()
        def normalize(row,*args):
            if row['invalid']:raise ValueError('INVALID_KOREAN_SOURCE_REVIEW')
        with patch.object(p.c,'SteamClient',FakeClient),patch.object(p.c,'normalize_review',normalize),patch('sys.argv',['probe']),redirect_stdout(captured):
            code=p.main()
        self.assertNotIn('private review text',captured.getvalue())
        return code,json.loads(captured.getvalue())

    def test_mixed_page_is_ready_but_invalid_source_remains_quarantined(self):
        code,result=self.run_page([{'invalid':False},{'invalid':True,'review':'private review text'}])
        self.assertEqual(code,0)
        self.assertEqual(result['status'],'SERVICE_PAGE_OK_WITH_QUARANTINE')
        self.assertEqual(result['invalidReasonCounts'],{'INVALID_KOREAN_SOURCE_REVIEW':1})

    def test_wholly_invalid_page_still_blocks_collection_start(self):
        code,result=self.run_page([{'invalid':True}])
        self.assertEqual(code,2)
        self.assertEqual(result['status'],'SOURCE_ROW_CONTRACT_FAILED')

    def test_valid_page_and_verified_empty_page_are_ready(self):
        for rows in ([{'invalid':False}],[]):
            code,result=self.run_page(rows)
            self.assertEqual(code,0)
            self.assertEqual(result['status'],'SERVICE_PAGE_OK')

if __name__=='__main__':unittest.main()
