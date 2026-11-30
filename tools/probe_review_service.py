"""One keyless Steam service page; print contract metadata only, never review text."""
import argparse
import json
import re
import sys
import uuid
import collect_steam_review_corpus as c

def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        data, fetched, _ = c.SteamClient(attempts=1,
            publication_since='2026-08-31T15:00:00Z', as_of='2026-10-07T15:00:00Z').page(578080, '*')
        fields = ('recommendationid','language','review','timestamp_created','timestamp_updated','voted_up')
        missing = {name: sum(name not in row for row in data['reviews']) for name in fields}
        invalid = 0
        for row in data['reviews']:
            try: c.normalize_review(row,578080,fetched,c.instant(c.now()),str(uuid.uuid4()),str(uuid.uuid4()))
            except (ValueError,TypeError,OverflowError): invalid += 1
        result = {'status':'SERVICE_PAGE_OK' if not invalid else 'SOURCE_ROW_CONTRACT_FAILED',
            'reviews':len(data['reviews']), 'invalidRows':invalid, 'missingFieldCounts':missing,
            'cursorPresent':bool(data.get('cursor')), 'apiKeyUsed':False,
            'filesWritten':False,'reviewTextPrinted':False}
        print(json.dumps(result,ensure_ascii=False));return 0 if not invalid else 2
    except Exception as e:
        code = str(e)
        print(json.dumps({'status':'ERROR','errorType':type(e).__name__,
            'errorCode':code if re.fullmatch('[A-Z][A-Z0-9_]{2,120}',code) else 'SERVICE_PROBE_FAILED'}))
        return 2

if __name__=='__main__':sys.exit(main())
