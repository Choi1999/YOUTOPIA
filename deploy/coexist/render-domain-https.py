#!/usr/bin/env python3
"""Render a separate domain ingress proposal; no DNS, issuance or reload."""
import argparse
import hashlib
import ipaddress
import json
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parent
CERTIFICATE = '/etc/letsencrypt/live/youtopia-domain/fullchain.pem'
PRIVATE_KEY = '/etc/letsencrypt/live/youtopia-domain/privkey.pem'


def require(condition, code):
    if not condition:
        raise ValueError(code)


def domain_name(value):
    require(isinstance(value, str) and value.isascii() and 3 <= len(value) <= 253,
            'ASCII_FQDN_REQUIRED')
    value = value.lower()
    labels = value.split('.')
    require(len(labels) >= 2 and not labels[-1].isdigit() and all(
        re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels),
        'ASCII_FQDN_REQUIRED')
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return value
    raise ValueError('DOMAIN_NOT_IP_REQUIRED')


def cloudflare_networks(path):
    path = Path(path).absolute()
    require(path.is_file() and not path.is_symlink()
            and not any(p.is_symlink() for p in path.parents)
            and path.stat().st_size <= 65536, 'BOUNDED_CIDR_JSON_FILE_REQUIRED')
    values = json.loads(path.read_text(encoding='utf-8'))
    require(isinstance(values, list) and 1 <= len(values) <= 128,
            'EXPLICIT_CIDR_LIST_REQUIRED')
    result = []
    for value in values:
        require(isinstance(value, str), 'CANONICAL_PUBLIC_CIDR_REQUIRED')
        try:
            network = ipaddress.ip_network(value, strict=True)
        except ValueError:
            raise ValueError('CANONICAL_PUBLIC_CIDR_REQUIRED') from None
        require(str(network) == value and network.is_global and not network.is_multicast
                and not network.network_address.is_reserved and not network.broadcast_address.is_reserved
                and network.network_address.is_global and network.broadcast_address.is_global
                and network.prefixlen >= (13 if network.version == 4 else 29),
                'CANONICAL_BOUNDED_PUBLIC_CIDR_REQUIRED')
        require(value not in result, 'DUPLICATE_CIDR_REJECTED')
        result.append(value)
    return result


def render(domain, output, cidrs=None):
    domain = domain_name(domain)
    networks = cloudflare_networks(cidrs) if cidrs is not None else []
    output = Path(output).absolute()
    require(output.parent.is_dir() and not output.exists() and not output.is_symlink()
            and not any(p.is_symlink() for p in output.parents), 'NEW_REVIEW_DIRECTORY_REQUIRED')
    files = {}
    for template, target in (('nginx-acme.conf.template', '01-domain-challenge-only.conf'),
                             ('nginx.conf.template', '02-domain-https.conf')):
        text = (SOURCE / template).read_text().replace('__DOMAIN__', domain)
        text = text.replace('__CERTIFICATE_PATH__', CERTIFICATE).replace('__PRIVATE_KEY_PATH__', PRIVATE_KEY)
        require('default_server' not in text and '__' not in text, 'SEPARATE_DOMAIN_VHOST_REQUIRED')
        if networks and target == '02-domain-https.conf':
            marker = '    ssl_protocols TLSv1.2 TLSv1.3;'
            require(text.count(marker) == 1, 'REVIEWED_TLS_TEMPLATE_REQUIRED')
            trust = '\n'.join('    set_real_ip_from ' + network + ';' for network in networks)
            text = text.replace(marker, marker + '\n' + trust
                + '\n    real_ip_header CF-Connecting-IP;\n    real_ip_recursive on;', 1)
        files[target] = text.encode()
    files['domain'] = (domain + '\n').encode()
    report = {'schema': 'youtopia.domain-ingress-proposal.v1', 'domain': domain,
              'cloudflareCidrs': networks, 'cidrOwnershipVerified': False,
              'existingIpConfigurationModified': False, 'operatingActionsExecuted': False,
              'files': {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}}
    files['render-report.json'] = (json.dumps(report, indent=2) + '\n').encode()
    output.mkdir(mode=0o700)
    for name, raw in files.items():
        path = output / name
        with path.open('xb') as stream:
            stream.write(raw)
        path.chmod(0o600)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--domain', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cloudflare-cidrs', type=Path,
                        help='JSON list from independently verified official Cloudflare IP sources')
    args = parser.parse_args()
    try:
        render(args.domain, args.output, args.cloudflare_cidrs)
    except (ValueError, OSError, UnicodeError):
        raise SystemExit('DOMAIN_PROPOSAL_FAILED; verify the domain, public CIDR list and new output path') from None
    print('DOMAIN_REVIEW_FILES_ONLY; DNS, certificate and live ingress remain unverified')
