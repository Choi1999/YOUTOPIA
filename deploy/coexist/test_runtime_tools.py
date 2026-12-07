import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

TOOLS=Path(__file__).resolve().parent
SHA='a'*40

class OperatorBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.config=json.loads((TOOLS/'app-input.example.json').read_text())
        for key in self.config:
            if key.endswith('_DB_PASSWORD') and 'PRIVACY' not in key:self.config[key]='synthetic-operational-test-password'
        self.config.update(YOUTOPIA_ACCOUNTS_ENABLED='true',YOUTOPIA_CONTROL_ENABLED='true',
            YOUTOPIA_SESSION_REDIS_PASSWORD='synthetic-redis-password-at-least-32bytes',
            YOUTOPIA_ACCOUNT_HMAC_KEY=base64.b64encode(b'A'*32).decode(),
            YOUTOPIA_CONTROL_HMAC_KEY=base64.b64encode(b'B'*32).decode(),
            YOUTOPIA_CONTROL_RESTORE_SCOPE='SERVICE_DATABASE_ONLY',YOUTOPIA_CONTROL_CONNECTION_POLICY='HOST_LOOPBACK',
            YOUTOPIA_CONTROL_JDBC_URL='jdbc:postgresql://127.0.0.1:5432/youtopia_control?sslmode=disable')
        self.input=self.root/'input.json';self.output=self.root/'output.env'
    def tearDown(self):self.temp.cleanup()
    def render(self):
        self.input.write_text(json.dumps(self.config));self.input.chmod(0o600)
        return subprocess.run(['python3',str(TOOLS/'prepare-runtime-config.py'),str(self.input),str(self.output)],capture_output=True,text=True)
    def test_keyless_chat_is_valid_and_enabled_chat_requires_complete_settings(self):
        self.assertEqual(self.render().returncode,0)
        self.output.unlink()
        self.config['YOUTOPIA_CHAT_ENABLED']='true'
        self.assertNotEqual(self.render().returncode,0)
        epoch='11111111-1111-4111-8111-111111111111'
        self.config.update(YOUTOPIA_CHAT_OPENAI_API_KEY='synthetic-never-real-key',YOUTOPIA_CHAT_MODEL='gpt-6-luna',
            YOUTOPIA_CHAT_BUDGET_EPOCH=epoch,YOUTOPIA_CHAT_BUDGET_FILE='/var/lib/youtopia-app-chat/'+epoch+'.json')
        result=self.render();self.assertEqual(result.returncode,0)
        self.assertNotIn('synthetic-never-real-key',result.stdout+result.stderr)
    def test_insight_settings_default_when_legacy_input_omits_only_new_fields(self):
        for name in ('YOUTOPIA_INSIGHTS_STORAGE','YOUTOPIA_INSIGHTS_DIRECTORY','YOUTOPIA_INSIGHT_CHAT_ENABLED',
                'YOUTOPIA_INSIGHT_CHAT_MODEL','YOUTOPIA_REVIEW_ACTIVITY_ENABLED'):
            del self.config[name]
        result=self.render();self.assertEqual(result.returncode,0)
        output=self.output.read_text()
        self.assertIn('YOUTOPIA_INSIGHTS_STORAGE="file"',output)
        self.assertIn('YOUTOPIA_INSIGHTS_DIRECTORY=""',output)
        self.assertIn('YOUTOPIA_INSIGHT_CHAT_ENABLED="false"',output)
        self.assertIn('YOUTOPIA_INSIGHT_CHAT_MODEL="gpt-6-luna"',output)
        self.assertIn('YOUTOPIA_REVIEW_ACTIVITY_ENABLED="false"',output)
        self.output.unlink();del self.config['YOUTOPIA_CHAT_ENABLED']
        self.assertNotEqual(self.render().returncode,0)
    def test_legacy_inputs_default_new_market_features_to_disabled(self):
        for name in ('YOUTOPIA_EDA_ENABLED','YOUTOPIA_EDA_CHAT_ENABLED','YOUTOPIA_EDA_CHAT_MODEL'):
            del self.config[name]
        result=self.render();self.assertEqual(result.returncode,0)
        output=self.output.read_text()
        self.assertIn('YOUTOPIA_EDA_ENABLED="false"',output)
        self.assertIn('YOUTOPIA_EDA_CHAT_ENABLED="false"',output)
        self.assertIn('YOUTOPIA_EDA_CHAT_MODEL="gpt-6-luna"',output)
    def test_market_chat_can_use_existing_budget_without_review_snapshots(self):
        epoch='11111111-1111-4111-8111-111111111111'
        secret='synthetic-market-key-never-real'
        self.config.update(YOUTOPIA_EDA_ENABLED='true',YOUTOPIA_EDA_CHAT_ENABLED='true',
            YOUTOPIA_CHAT_OPENAI_API_KEY=secret,YOUTOPIA_CHAT_BUDGET_EPOCH=epoch,
            YOUTOPIA_CHAT_BUDGET_FILE='/var/lib/youtopia-app-chat/'+epoch+'.json')
        self.assertEqual(self.config['YOUTOPIA_INSIGHTS_DIRECTORY'],'')
        self.assertEqual(self.config['YOUTOPIA_INSIGHT_CHAT_ENABLED'],'false')
        self.assertEqual(self.config['YOUTOPIA_CHAT_ENABLED'],'false')
        result=self.render();self.assertEqual(result.returncode,0)
        self.assertNotIn(secret,result.stdout+result.stderr)
    def test_enabled_market_chat_requires_facts_key_and_existing_budget(self):
        epoch='11111111-1111-4111-8111-111111111111'
        self.config.update(YOUTOPIA_EDA_ENABLED='true',YOUTOPIA_EDA_CHAT_ENABLED='true',
            YOUTOPIA_CHAT_OPENAI_API_KEY='synthetic-market-key-never-real',YOUTOPIA_CHAT_BUDGET_EPOCH=epoch,
            YOUTOPIA_CHAT_BUDGET_FILE='/var/lib/youtopia-app-chat/'+epoch+'.json')
        valid=dict(self.config)
        for name,value in (('YOUTOPIA_EDA_ENABLED','false'),('YOUTOPIA_CHAT_OPENAI_API_KEY',''),
                ('YOUTOPIA_CHAT_BUDGET_EPOCH',''),('YOUTOPIA_CHAT_BUDGET_FILE',''),
                ('YOUTOPIA_EDA_CHAT_MODEL','provider/model'),('YOUTOPIA_EDA_ENABLED','yes')):
            self.config=dict(valid);self.config[name]=value
            result=self.render();self.assertNotEqual(result.returncode,0,name)
            self.assertFalse(self.output.exists());self.assertNotIn('synthetic-market-key-never-real',result.stdout+result.stderr)
    def test_insight_chat_is_independent_of_introduction_and_uses_shared_budget(self):
        epoch='11111111-1111-4111-8111-111111111111'
        self.config.update(YOUTOPIA_INSIGHTS_DIRECTORY='/var/lib/youtopia-review-insights/exports',
            YOUTOPIA_INSIGHT_CHAT_ENABLED='true',YOUTOPIA_CHAT_OPENAI_API_KEY='synthetic-never-real-insight-key',
            YOUTOPIA_CHAT_BUDGET_EPOCH=epoch,YOUTOPIA_CHAT_BUDGET_FILE='/var/lib/youtopia-app-chat/'+epoch+'.json')
        self.assertEqual(self.config['YOUTOPIA_CHAT_ENABLED'],'false')
        self.assertEqual(self.config['YOUTOPIA_CHAT_MODEL'],'')
        result=self.render();self.assertEqual(result.returncode,0)
        self.assertNotIn('synthetic-never-real-insight-key',result.stdout+result.stderr)
        self.assertIn('YOUTOPIA_INSIGHT_CHAT_ENABLED="true"',self.output.read_text())
    def test_enabled_insight_chat_requires_directory_key_budget_and_accounts(self):
        epoch='11111111-1111-4111-8111-111111111111'
        self.config.update(YOUTOPIA_INSIGHTS_DIRECTORY='/var/lib/youtopia-review-insights/exports',
            YOUTOPIA_INSIGHT_CHAT_ENABLED='true',YOUTOPIA_CHAT_OPENAI_API_KEY='synthetic-never-real-insight-key',
            YOUTOPIA_CHAT_BUDGET_EPOCH=epoch,YOUTOPIA_CHAT_BUDGET_FILE='/var/lib/youtopia-app-chat/'+epoch+'.json')
        valid=dict(self.config)
        for missing in ('YOUTOPIA_INSIGHTS_DIRECTORY','YOUTOPIA_CHAT_OPENAI_API_KEY','YOUTOPIA_CHAT_BUDGET_EPOCH','YOUTOPIA_CHAT_BUDGET_FILE'):
            self.config=dict(valid);self.config[missing]=''
            self.assertNotEqual(self.render().returncode,0,missing);self.assertFalse(self.output.exists())
        self.config=dict(valid);self.config['YOUTOPIA_ACCOUNTS_ENABLED']='false'
        self.assertNotEqual(self.render().returncode,0)
    def test_jdbc_insight_chat_requires_existing_shared_settings_but_no_file_directory(self):
        epoch='11111111-1111-4111-8111-111111111111'
        self.config.update(YOUTOPIA_INSIGHTS_STORAGE='jdbc',YOUTOPIA_INSIGHTS_DIRECTORY='',
            YOUTOPIA_INSIGHT_CHAT_ENABLED='true',YOUTOPIA_CHAT_OPENAI_API_KEY='synthetic-jdbc-key-never-real',
            YOUTOPIA_CHAT_BUDGET_EPOCH=epoch,YOUTOPIA_CHAT_BUDGET_FILE='/var/lib/youtopia-app-chat/'+epoch+'.json')
        result=self.render();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('YOUTOPIA_INSIGHTS_STORAGE="jdbc"',self.output.read_text())
        self.assertNotIn('synthetic-jdbc-key-never-real',result.stdout+result.stderr)
        self.output.unlink();valid=dict(self.config)
        for missing in ('YOUTOPIA_CHAT_OPENAI_API_KEY','YOUTOPIA_CHAT_BUDGET_EPOCH','YOUTOPIA_CHAT_BUDGET_FILE'):
            self.config=dict(valid);self.config[missing]=''
            self.assertNotEqual(self.render().returncode,0,missing);self.assertFalse(self.output.exists())
    def test_insight_storage_selection_is_optional_but_only_file_or_jdbc_are_valid(self):
        for value in ('', 'JDBC', 'postgres', 'file,jdbc', 123):
            self.config['YOUTOPIA_INSIGHTS_STORAGE']=value
            result=self.render();self.assertNotEqual(result.returncode,0,repr(value))
            self.assertFalse(self.output.exists())
        self.config['YOUTOPIA_INSIGHTS_STORAGE']='file'
        self.assertEqual(self.render().returncode,0)
    def test_source_review_counts_can_be_enabled_with_jdbc_without_enabling_paid_chat(self):
        self.config.update(YOUTOPIA_INSIGHTS_STORAGE='jdbc',YOUTOPIA_REVIEW_ACTIVITY_ENABLED='true')
        self.assertEqual(self.config['YOUTOPIA_INSIGHTS_DIRECTORY'],'')
        self.assertEqual(self.config['YOUTOPIA_CHAT_OPENAI_API_KEY'],'')
        result=self.render();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        output=self.output.read_text()
        self.assertIn('YOUTOPIA_INSIGHTS_STORAGE="jdbc"',output)
        self.assertIn('YOUTOPIA_REVIEW_ACTIVITY_ENABLED="true"',output)
        self.assertIn('YOUTOPIA_CHAT_ENABLED="false"',output)
        self.assertIn('YOUTOPIA_INSIGHT_CHAT_ENABLED="false"',output)
        self.assertIn('YOUTOPIA_EDA_CHAT_ENABLED="false"',output)
    def test_source_review_count_flag_requires_an_explicit_boolean_string(self):
        for value in ('', 'yes', 'TRUE', '0', True, None):
            self.config['YOUTOPIA_REVIEW_ACTIVITY_ENABLED']=value
            result=self.render();self.assertNotEqual(result.returncode,0,repr(value))
            self.assertFalse(self.output.exists())
            self.assertNotIn('synthetic-operational-test-password',result.stdout+result.stderr)
    def test_insight_directory_is_optional_but_nonempty_paths_are_canonical_and_private(self):
        self.assertEqual(self.render().returncode,0);self.output.unlink()
        for invalid in ('relative/exports','/','//var/lib/reviews','/var/lib/reviews/','/var/lib/../reviews',
                '/var/lib/./reviews','/var/lib//reviews','/tmp/reviews','/run/reviews','/var/www/html/reviews',
                '/opt/youtopia/releases/current/reviews'):
            self.config['YOUTOPIA_INSIGHTS_DIRECTORY']=invalid
            self.assertNotEqual(self.render().returncode,0,invalid);self.assertFalse(self.output.exists())
        self.config['YOUTOPIA_INSIGHTS_DIRECTORY']='/data/youtopia-private/review-insights'
        self.assertEqual(self.render().returncode,0)
    def test_insight_flag_and_model_are_explicit_bounded_values(self):
        for flag,model in (('yes','gpt-6-luna'),('false',''),('false','provider/model'),('false','x'*129)):
            self.config.update(YOUTOPIA_INSIGHT_CHAT_ENABLED=flag,YOUTOPIA_INSIGHT_CHAT_MODEL=model)
            self.assertNotEqual(self.render().returncode,0)
    def test_insight_configuration_errors_never_echo_secret_values(self):
        secret='synthetic-insight-key-NEVER-REAL'
        self.config.update(YOUTOPIA_INSIGHT_CHAT_ENABLED='true',YOUTOPIA_CHAT_OPENAI_API_KEY=secret)
        result=self.render();self.assertNotEqual(result.returncode,0)
        self.assertNotIn(secret,result.stdout+result.stderr);self.assertFalse(self.output.exists())
    def test_chat_budget_path_cannot_be_in_a_release_or_tmp(self):
        epoch='11111111-1111-4111-8111-111111111111';self.config.update(YOUTOPIA_CHAT_BUDGET_EPOCH=epoch,YOUTOPIA_CHAT_BUDGET_FILE='/tmp/'+epoch+'.json')
        self.assertNotEqual(self.render().returncode,0)
    def test_sensitive_metacharacters_remain_literal(self):
        self.config['YOUTOPIA_MEMBER_DB_PASSWORD']='synthetic $() `command` # 한글 "quote" \\end'
        result=self.render();self.assertEqual(result.returncode,0)
        self.assertNotIn(self.config['YOUTOPIA_MEMBER_DB_PASSWORD'],result.stdout+result.stderr)
        self.assertEqual(self.output.stat().st_mode&0o777,0o600)
        self.assertIn('$() `command` # 한글',self.output.read_text())
    def test_member_launch_cannot_disable_control(self):
        self.config['YOUTOPIA_CONTROL_ENABLED']='false'
        result=self.render();self.assertNotEqual(result.returncode,0);self.assertFalse(self.output.exists())
    def test_owner_credentials_cannot_be_added(self):
        self.config['YOUTOPIA_CONTROL_MANAGER_DB_PASSWORD']='synthetic-manager-secret'
        result=self.render();self.assertNotEqual(result.returncode,0)
        self.assertNotIn('synthetic-manager-secret',result.stdout+result.stderr)
    def test_transport_requires_explicit_policy_and_cannot_fall_back_from_verify_full(self):
        self.config['YOUTOPIA_CONTROL_CONNECTION_POLICY']='VERIFY_FULL'
        self.assertNotEqual(self.render().returncode,0)
        self.config['YOUTOPIA_CONTROL_JDBC_URL']='jdbc:postgresql://127.0.0.1:5432/youtopia_control?sslmode=verify-full&sslrootcert=/etc/youtopia-app/control-ca.crt'
        self.assertEqual(self.render().returncode,0)
    def test_scope_cannot_claim_whole_instance_protection(self):
        self.config['YOUTOPIA_CONTROL_RESTORE_SCOPE']='WHOLE_INSTANCE'
        self.assertNotEqual(self.render().returncode,0)
    def test_existing_secret_output_is_not_overwritten(self):
        self.output.write_text('existing-protected-file')
        self.assertNotEqual(self.render().returncode,0)
        self.assertEqual(self.output.read_text(),'existing-protected-file')
    def test_same_keys_are_rejected(self):
        self.config['YOUTOPIA_CONTROL_HMAC_KEY']=self.config['YOUTOPIA_ACCOUNT_HMAC_KEY']
        self.assertNotEqual(self.render().returncode,0)
    def test_other_hosts_databases_and_extra_url_options_are_rejected(self):
        original=self.config['YOUTOPIA_CONTROL_JDBC_URL']
        for value in (original.replace('127.0.0.1','127.0.0.2'),original.replace('127.0.0.1','control.example.invalid'),
                      original.replace('/youtopia_control','/youtopia'),original.replace('/youtopia_control','/staging'),original+'&password='):
            self.config['YOUTOPIA_CONTROL_JDBC_URL']=value
            self.assertNotEqual(self.render().returncode,0)
    def test_duplicate_variables_are_not_silently_overwritten(self):
        text=json.dumps(self.config)
        self.input.write_text('{"YOUTOPIA_CONTROL_ENABLED":"false",'+text[1:]);self.input.chmod(0o600)
        result=subprocess.run(['python3',str(TOOLS/'prepare-runtime-config.py'),str(self.input),str(self.output)],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(self.output.exists())
    def test_missing_receipt_evidence_is_not_approval(self):
        receipt=json.loads((TOOLS/'acceptance.example.json').read_text())
        path=self.root/'receipt.json';path.write_text(json.dumps(receipt));path.chmod(0o600)
        result=subprocess.run(['python3',str(TOOLS/'validate-acceptance.py'),str(path),'prestart',SHA,'f'*64],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse((self.root/'RELEASE_APPROVED').exists())
    def test_receipt_commit_and_hash_must_match(self):
        receipt={k:('synthetic-review-reference' if v is None else v) for k,v in json.loads((TOOLS/'acceptance.example.json').read_text()).items()}
        receipt['source_sha']=SHA
        receipt['release_sha256']='f'*64
        path=self.root/'receipt.json';path.write_text(json.dumps(receipt));path.chmod(0o600)
        args=['python3',str(TOOLS/'validate-acceptance.py'),str(path),'prestart',SHA]
        self.assertEqual(subprocess.run(args+['f'*64],capture_output=True).returncode,0)
        self.assertNotEqual(subprocess.run(args+['e'*64],capture_output=True).returncode,0)

if __name__=='__main__':unittest.main()
