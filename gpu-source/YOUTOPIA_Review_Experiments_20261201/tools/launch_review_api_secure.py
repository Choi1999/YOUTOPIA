"""Prompt privately in an SSH terminal; pass keys only to the API child process.

No credential files, shell history entries, command-line secrets or API requests
are created by this helper. --run delegates the explicit live execution to the
separately verified launcher; without it only offline checks are requested.
"""
import argparse
import getpass
import os
from pathlib import Path
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', help='start the configured paid API comparison')
    args = parser.parse_args(argv)
    launcher = Path(__file__).resolve().with_name('start_review_api_validation.sh')
    if launcher.is_symlink() or not launcher.is_file():
        print('같은 폴더의 API 실행기를 찾을 수 없습니다.', file=sys.stderr)
        return 2
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        print('키 입력이 숨겨지는 대화형 SSH 터미널에서 실행해주세요.', file=sys.stderr)
        return 2
    environment = dict(os.environ)
    try:
        for variable, label in (('OPENAI_API_KEY', 'OpenAI API 키'), ('GEMINI_API_KEY', 'Gemini API 키')):
            value = environment.get(variable, '').strip()
            if not value:
                value = getpass.getpass(label + ' (입력 내용 숨김): ').strip()
            if not value or '\n' in value or '\r' in value or '\x00' in value:
                print('API 키 입력이 비어 있거나 형식이 올바르지 않습니다.', file=sys.stderr)
                return 2
            environment[variable] = value
    except (EOFError, KeyboardInterrupt):
        print('\n키 입력을 취소했습니다.', file=sys.stderr)
        return 130
    environment['CUDA_VISIBLE_DEVICES'] = ''
    environment['OMP_NUM_THREADS'] = '1'
    environment['OPENBLAS_NUM_THREADS'] = '1'
    os.execve('/bin/bash', ['/bin/bash', str(launcher), 'run' if args.run else 'check'], environment)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
