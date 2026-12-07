"""Seed one invented admin for the owned loopback security browser case only.

No server/container is started and no runtime endpoint or credential is accepted.
The ordinary browser_operator account and production resources are untouched.
"""
import hashlib
import json
import os

from test_services import DOCKER, load_state, run

LOGIN = 'browser_security_operator'
IDENTITY = '8cd51899-6ffc-4bbf-9fb3-0192db3898bb'
PASSWORD = 'synthetic administrator security password 1234'


def fixture_hash():
    # Exact public AccountPasswordEncoders pbkdf2-sha256-v1 storage contract.
    salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac('sha256', PASSWORD.encode(), salt, 600_000, dklen=32)
    return '{pbkdf2-sha256-v1}' + (salt + derived).hex()


def seed():
    services = load_state()  # Checks checkout ownership, image, ports and fixtures.
    encoded = fixture_hash()
    sql = f"""BEGIN;
SET LOCAL youtopia.synthetic_test='fixture-v1';
SET LOCAL statement_timeout='10s';
DO $$ BEGIN
 IF current_database()<>'youtopia_auth_test' OR current_user<>'postgres'
 OR current_setting('youtopia.synthetic_test',true) IS DISTINCT FROM 'fixture-v1'
 THEN RAISE EXCEPTION 'OWNED_SYNTHETIC_AUTH_FIXTURE_REQUIRED'; END IF;
 IF EXISTS(SELECT 1 FROM auth.admin_account WHERE admin_login_name='{LOGIN}' AND admin_id<>'{IDENTITY}'::uuid)
 THEN RAISE EXCEPTION 'DEDICATED_SECURITY_FIXTURE_IDENTITY_CHANGED'; END IF;
END $$;
INSERT INTO auth.admin_account(admin_id,admin_login_name,password_hash)
VALUES('{IDENTITY}'::uuid,'{LOGIN}','{encoded}')
ON CONFLICT(admin_login_name) DO UPDATE SET password_hash=EXCLUDED.password_hash,
 auth_version=auth.admin_account.auth_version+1,row_version=auth.admin_account.row_version+1,
 password_changed_at=clock_timestamp(),updated_at=clock_timestamp();
COMMIT;
"""
    run(DOCKER + ['exec', '-i', services['postgres'], 'psql', '-X', '-q', '-w', '-U', 'postgres',
                 '-d', 'youtopia_auth_test', '-v', 'ON_ERROR_STOP=1'], input=sql)
    return {'status': 'PREPARED', 'scope': 'OWNED_SYNTHETIC_LOOPBACK_ONLY',
            'fixture': LOGIN, 'productionChanges': False}


if __name__ == '__main__':
    print(json.dumps(seed()))
