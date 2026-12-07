"""Synthetic domain proposals and mocked ACME commands; no network or issuance."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('domain_https_renderer', ROOT / 'render-domain-https.py')
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)
spec = importlib.util.spec_from_file_location('domain_ip_renderer', ROOT / 'render-ip-https.py')
ip_renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ip_renderer)
spec = importlib.util.spec_from_file_location('domain_nginx_parser', ROOT.parent.parent / 'tools/nginx_insight_update.py')
nginx = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = nginx
spec.loader.exec_module(nginx)


class DomainProposalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='youtopia-domain-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def test_separate_domain_vhost_keeps_ip_files_and_same_origin_contract(self):
        old = {p: p.read_bytes() for p in (ROOT / 'render-ip-https.py', ROOT / 'certbot-ip.sh',
                                          ROOT / 'youtopia-acme-renew.timer')}
        output = self.base / 'proposal'
        result = renderer.render('App.Example.COM', output)
        self.assertEqual(result['domain'], 'app.example.com')
        https = (output / '02-domain-https.conf').read_text()
        challenge = (output / '01-domain-challenge-only.conf').read_text()
        self.assertIn('server_name app.example.com;', https)
        self.assertIn('/live/youtopia-domain/fullchain.pem;', https)
        self.assertIn('/live/youtopia-domain/privkey.pem;', https)
        self.assertNotIn('default_server', https)
        self.assertNotIn('CF-Connecting-IP', https)
        self.assertIn('proxy_set_header Host $host;', https)
        self.assertIn('proxy_set_header X-Forwarded-Host $host;', https)
        self.assertIn('proxy_set_header X-Forwarded-Proto https;', https)
        self.assertIn('proxy_set_header X-Forwarded-For $remote_addr;', https)
        self.assertIn('Cache-Control no-store', https)
        self.assertIn('location / { return 404; }', challenge)
        self.assertNotIn('proxy_pass', challenge)
        self.assertEqual(output.stat().st_mode & 0o777, 0o700)
        self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in output.iterdir()))
        for path, raw in old.items():
            self.assertEqual(path.read_bytes(), raw)

    def test_ascii_idna_subdomain_and_bad_domain_rejection(self):
        self.assertEqual(renderer.domain_name('xn--bcher-kva.example'), 'xn--bcher-kva.example')
        invalid = ['localhost', '127.0.0.1', '2001:db8::1', '*.example.com', 'https://example.com',
            'example.com/path', 'example.com:443', 'example.com;return 200', 'example.com\n',
            'bücher.example', 'a_.example', '-a.example', 'a-.example', 'example.com.',
            'a..example', 'a' * 64 + '.example', '.'.join(['a' * 63] * 5)]
        for index, value in enumerate(invalid):
            out = self.base / str(index)
            with self.subTest(value=value), self.assertRaises(ValueError):
                renderer.render(value, out)
            self.assertFalse(out.exists())

    def test_only_two_answer_routes_have_extended_timeout_for_ip_and_domain(self):
        cases = [('211.188.50.108', '02-https-after-acceptance.conf', ip_renderer),
                 ('app.example.com', '02-domain-https.conf', renderer)]
        routes = {'/api/v1/review-insights/chat/answers', '/api/v1/market-insights/chat/answers'}
        for index, (host, filename, generator) in enumerate(cases):
            with self.subTest(host=host):
                out = self.base / str(index)
                generator.render(host, out)
                text = (out / filename).read_text()
                server = nginx.target_server(text, host)
                common = nginx.api_location(server)
                self.assertEqual([nginx.values(item) for item in nginx.directives(common, 'proxy_read_timeout')],
                                 [['proxy_read_timeout', '15s']])
                self.assertEqual(nginx.directives(common, 'proxy_next_upstream'), [])
                exact = [node for node in server.children if nginx.values(node)[:2] == ['location', '=']
                         and nginx.values(node)[2].startswith('/api/')]
                self.assertEqual({nginx.values(node)[2] for node in exact}, routes)
                self.assertEqual(len(exact), 2)
                expected = []
                for item in common.children:
                    values = nginx.values(item)
                    if values[0] == 'proxy_read_timeout':
                        expected.extend([['proxy_read_timeout', '40s'], ['proxy_next_upstream', 'off']])
                    else:
                        expected.append(values)
                for node in exact:
                    self.assertEqual([nginx.values(child) for child in node.children], expected)
                self.assertEqual(text.count('proxy_read_timeout 40s;'), 2)

    def test_cidr_trust_is_limited_to_the_new_https_vhost(self):
        source = self.base / 'cidrs.json'
        networks = ['173.245.48.0/20', '104.16.0.0/13', '2400:cb00::/32', '2a06:98c0::/29']
        source.write_text(json.dumps(networks))
        out = self.base / 'proposal'
        result = renderer.render('app.example.com', out, source)
        http, https = (out / '02-domain-https.conf').read_text().split('server {')[1:]
        self.assertNotIn('set_real_ip_from', http)
        for network in networks:
            self.assertIn('set_real_ip_from ' + network + ';', https)
        self.assertEqual(https.count('real_ip_header CF-Connecting-IP;'), 1)
        self.assertFalse(result['cidrOwnershipVerified'])

    def test_unknown_broad_private_noncanonical_or_duplicate_cidr_is_refused(self):
        source = self.base / 'cidrs.json'
        invalid = [[], {}, ['0.0.0.0/0'], ['10.0.0.0/24'], ['127.0.0.1/32'],
            ['169.254.0.0/16'], ['224.0.0.0/24'], ['203.0.113.0/24'], ['104.16.1.1/13'],
            ['104.16.0.0/12'], ['2400::/16'], ['2400:CB00::/32'],
            ['173.245.48.0/20'] * 2, ['173.245.48.0/20'] * 129]
        for index, values in enumerate(invalid):
            source.write_text(json.dumps(values))
            out = self.base / str(index)
            with self.subTest(values=values), self.assertRaises(ValueError):
                renderer.render('app.example.com', out, source)
            self.assertFalse(out.exists())

    def test_existing_output_and_symlinks_are_not_followed_or_overwritten(self):
        out = self.base / 'proposal'; out.mkdir()
        sentinel = out / 'retain'; sentinel.write_text('retain')
        with self.assertRaises(ValueError):
            renderer.render('app.example.com', out)
        self.assertEqual(sentinel.read_text(), 'retain')
        source = self.base / 'cidrs.json'; source.write_text('["173.245.48.0/20"]')
        link = self.base / 'link.json'; link.symlink_to(source)
        with self.assertRaises(ValueError):
            renderer.render('app.example.com', self.base / 'new', link)

    def test_invalid_cli_cidr_values_are_not_printed(self):
        source = self.base / 'cidrs.json'; source.write_text('["SYNTHETIC_UNEXPECTED_CIDR_VALUE"]')
        result = subprocess.run([sys.executable, str(ROOT / 'render-domain-https.py'),
            '--domain', 'app.example.com', '--output', str(self.base / 'proposal'),
            '--cloudflare-cidrs', str(source)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DOMAIN_PROPOSAL_FAILED', result.stderr)
        self.assertNotIn('SYNTHETIC_UNEXPECTED_CIDR_VALUE', result.stderr)


MOCK = '''import json,os,sys
from pathlib import Path
name=Path(sys.argv[0]).name
args=sys.argv[1:]
with Path(os.environ['MOCK_LOG']).open('a') as out:
 out.write(json.dumps([name,args])+'\\n')
if name=='docker' and 'run' in args:
 if os.environ.get('MOCK_CHANGE')=='1':
  p=Path(os.environ['MOCK_CERT']);p.parent.mkdir(parents=True,exist_ok=True);p.write_text('synthetic-updated-cert')
elif name=='openssl' and os.environ.get('MOCK_EXPIRED')=='1':sys.exit(1)
elif name=='systemctl' and args[0]=='is-active':sys.exit(0 if os.environ.get('MOCK_ACTIVE')=='1' else 3)
elif name=='nginx' and os.environ.get('MOCK_NGINX_FAIL')=='1':sys.exit(1)
'''


class DomainAcmeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='youtopia-domain-acme-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        mappings = {'/etc/youtopia-acme': self.base / 'settings',
            '/etc/letsencrypt': self.base / 'certs',
            '/var/lib/youtopia-acme-client': self.base / 'work',
            '/var/log/youtopia-acme': self.base / 'logs',
            '/var/lib/youtopia-acme': self.base / 'webroot'}
        for path in mappings.values():
            path.mkdir(mode=0o700)
        settings = mappings['/etc/youtopia-acme']
        (settings / 'domain').mkdir(mode=0o700)
        for name, text in [('domain/domain', 'app.example.com\n'), ('domain/account', 'a' * 32 + '\n'),
                           ('certbot-image.txt', 'certbot/certbot:v5.9.0@sha256:' + 'b' * 64 + '\n')]:
            path = settings / name; path.write_text(text); path.chmod(0o600)
        self.cert = mappings['/etc/letsencrypt'] / 'live/youtopia-domain/cert.pem'
        self.cert.parent.mkdir(parents=True); self.cert.write_text('synthetic-old-cert')
        self.ip_cert = mappings['/etc/letsencrypt'] / 'live/youtopia-ip/cert.pem'
        self.ip_cert.parent.mkdir(parents=True); self.ip_cert.write_text('retain-ip-cert')
        script = (ROOT / 'certbot-domain.sh').read_text()
        for old, new in mappings.items():
            script = script.replace(old, str(new))
        script = script.replace('$EUID == 0', '1 == 1')
        script = script.replace('$(stat -c %u "$path") == 0',
                                '$(stat -c %u "$path") == ' + str(os.geteuid()))
        self.script = self.base / 'fixture.sh'; self.script.write_text(script)
        commands = self.base / 'commands'; commands.mkdir()
        for name in ('docker', 'openssl', 'systemctl', 'nginx'):
            path = commands / name; path.write_text('#!' + sys.executable + '\n' + MOCK); path.chmod(0o700)
        self.log = self.base / 'calls.jsonl'
        self.env = {'PATH': str(commands) + ':/usr/bin:/bin', 'MOCK_LOG': str(self.log),
                    'MOCK_CERT': str(self.cert), 'MOCK_ACTIVE': '1', 'MOCK_CHANGE': '1'}

    def run_mode(self, mode):
        return subprocess.run(['bash', str(self.script), mode], env=self.env,
                              capture_output=True, text=True, timeout=10)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_script_syntax_and_resource_limits_and_domain_unit_are_explicit(self):
        result = subprocess.run(['bash', '-n', str(ROOT / 'certbot-domain.sh')], capture_output=True)
        self.assertEqual(result.returncode, 0)
        text = (ROOT / 'certbot-domain.sh').read_text()
        for flag in ('--pull=never', '--read-only', '--cap-drop ALL', '--memory 512m',
                     '--cpus 0.5', '--pids-limit 128', '--account "$account"', '-checkhost "$domain"'):
            self.assertIn(flag, text)
        self.assertNotIn('--ip-address', text)
        self.assertNotIn('--email', text)
        self.assertNotIn('systemctl restart', text)
        self.assertIn('/domain/certbot-domain.sh renew', (ROOT / 'youtopia-domain-renew.service').read_text())
        self.assertNotIn('youtopia-acme-renew.service', (ROOT / 'youtopia-domain-renew.timer').read_text())

    def test_changed_valid_renewal_checks_nginx_before_reload_and_keeps_ip(self):
        result = self.run_mode('renew'); self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        nginx = calls.index(['nginx', ['-t']])
        reload = calls.index(['systemctl', ['reload', 'nginx.service']])
        self.assertLess(nginx, reload)
        self.assertEqual(self.ip_cert.read_text(), 'retain-ip-cert')

    def test_unchanged_or_inactive_nginx_is_not_reloaded_or_started(self):
        self.env['MOCK_CHANGE'] = '0'
        self.assertEqual(self.run_mode('renew').returncode, 0)
        self.assertFalse(any(name == 'systemctl' for name, _ in self.calls()))
        self.log.unlink(); self.env.update(MOCK_CHANGE='1', MOCK_ACTIVE='0')
        self.assertEqual(self.run_mode('renew').returncode, 0)
        self.assertNotIn(['systemctl', ['reload', 'nginx.service']], self.calls())
        self.assertNotIn(['nginx', ['-t']], self.calls())

    def test_failed_certificate_or_nginx_check_does_not_reload(self):
        self.env['MOCK_EXPIRED'] = '1'
        self.assertNotEqual(self.run_mode('renew').returncode, 0)
        self.assertNotIn(['systemctl', ['reload', 'nginx.service']], self.calls())
        self.log.unlink(); self.env.pop('MOCK_EXPIRED')
        self.env['MOCK_NGINX_FAIL'] = '1'; self.cert.write_text('synthetic-old-cert')
        self.assertNotEqual(self.run_mode('renew').returncode, 0)
        self.assertNotIn(['systemctl', ['reload', 'nginx.service']], self.calls())

    def test_check_has_no_docker_or_service_action(self):
        self.assertEqual(self.run_mode('check').returncode, 0)
        self.assertTrue(all(name == 'openssl' for name, _ in self.calls()))

    def test_issue_requires_a_new_domain_lineage_and_uses_existing_account(self):
        self.assertNotEqual(self.run_mode('issue').returncode, 0)
        self.assertFalse(any(name == 'docker' and 'run' in args for name, args in self.calls()))
        self.log.unlink(); shutil.rmtree(self.cert.parent)
        result = self.run_mode('issue'); self.assertEqual(result.returncode, 0, result.stderr)
        runs = [args for name, args in self.calls() if name == 'docker' and 'run' in args]
        self.assertEqual(len(runs), 1)
        self.assertIn('youtopia-domain', runs[0]); self.assertIn('app.example.com', runs[0])
        self.assertIn('a' * 32, runs[0]); self.assertIn('--non-interactive', runs[0])
        self.assertFalse(any(name == 'systemctl' for name, _ in self.calls()))
        self.assertEqual(self.ip_cert.read_text(), 'retain-ip-cert')

    def test_initial_issue_refuses_a_dangling_lineage_without_replacing_it(self):
        lineage = self.cert.parent
        shutil.rmtree(lineage)
        lineage.symlink_to(self.base / 'missing-lineage')
        self.assertNotEqual(self.run_mode('issue').returncode, 0)
        self.assertTrue(lineage.is_symlink())
        self.assertFalse(any(name == 'docker' and 'run' in args for name, args in self.calls()))


if __name__ == '__main__':
    unittest.main()
