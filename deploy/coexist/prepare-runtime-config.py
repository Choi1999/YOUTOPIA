#!/usr/bin/env python3
"""Offline structural validation and systemd EnvironmentFile encoding; no DB/network.
This does not establish control independence, fence state, or operator acceptance.
"""
import base64
import json
import os
from pathlib import Path
import re
import stat
import sys
from control_contract import validate_connection

OPTIONAL_INSIGHTS_DEFAULTS = {'YOUTOPIA_INSIGHTS_STORAGE':'file', 'YOUTOPIA_INSIGHTS_DIRECTORY':'', 'YOUTOPIA_INSIGHT_CHAT_ENABLED':'false',
                              'YOUTOPIA_INSIGHT_CHAT_MODEL':'gpt-6-luna',
                              'YOUTOPIA_REVIEW_ACTIVITY_ENABLED':'false',
                              'YOUTOPIA_EDA_ENABLED':'false','YOUTOPIA_EDA_CHAT_ENABLED':'false',
                              'YOUTOPIA_EDA_CHAT_MODEL':'gpt-6-luna'}

ROLES = {'DATA':'ytp_app_data_ro', 'MEMBER':'ytp_app_member', 'ADMIN':'ytp_app_admin_auth',
         'AUDIT':'ytp_app_audit', 'EVENT':'ytp_app_event', 'DIRECTORY':'ytp_app_directory',
         'REPORT':'ytp_app_report'}

def require(condition, message):
    if not condition:
        raise ValueError(message)

