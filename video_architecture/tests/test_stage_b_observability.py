"""Stage B exact-input and shadow-storage tests; all files are temporary."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from video_architecture.observability.stage_b import build_stage_b_observation, write_observation


def sha(data):
    if isinstance(data, str): data=data.encode()
    return hashlib.sha256(data).hexdigest()


class StageBTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="stage-b-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.data=self.root/'data'; self.out=self.root/'outputs'
        (self.out/'segments'/'lv_1234567890').mkdir(parents=True)
        (self.data/'video_architecture_shadow'/'stage_a').mkdir(parents=True)
        self.job_id='lv_1234567890'; self.project_id='project_'+self.job_id
        self.urls=['https://provider.example/v/one.mp4','https://provider.example/v/vid-1.mp4']
        self.parents={"long":True,"merge_status":"merged","merged_size":7,
            "merged_file":str(self.out/'merged.mp4'),"merged_edit_sha256":"fingerprint-1",
            "segments":[
              {"index":0,"status":"succeeded","video_id":"vid-0","url":self.urls[0]},
              {"index":1,"status":"succeeded","video_id":"vid-1","url":self.urls[1]}]}
        self.plan={"ok":True,"fingerprint":"fingerprint-1","total_duration":20.0,"items":[
            {"seg_index":0,"source_id":"vid-0","start":0.0,"end":10.0,"duration":10.0,"url":self.urls[0]},
            {"seg_index":1,"source_id":"vid-1","start":0.0,"end":10.0,"duration":10.0,"url":self.urls[1]}]}
        self.stage_a={"job_id":self.job_id,"project_id":self.project_id,"observation_id":"a"*24,
            "source_jobs_json_sha256":"jobs-hash","project_sha256":"project-hash",
            "canonical_segment_ids":["shot_0001","shot_0002"],"quality_records":{}}
        for i in range(2):
            p=self.out/'segments'/self.job_id/f'seg_{i:02d}.mp4'; p.write_bytes(f'video-{i}'.encode())
        (self.out/'merged.mp4').write_bytes(b'merged')
        self.parents['merged_size']=len(b'merged')

    def build(self, **kwargs):
        env={"AGNES_DATA_DIR":str(self.data),"AGNES_OUTPUT_DIR":str(self.out)}
        with patch.dict(os.environ,env):
            return build_stage_b_observation(self.root,self.job_id,self.parents,self.stage_a,
                                             kwargs.get('plan',self.plan),kwargs.get('jobs_hash','jobs-hash'))

    def test_exact_timeline_order_and_fingerprint_are_recorded_without_provider_fetch(self):
        result=self.build()
        self.assertEqual(result['legacy_merge']['selected_canonical_segment_ids'],
                         ['shot_0001','shot_0002'])
        self.assertTrue(result['legacy_merge']['current_plan_matches_last_merge'])
        self.assertTrue(result['input_hash_coverage']['complete'])
        self.assertEqual(result['input_hash_coverage']['local_cache_hash_count'],2)
        self.assertEqual(result['existing_merged_output']['sha256'],sha(b'merged'))
        self.assertEqual(result['scope']['provider_downloads'],0)
        self.assertFalse(result['p5_merge']['allowed'])
        self.assertTrue(result['merge_gate_comparison']['legacy_gate_allows_current_merge'])
        self.assertFalse(result['merge_gate_comparison']['p5_gate_allows_current_merge'])
        self.assertFalse(result['merge_gate_comparison']['same_current_decision'])

    def test_missing_local_cache_blocks_exact_input_hash_coverage(self):
        (self.out/'segments'/self.job_id/'seg_01.mp4').unlink()
        result=self.build()
        self.assertFalse(result['input_hash_coverage']['complete'])
        self.assertEqual(result['input_hash_coverage']['missing_local_cache_segment_ids'],['shot_0002'])
        self.assertIn('selected_segments_missing_local_cache',result['findings'])

    def test_provider_task_proxy_cache_fills_missing_segment_cache(self):
        (self.out/'segments'/self.job_id/'seg_01.mp4').unlink()
        proxy_dir=self.out/'proxy'; proxy_dir.mkdir()
        (proxy_dir/'vid-1.mp4').write_bytes(b'video-1')
        result=self.build()
        self.assertTrue(result['input_hash_coverage']['complete'])
        self.assertEqual(result['input_hash_coverage']['local_cache_hash_count'],2)
        second=result['legacy_merge']['selected_segments'][1]
        self.assertEqual(second['local_cache_origin'],'provider_task_proxy_cache')
        self.assertEqual(second['local_cache_path_relative_to_output_root'],'proxy/vid-1.mp4')
        self.assertEqual(second['local_cache_sha256'],sha(b'video-1'))

    def test_proxy_cache_must_match_source_url_basename(self):
        (self.out/'segments'/self.job_id/'seg_01.mp4').unlink()
        proxy_dir=self.out/'proxy'; proxy_dir.mkdir()
        (proxy_dir/'wrong-id.mp4').write_bytes(b'video-1')
        result=self.build()
        self.assertFalse(result['input_hash_coverage']['complete'])
        self.assertEqual(result['input_hash_coverage']['missing_local_cache_segment_ids'],['shot_0002'])

    def test_stale_merge_fingerprint_is_recorded_as_finding(self):
        self.parents['merged_edit_sha256']='old-fingerprint'
        result=self.build()
        self.assertFalse(result['legacy_merge']['current_plan_matches_last_merge'])
        self.assertIn('current_timeline_fingerprint_differs_from_last_merge',result['findings'])

    def test_source_id_or_url_mismatch_fails_closed(self):
        self.plan['items'][0]['source_id']='wrong-id'
        result=self.build()
        self.assertIn('merge_plan_source_id_mismatch',result['findings'])

    def test_stage_a_from_different_jobs_snapshot_is_rejected_as_finding(self):
        result=self.build(jobs_hash='new-jobs-hash')
        self.assertIn('jobs_store_changed_since_stage_a',result['findings'])

    def test_same_core_observation_with_new_timestamp_reuses_existing_file(self):
        with patch.dict(os.environ,{"AGNES_DATA_DIR":str(self.data),"AGNES_OUTPUT_DIR":str(self.out)}):
            first=self.build()
            second={**first,"observed_at":"2099-01-01T00:00:00+00:00"}
            one=write_observation(self.root,first)
            two=write_observation(self.root,second)
        self.assertEqual(one,two)

    def test_shadow_observation_storage_is_private_and_idempotent(self):
        with patch.dict(os.environ,{"AGNES_DATA_DIR":str(self.data)}):
            result=self.build()
            one=write_observation(self.root,result); two=write_observation(self.root,result)
        self.assertEqual(one,two)
        self.assertEqual(one.stat().st_mode & 0o777,0o600)
        self.assertEqual(one.parent.stat().st_mode & 0o777,0o700)
        self.assertEqual(json.loads(one.read_text())['observation_id'],result['observation_id'])

if __name__=='__main__': unittest.main()
