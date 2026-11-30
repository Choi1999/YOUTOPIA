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
    def test_proposal_adds_both_exact_answers_routes_and_preserves_all_original_bytes(self):
        proposed,meta=tool.proposal_text(SITE)
        nodes=[next(node for node in tool.target_server(proposed,tool.SERVER).children if tool.values(node)==['location','=',route]) for route in tool.ROUTES]
        # Removing the two contiguous insertions recovers every original byte.
        insertion=''.join('\n    '+proposed[node.start:node.end] for node in nodes)
        self.assertEqual(proposed.replace(insertion,'',1),SITE)
        self.assertEqual(proposed.count('proxy_read_timeout 15s;'),1);self.assertEqual(proposed.count('proxy_read_timeout 40s;'),2)
        self.assertEqual(proposed.count('proxy_next_upstream off;'),2);self.assertFalse(meta['common_api_block_changed'])
        self.assertEqual(meta['added_routes'],list(tool.ROUTES));self.assertEqual(meta['preserved_existing_routes'],[])
        for node in nodes:
            raw=proposed[node.start:node.end]
            for line in ('proxy_pass http://127.0.0.1:8080;','proxy_set_header X-Forwarded-Host $host;','proxy_no_cache 1;','add_header Cache-Control no-store always;','proxy_set_header X-Synthetic "quoted { braces }; # literal";'):
                self.assertIn(line,raw)
    def test_existing_retry_settings_are_replaced_only_in_copy_and_repeated_route_is_blocked(self):
        source=SITE.replace('proxy_no_cache 1;','proxy_next_upstream error timeout;\n        proxy_no_cache 1;')
        proposed,_=tool.proposal_text(source)
        self.assertEqual(proposed.count('proxy_next_upstream error timeout;'),1)
        self.assertEqual(proposed.count('proxy_next_upstream off;'),2)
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
    def test_one_existing_exact_route_is_preserved_and_only_missing_route_is_added(self):
        both,_=tool.proposal_text(SITE)
        for preserved,added in ((tool.ROUTE,tool.MARKET_ROUTE),(tool.MARKET_ROUTE,tool.ROUTE)):
            with self.subTest(preserved=preserved):
                removed=next(node for node in tool.target_server(both,tool.SERVER).children if tool.values(node)==['location','=',added])
                one_route=both.replace('\n    '+both[removed.start:removed.end],'',1)
                old=next(node for node in tool.target_server(one_route,tool.SERVER).children if tool.values(node)==['location','=',preserved])
                old_bytes=one_route[old.start:old.end]
                proposed,meta=tool.proposal_text(one_route)
                added_node=next(node for node in tool.target_server(proposed,tool.SERVER).children if tool.values(node)==['location','=',added])
                self.assertEqual(proposed.replace('\n    '+proposed[added_node.start:added_node.end],'',1),one_route)
                self.assertEqual(meta['added_routes'],[added]);self.assertEqual(meta['preserved_existing_routes'],[preserved])
                self.assertEqual(meta['route'],added)
                existing_node=next(node for node in tool.target_server(proposed,tool.SERVER).children if tool.values(node)==['location','=',preserved])
                self.assertEqual(proposed[existing_node.start:existing_node.end],old_bytes)
    def test_duplicate_existing_exact_route_is_not_silently_accepted(self):
        both,_=tool.proposal_text(SITE);server=tool.target_server(both,tool.SERVER)
        node=next(node for node in server.children if tool.values(node)==['location','=',tool.ROUTE])
        duplicate=both[:server.body_end]+'\n    '+both[node.start:node.end]+'\n'+both[server.body_end:]
        with self.assertRaisesRegex(ValueError,'DUPLICATE_EXACT_INSIGHT_ROUTE'):tool.proposal_text(duplicate)
    def test_market_prefix_and_unsafe_existing_exact_answer_routes_are_blocked(self):
        both,_=tool.proposal_text(SITE)
        market=next(node for node in tool.target_server(both,tool.SERVER).children if tool.values(node)==['location','=',tool.MARKET_ROUTE])
        review_only=both.replace('\n    '+both[market.start:market.end],'',1)
        for source in (
            SITE.replace('    location / { try_files','    location ^~ /api/v1/market-insights/ { return 403; }\n    location / { try_files'),
            review_only.replace('proxy_read_timeout 40s;','proxy_read_timeout 15s;'),
            review_only.replace('proxy_next_upstream off;','proxy_next_upstream error timeout;'),
            review_only.replace('proxy_next_upstream off;','include /synthetic/review.conf;\n        proxy_next_upstream off;'),
        ):
            with self.subTest(source=source[-100:]),self.assertRaises(ValueError):tool.proposal_text(source)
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