def validate(config, expected_keys):
    require(isinstance(config, dict), 'Configuration object required')
    # Older inputs predate only these optional source/feature fields. Missing old
    # required settings and unknown additions still fail the reviewed key set.
    for key, value in OPTIONAL_INSIGHTS_DEFAULTS.items():
        config.setdefault(key, value)
    require(set(config) == set(expected_keys) | set(OPTIONAL_INSIGHTS_DEFAULTS), 'Variable-name set must match reviewed source template and optional defaults')
    for key, value in config.items():
        require(re.fullmatch(r'YOUTOPIA_[A-Z_]+', key) and isinstance(value, str), 'Only named string values are accepted')
        require(not any(ord(c) < 32 or ord(c) == 127 for c in value), 'Control characters are not permitted in environment values')
    require(config['YOUTOPIA_ENVIRONMENT'] == 'PRODUCTION', 'PRODUCTION environment required')
    for key in ('YOUTOPIA_ACCOUNTS_ENABLED', 'YOUTOPIA_CONTROL_ENABLED'):
        require(config[key] == 'true', key + ' must be true for the reviewed member launch; missing control is a stop condition')
    for key in ('YOUTOPIA_PRIVACY_ENABLED','YOUTOPIA_ACCOUNTS_DELETION_ENABLED',
                'YOUTOPIA_ACCOUNTS_RECONCILIATION_ENABLED','YOUTOPIA_QUERY_ASSOCIATIONS_ENABLED'):
        require(config[key] == 'false', key + ' remains false pending separate review')
    for key in ('YOUTOPIA_DIRECTORY_ENABLED','YOUTOPIA_EVENTS_ENABLED','YOUTOPIA_REPORTING_ENABLED','YOUTOPIA_GAMES_ENABLED'):
        require(config[key] in ('true','false'), key + ' must be explicitly reviewed as true or false')
    for kind, role in ROLES.items():
        prefix = 'YOUTOPIA_' + kind
        require(config[prefix+'_DB_USER'] == role, prefix + ' role mismatch')
        require(bool(config[prefix+'_DB_PASSWORD']), prefix + ' password missing')
        require(config[prefix+'_JDBC_URL'] == 'jdbc:postgresql://127.0.0.1:5432/youtopia?sslmode=disable', prefix + ' must use the preserved host loopback service DB')
    for key in ('YOUTOPIA_PRIVACY_DB_PASSWORD','YOUTOPIA_PRIVACY_DB_USER','YOUTOPIA_PRIVACY_JDBC_URL',
                'YOUTOPIA_RETENTION_APPROVAL_REF','YOUTOPIA_RETENTION_PLAN'):
        require(config[key] == '', 'Unapproved privacy/retention fields must remain empty')
    require(config['YOUTOPIA_SESSION_REDIS_HOST'] == '127.0.0.1' and config['YOUTOPIA_SESSION_REDIS_PORT'] == '6379'
            and config['YOUTOPIA_SESSION_REDIS_USERNAME'] == 'youtopia'
            and config['YOUTOPIA_SESSION_REDIS_TLS'] == 'false', 'Reviewed Redis topology is authenticated host loopback')
    require(len(config['YOUTOPIA_SESSION_REDIS_PASSWORD'].encode()) >= 32, 'Redis password does not satisfy the existing ACL tool contract')
    require(config['YOUTOPIA_PASSWORD_BLOCKLIST'] == '/etc/youtopia-app/password-blocklist.sha256', 'Reviewed password blocklist path required')
    for key in ('YOUTOPIA_ACTIVE_SESSION_WINDOW_SECONDS','YOUTOPIA_ACCOUNTS_RECONCILIATION_DELAY_MS'):
        require(config[key].isdigit() and int(config[key]) > 0, key + ' must be a positive integer')
    for key in ('YOUTOPIA_ACCOUNT_HMAC_KEY','YOUTOPIA_CONTROL_HMAC_KEY'):
        try:
            decoded = base64.b64decode(config[key], validate=True)
        except (ValueError, TypeError):
            raise ValueError(key + ' must be valid base64') from None
        require(len(decoded) >= 32, key + ' does not satisfy the application key contract')
    require(config['YOUTOPIA_ACCOUNT_HMAC_KEY'] != config['YOUTOPIA_CONTROL_HMAC_KEY'], 'Account and control keys must be distinct')
    require(config['YOUTOPIA_CONTROL_DB_USER'] == 'ytp_control_app' and bool(config['YOUTOPIA_CONTROL_DB_PASSWORD']), 'Separate restricted control application login required')
    require(bool(config['YOUTOPIA_CONTROL_SERVICE_KEY']), 'Existing approved control service identity required')
    validate_connection(config['YOUTOPIA_CONTROL_JDBC_URL'],config['YOUTOPIA_CONTROL_RESTORE_SCOPE'],config['YOUTOPIA_CONTROL_CONNECTION_POLICY'])
    require(config['YOUTOPIA_CHAT_ENABLED'] in ('true','false'), 'Explicit chat flag required')
    require(not config['YOUTOPIA_CHAT_MODEL'] or bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,99}',config['YOUTOPIA_CHAT_MODEL'])), 'Invalid chat model')
    epoch=config['YOUTOPIA_CHAT_BUDGET_EPOCH']
    require(not epoch or bool(re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',epoch)), 'Invalid budget epoch')
    require(config['YOUTOPIA_CHAT_BUDGET_FILE'] == ('/var/lib/youtopia-app-chat/'+epoch+'.json' if epoch else ''), 'Budget receipt must be in the persistent chat state directory')
    require(not config['YOUTOPIA_CHAT_OPENAI_API_KEY'] or all(32<ord(c)<127 for c in config['YOUTOPIA_CHAT_OPENAI_API_KEY']), 'Invalid chat key format')
    require(config['YOUTOPIA_INSIGHT_CHAT_ENABLED'] in ('true','false'), 'Explicit insight chat flag required')
    require(config['YOUTOPIA_REVIEW_ACTIVITY_ENABLED'] in ('true','false'), 'Explicit review activity flag required')
    require(config['YOUTOPIA_EDA_ENABLED'] in ('true','false') and config['YOUTOPIA_EDA_CHAT_ENABLED'] in ('true','false'), 'Explicit EDA flags required')
    require(bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}',config['YOUTOPIA_EDA_CHAT_MODEL'])), 'Invalid EDA chat model')
    if config['YOUTOPIA_EDA_CHAT_ENABLED']=='true':
        require(config['YOUTOPIA_EDA_ENABLED']=='true' and config['YOUTOPIA_ACCOUNTS_ENABLED']=='true', 'EDA chat requires EDA facts and existing accounts')
        require(all(config[k] for k in ('YOUTOPIA_CHAT_OPENAI_API_KEY','YOUTOPIA_CHAT_BUDGET_EPOCH','YOUTOPIA_CHAT_BUDGET_FILE')),
                'Enabled EDA chat requires the existing shared key and budget')
    require(bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}',config['YOUTOPIA_INSIGHT_CHAT_MODEL'])), 'Invalid insight chat model')
    storage=config['YOUTOPIA_INSIGHTS_STORAGE']
    require(storage in ('file','jdbc'), 'Insight storage must be file or jdbc')
    directory=config['YOUTOPIA_INSIGHTS_DIRECTORY']
    if directory:
        path=Path(directory)
        require(path.is_absolute() and directory!='/' and not directory.startswith('//')
                and str(path)==directory and '..' not in path.parts and path.resolve()==path,
                'Insight snapshots require an absolute canonical directory')
        # Structural guard only: deployment still checks actual ownership,
        # permissions and readable immutable files on the service host.
        public_or_transient=('/tmp','/var/tmp','/run','/var/run','/dev','/proc','/sys',
                             '/var/www','/srv/www','/srv/http','/usr/share/nginx')
        require(not any(path==Path(root) or path.is_relative_to(root) for root in public_or_transient)
                and not any(part in ('releases','public_html') for part in path.parts),
                'Insight snapshots must stay in private persistent storage')
    if config['YOUTOPIA_INSIGHT_CHAT_ENABLED']=='true':
        require(config['YOUTOPIA_ACCOUNTS_ENABLED']=='true', 'Enabled insight chat requires existing accounts')
        require(storage=='jdbc' or bool(directory), 'Enabled file insight chat requires snapshot directory')
        require(all(config[k] for k in ('YOUTOPIA_CHAT_OPENAI_API_KEY',
                'YOUTOPIA_CHAT_BUDGET_EPOCH','YOUTOPIA_CHAT_BUDGET_FILE')),
                'Enabled insight chat requires shared key and shared budget')
    if config['YOUTOPIA_CHAT_ENABLED']=='true':
        require(all(config[k] for k in ('YOUTOPIA_CHAT_OPENAI_API_KEY','YOUTOPIA_CHAT_MODEL','YOUTOPIA_CHAT_BUDGET_EPOCH','YOUTOPIA_CHAT_BUDGET_FILE')), 'Enabled chat requires all settings')
    return config

def encode(config):
    # systemd double quotes: only backslash and double quote need escaping here.
    # Values have no control characters; $, #, spaces, and backticks remain literal.
    return ''.join(key + '="' + value.replace('\\','\\\\').replace('"','\\"') + '"\n' for key,value in config.items())

def main():
    require(len(sys.argv) == 3, 'Usage: prepare-runtime-config.py ROOT_ONLY_INPUT.json NEW_OUTPUT.env')
    input_path, output_path = map(Path, sys.argv[1:])
    fd = os.open(input_path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as file:
        info = os.fstat(file.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o600,
                'Input must be an owner-only regular file with mode 0600')
        def unique(pairs):
            result={}
            for key,value in pairs:
                require(key not in result, 'Duplicate input variable')
                result[key]=value
            return result
        config = json.load(file, object_pairs_hook=unique)
    template = json.loads((Path(__file__).parent/'app-input.example.json').read_text())
    validate(config, template)
    fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd,'w') as file:
        file.write(encode(config))
    print('CONFIG_STRUCTURE_VALIDATED; service-only restore boundary, fence, credentials and HTTPS still require operational acceptance')

if __name__ == '__main__':
    try:
        main()
    except Exception:
        # Never expose parser snippets, URI values, secret material or library exceptions.
        raise SystemExit('CONFIG_PREPARATION_FAILED: check the input contract locally; values suppressed') from None
