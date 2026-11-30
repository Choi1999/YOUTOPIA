"""Real cached metric calculations and no-test/no-weight guards; synthetic only."""
import copy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('api_validation_comparator', HERE.parent / 'compare_review_api_validation.py')
c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)
spec = importlib.util.spec_from_file_location('cached_diagnostic_fixture', HERE / 'test_diagnose_review_validation.py')
f = importlib.util.module_from_spec(spec); spec.loader.exec_module(f)


class ApiComparisonTest(unittest.TestCase):
    def setUp(self):
        self.fixture = f.DiagnosticToolTest(); self.fixture.setUp()
        x = self.fixture; self.root = x.root; self.reference = x.reference
        self.pair = self.root / 'paired'; self.output = self.root / 'comparison-api'
        self.metadata = x.metadata; self.validation = x.validation
        self.descriptions = [{'leaf_id':'SOUND.MUSIC', 'text':'generic description'}]
        self.view_hash = c.d.digest(c.d.canonical(self.descriptions))
        self.make_pair(self.pair, 'review-label-description-pair-model-v1')
        conditions = [{'id': name, 'provider': name.split('_')[0], 'model': 'explicit-test-model',
                       'instructions_sha256': c.d.digest(name)} for name in c.CONDITIONS]
        entries = []; records = []
        for condition in conditions:
            for i, row in enumerate(self.validation):
                entry = {'call_id':condition['id']+'-'+str(i), 'condition':condition['id'],
                    'provider':condition['provider'], 'requested_model':condition['model'], 'key':row['key'], 'text_sha256':row['text_sha256'],
                    'gold':row['labels'], 'gold_sha256':c.d.digest(c.d.canonical(row['labels'])),
                    'prompt_sha256':condition['instructions_sha256'], 'definition_view_sha256':self.view_hash}
                entries.append(entry)
                records.append({**entry, 'ok':True, 'labels':row['labels'],
                    'mocked_provider':True,
                    'estimated_usage_cost_usd':.002, 'unknown_charge':False, 'actual_cost_usd':None,
                    'usage':{'input_tokens':100,'output_tokens':5}, 'latency_seconds':1., 'response_model':'test-version'})
        keyset_hash=c.d.digest(c.d.canonical([r['key'] for r in self.validation]))
        gold_hash=c.d.digest(c.d.canonical([{'key':r['key'],'text_sha256':r['text_sha256'],'labels':r['labels']} for r in self.validation]))
        self.snapshot = {'run':{'dataset_sha256':x.dataset_hash, 'labels':x.labels,
            'synthetic':True,
            'label_schema_sha256':x.metadata['label_schema_sha256'], 'pricing_usd':{'explicit':'fixture'},
            'keyset_sha256':keyset_hash,'gold_sha256':gold_hash},
            'plan':{'conditions':conditions, 'definition_view_sha256':self.view_hash,
                    'keyset_sha256':keyset_hash,'gold_sha256':gold_hash,
                    'definition_view_policy':{'version':'review-label-description-view-v2'}},
            'entries':entries, 'records':records, 'pending_call_ids':[], 'unknown_call_ids':[]}

    def tearDown(self):
        self.fixture.tearDown()

    def make_pair(self, run, schema):
        x=self.fixture
        f.write(run / 'run.json', {'identities':{'dataset_sha256':x.dataset_hash}})
        model=run/'model'; x.make_model(model, [set(r['labels']) for r in self.validation])
        report=f.d.read(model/'report.json')
        report.update(schema=schema,run_sha256=f.d.file_hash(run/'run.json'),final_test_opened=False,
                      description_rendering_policy={'version':'review-label-description-view-v2'})
        f.write(model/'descriptions.json',self.descriptions)
        f.write(model/'report.json',report); f.seal(model)

    def compare(self, **kwargs):
        old_open=Path.open
        def guard(path,*args,**kw):
            if Path(path).name in c.d.FORBIDDEN | {'reviews_001_1000.jsonl'} or Path(path).suffix in ('.npz','.safetensors','.bin'):
                raise AssertionError('FORBIDDEN FINAL TEST OR MODEL WEIGHT OPEN')
            return old_open(path,*args,**kw)
        with patch.object(Path,'open',guard):
            return c.compare_snapshot(self.snapshot,self.reference,self.pair,self.output,**kwargs)

    def test_identical_metrics_and_pending_v2_without_inference(self):
        result=self.compare(silver_run=self.root/'future-v2')
        rows={r['condition']:r for r in result['conditions']}
        self.assertEqual(rows['pair_v2']['status'],'PENDING')
        for name in c.CONDITIONS:
            self.assertEqual(rows[name]['coverage'],1.)
            self.assertEqual(rows[name]['full_metrics']['micro_f1'],1.)
            self.assertAlmostEqual(rows[name]['estimated_usage_cost_usd'],.008)
            self.assertIsNone(rows[name]['actual_cost_usd'])
        self.assertEqual(result['economics']['status'],'NO_WINNER_CRITERIA_UNSET')
        self.assertFalse(result['final_test_opened'])
        self.assertFalse(result['cpu_serving_throughput_measured'])
        self.assertTrue(result['synthetic_regression_only'])
        self.assertFalse(result['real_api_verified'])
        self.assertIn('not a service benchmark',' '.join(result['limitations']))
        self.assertTrue((self.output/'quality.csv').exists())

    def test_dataset_mismatch_rejected(self):
        self.snapshot['run']['dataset_sha256']='a'*64
        with self.assertRaisesRegex(ValueError,'API_FROZEN_DATASET'):
            self.compare()

    def test_mocked_results_rejected_on_real_data(self):
        self.snapshot['run']['synthetic']=False
        metadata={**self.metadata,'synthetic':False}
        with self.assertRaisesRegex(ValueError,'MOCKED_API_RESULTS'):
            c._api_rows(self.snapshot,metadata,self.snapshot['run']['dataset_sha256'],self.validation)

    def test_partial_failure_is_not_empty_prediction_or_full_score(self):
        self.snapshot['records'][0].update(ok=False,labels=None,error_code='NETWORK_DELIVERY_UNKNOWN',
            usage=None,estimated_usage_cost_usd=None,unknown_charge=True)
        result=self.compare(); row=result['conditions'][3]
        self.assertEqual(row['condition'],'openai_baseline')
        self.assertEqual(row['coverage'],.75)
        self.assertIsNone(row['full_metrics'])
        self.assertEqual(row['successful_subset_metrics']['micro_f1'],1.)
        self.assertEqual(row['unknown_charge_calls'],1)
        self.assertIsNone(row['estimated_usd_per_review'])

    def test_resealed_local_metric_lie_rejected(self):
        path=self.pair/'model/report.json'; report=f.d.read(path)
        report['validation']['micro_f1']=.123
        f.write(path,report); f.seal(path.parent)
        with self.assertRaisesRegex(ValueError,'SAVED_METRIC'):
            self.compare()

    def test_forged_entry_gold_and_false_zero_cost_rejected(self):
        self.snapshot['entries'][0]['gold']=[self.metadata['labels'][1]]
        with self.assertRaisesRegex(ValueError,'API_VALIDATION_INPUT'):
            self.compare()
        self.snapshot['entries'][0]['gold']=self.validation[0]['labels']
        costs={'quality_floor':{'precision':0.,'recall':0.,'micro_f1':0.,'coverage':1.},
            'monthly_review_counts':[1000], 'local_models':{'pair_v1':{
                'monthly_incremental_fixed_usd':0., 'monthly_amortized_training_labeling_update_usd':0.,
                'variable_usd_per_review':0., 'variable_cost_measured':True,
                'fallback_rate':0., 'fallback_rate_measured':True}}}
        with self.assertRaisesRegex(ValueError,'INVALID_COST'):
            self.compare(cost_config=costs)

    def test_unknown_local_cost_remains_unknown_and_one_api_condition(self):
        costs={'quality_floor':{'precision':0.,'recall':0.,'micro_f1':0.,'coverage':1.},
               'monthly_review_counts':[1000]}
        result=self.compare(cost_config=costs)
        self.assertIsNone(result['economics']['winner'])
        for row in result['economics']['scenarios']:
            self.assertIsNone(row['local_total_estimated_usd'])
            self.assertEqual(row['api_only_estimated_usd'],2.)
        self.assertEqual(result['economics']['lowest_estimated_feasible_api_condition'],'openai_baseline')

    def test_completed_v2_compared_and_output_never_overwritten(self):
        v2=self.root/'v2'; self.make_pair(v2,'review-silver-pair-model-v2')
        result=self.compare(silver_run=v2)
        self.assertEqual(result['conditions'][2]['full_metrics']['micro_f1'],1.)
        with self.assertRaises(FileExistsError):
            self.compare(silver_run=v2)

    def test_provider_version_drift_and_v2_definition_mismatch(self):
        self.snapshot['records'][4]['response_model']='different-version'
        result=self.compare()
        self.assertFalse(result['provider_version_consistency']['openai']['consistent'])
        self.output=self.root/'second-comparison'
        v2=self.root/'v2'; self.make_pair(v2,'review-silver-pair-model-v2')
        f.write(v2/'model/descriptions.json',[{'leaf_id':'SOUND.MUSIC','text':'changed'}])
        f.seal(v2/'model')
        with self.assertRaisesRegex(ValueError,'COMMON_DEFINITION_VIEW'):
            self.compare(silver_run=v2)

    def test_reserved_delivery_unknown_is_not_unattempted_or_free(self):
        record=self.snapshot['records'].pop(0)
        self.snapshot['unknown_call_ids']=[record['call_id']]
        result=self.compare(); row=result['conditions'][3]
        self.assertEqual(row['pending'],0)
        self.assertEqual(row['reserved_delivery_unknown_calls'],1)
        self.assertEqual(row['unknown_charge_calls'],1)
        self.assertIsNone(row['estimated_usd_per_review'])
        self.assertIsNone(row['full_metrics'])

    def test_explicit_cost_scenario_accounts_for_fallback_and_amortization(self):
        costs={'quality_floor':{'precision':0.,'recall':0.,'micro_f1':0.,'coverage':1.},
            'monthly_review_counts':[1000], 'local_models':{'pair_v1':{
                'monthly_incremental_fixed_usd':1., 'monthly_amortized_training_labeling_update_usd':1.,
                'variable_usd_per_review':.001, 'variable_cost_measured':True,
                'fallback_rate':.1, 'fallback_rate_measured':True}}}
        result=self.compare(cost_config=costs)
        row=next(r for r in result['economics']['scenarios'] if r['condition']=='pair_v1')
        self.assertAlmostEqual(row['local_total_estimated_usd'],3.2)
        self.assertEqual(row['api_only_estimated_usd'],2.)
        self.assertFalse(row['local_lower_in_supplied_scenario'])
        self.assertIsNone(result['economics']['winner'])


if __name__=='__main__':
    unittest.main()
