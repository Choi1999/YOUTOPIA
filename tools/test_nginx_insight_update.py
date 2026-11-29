import copy
import hashlib
from pathlib import Path
import tempfile
import unittest
import nginx_insight_update as tool

SITE='''# synthetic only; braces in comments { } do not change parsing
server { listen 80; server_name 211.188.50.108; location / { return 308 https://211.188.50.108$request_uri; } }
server {
    listen 443 ssl;
    server_name 211.188.50.108;
    ssl_certificate /synthetic/fullchain.pem;
    ssl_certificate_key /synthetic/privkey.pem;
    root /opt/youtopia-app/current/frontend;
    location /api/ {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Synthetic "quoted { braces }; # literal";
        proxy_connect_timeout 3s;
        proxy_read_timeout 15s;
        proxy_no_cache 1;
        add_header Cache-Control no-store always;
    }
    location / { try_files $uri $uri/ /index.html; }
}
'''


class NginxInsightProposalTest(unittest.TestCase):
    def test_proposal_changes_only_new_exact_route_and_preserves_all_original_bytes(self):
        proposed,meta=tool.proposal_text(SITE)
        node=next(node for node in tool.target_server(proposed,tool.SERVER).children if tool.values(node)==['location','=',tool.ROUTE])
        # Removing the sole insertion recovers every original byte, including TLS/comments/old timeouts.
        insertion='\n    '+proposed[node.start:node.end]
        self.assertEqual(proposed.replace(insertion,'',1),SITE)
        self.assertIn('proxy_read_timeout 15s;',proposed);self.assertIn('proxy_read_timeout 40s;',proposed)
        self.assertIn('proxy_next_upstream off;',proposed);self.assertFalse(meta['common_api_block_changed'])
        raw=proposed[node.start:node.end]
        for line in ('proxy_pass http://127.0.0.1:8080;','proxy_set_header X-Forwarded-Host $host;','proxy_no_cache 1;','add_header Cache-Control no-store always;','proxy_set_header X-Synthetic "quoted { braces }; # literal";'):
            self.assertIn(line,raw)
    def test_existing_retry_settings_are_replaced_only_in_copy_and_repeated_route_is_blocked(self):
        source=SITE.replace('proxy_no_cache 1;','proxy_next_upstream error timeout;\n        proxy_no_cache 1;')
        proposed,_=tool.proposal_text(source)
        self.assertEqual(proposed.count('proxy_next_upstream error timeout;'),1)
        self.assertEqual(proposed.count('proxy_next_upstream off;'),1)
        with self.assertRaisesRegex(ValueError,'ALREADY_EXISTS'):tool.proposal_text(proposed)
    def test_discovery_returns_selected_filename_not_other_sites_or_config_contents(self):
        other=SITE.replace('211.188.50.108','example.invalid').replace('/opt/youtopia-app/current/frontend','/srv/other')
        dump='# configuration file /etc/nginx/nginx.conf:\nhttp { include /etc/nginx/sites-enabled/*; }\n\n# configuration file /etc/nginx/sites-enabled/other:\n'+other+'\n# configuration file /etc/nginx/sites-enabled/youtopia-ip.conf:\n'+SITE
        found=tool.discover_dump(dump)
        self.assertEqual(found['configuration_file'],'/etc/nginx/sites-enabled/youtopia-ip.conf')
        self.assertNotIn('X-Synthetic',str(found));self.assertFalse(found['source_changed'])
        with self.assertRaises(ValueError):tool.discover_dump(dump+'\n# configuration file /etc/nginx/sites-enabled/duplicate:\n'+SITE)
    def test_unsupported_upstream_includes_nested_logic_or_ambiguous_server_fail_closed(self):
        for source in (SITE.replace('http://127.0.0.1:8080;','http://127.0.0.1:8080/;'),
            SITE.replace('proxy_no_cache 1;','include /synthetic/proxy.conf;\n        proxy_no_cache 1;'),
            SITE.replace('proxy_no_cache 1;','if ($x) { return 403; }\n        proxy_no_cache 1;'),SITE+SITE,
            SITE.replace('proxy_read_timeout 15s;','proxy_read_timeout 60s;'),
            SITE.replace('    location /api/ {','    include /synthetic/server.conf;\n    location /api/ {'),
            SITE.replace('    location / { try_files','    location ~ /api/ { return 403; }\n    location / { try_files'),
            SITE.replace('    location / { try_files','    location /api/v1/ { return 403; }\n    location / { try_files')):
            with self.subTest(source=source[:25]),self.assertRaises(ValueError):tool.proposal_text(source)
    def test_plan_requires_fresh_hash_new_private_output_and_never_writes_original(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'site.conf';source.write_text(SITE);original=source.read_bytes();out=root/'plan'
            report=tool.plan(source,hashlib.sha256(original).hexdigest(),out)
            self.assertEqual(source.read_bytes(),original);self.assertFalse(report['reload_performed']);self.assertFalse(report['nginx_syntax_check_performed'])
            self.assertEqual((out/'nginx-site.proposed.conf').stat().st_mode&0o777,0o600);self.assertEqual(out.stat().st_mode&0o777,0o700)
            with self.assertRaises(ValueError):tool.plan(source,'0'*64,root/'wrong-hash')
            self.assertFalse((root/'wrong-hash').exists())
            with self.assertRaises(ValueError):tool.plan(source,hashlib.sha256(original).hexdigest(),out)
    def test_missing_headers_cache_or_bad_syntax_are_not_silently_repaired(self):
        for text in (SITE.replace('proxy_set_header X-Forwarded-Host $host;',''),SITE.replace('proxy_no_cache 1;',''),SITE[:-3]):
            with self.assertRaises(ValueError):tool.proposal_text(text)


if __name__=='__main__':unittest.main()
