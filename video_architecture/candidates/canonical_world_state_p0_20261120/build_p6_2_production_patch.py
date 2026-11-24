from __future__ import annotations
import difflib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
CANDIDATE=Path(__file__).resolve().parent
server=(ROOT/'server.py').read_text(encoding='utf-8')
sink_path=CANDIDATE/'shadow_sink.py'
sink=sink_path.read_text(encoding='utf-8')
old='''                p6_enabled = shadow_config.get("ai_director_p6_shadow_enabled") is True
                p6_1_enabled = shadow_config.get("ai_director_p6_1_shadow_enabled") is True
                validators = []
                if p6_enabled or p6_1_enabled:
                    # P6.1 always runs beside P6 so every sample has a comparable baseline.
                    try:
                        from video_architecture.candidates.canonical_world_state_p0_20261120.offline_pipeline_p6 import run_legacy_plan_p6
                        validators.append(("p6", run_legacy_plan_p6))
                    except Exception:
                        pass
                    if p6_1_enabled:
                        try:
                            from video_architecture.candidates.canonical_world_state_p0_20261120.offline_pipeline_p6_1 import run_legacy_plan_p6_1
                            validators.append(("p6_1", run_legacy_plan_p6_1))
                        except Exception:
                            pass
                else:
                    validators.append(("p4_legacy", None))
'''
new='''                p6_enabled = shadow_config.get("ai_director_p6_shadow_enabled") is True
                p6_1_enabled = shadow_config.get("ai_director_p6_1_shadow_enabled") is True
                p6_2_enabled = shadow_config.get("ai_director_p6_2_shadow_enabled") is True
                validators = []
                if p6_enabled or p6_1_enabled or p6_2_enabled:
                    # P6 is the common baseline; P6.2 always includes P6.1 as its control.
                    try:
                        from video_architecture.candidates.canonical_world_state_p0_20261120.offline_pipeline_p6 import run_legacy_plan_p6
                        validators.append(("p6", run_legacy_plan_p6))
                    except Exception:
                        pass
                    if p6_1_enabled or p6_2_enabled:
                        try:
                            from video_architecture.candidates.canonical_world_state_p0_20261120.offline_pipeline_p6_1 import run_legacy_plan_p6_1
                            validators.append(("p6_1", run_legacy_plan_p6_1))
                        except Exception:
                            pass
                    if p6_2_enabled:
                        try:
                            from video_architecture.candidates.canonical_world_state_p0_20261120.offline_pipeline_p6_2 import run_legacy_plan_p6_2
                            validators.append(("p6_2", run_legacy_plan_p6_2))
                        except Exception:
                            pass
                else:
                    validators.append(("p4_legacy", None))
'''
assert server.count(old)==1
server2=server.replace(old,new)
response_old='''                               "ai_director_p6_1_shadow_enabled": c.get("ai_director_p6_1_shadow_enabled") is True})'''
response_new='''                               "ai_director_p6_1_shadow_enabled": c.get("ai_director_p6_1_shadow_enabled") is True,
                               "ai_director_p6_2_shadow_enabled": c.get("ai_director_p6_2_shadow_enabled") is True})'''
assert server2.count(response_old)==2
server2=server2.replace(response_old,response_new)
validation_old='''            if "ai_director_p6_1_shadow_enabled" in d and not isinstance(d["ai_director_p6_1_shadow_enabled"], bool):
                return self.sendj({"error": "ai_director_p6_1_shadow_enabled 必须是布尔值"}, 400)
'''
validation_new=validation_old+'''            if "ai_director_p6_2_shadow_enabled" in d and not isinstance(d["ai_director_p6_2_shadow_enabled"], bool):
                return self.sendj({"error": "ai_director_p6_2_shadow_enabled 必须是布尔值"}, 400)
'''
assert server2.count(validation_old)==1
server2=server2.replace(validation_old,validation_new)
persist_old='''                if "ai_director_p6_1_shadow_enabled" in d:
                    current["ai_director_p6_1_shadow_enabled"] = d["ai_director_p6_1_shadow_enabled"]
'''
persist_new=persist_old+'''                if "ai_director_p6_2_shadow_enabled" in d:
                    current["ai_director_p6_2_shadow_enabled"] = d["ai_director_p6_2_shadow_enabled"]
'''
assert server2.count(persist_old)==1
server2=server2.replace(persist_old,persist_new)
sink_old='''    if validator_profile not in ("p4_legacy", "p6", "p6_1"):
'''
sink_new='''    if validator_profile not in ("p4_legacy", "p6", "p6_1", "p6_2"):
'''
assert sink.count(sink_old)==1
sink2=sink.replace(sink_old,sink_new)
patch=''.join(difflib.unified_diff(server.splitlines(True),server2.splitlines(True),fromfile='a/server.py',tofile='b/server.py'))
patch+=''.join(difflib.unified_diff(sink.splitlines(True),sink2.splitlines(True),fromfile='a/video_architecture/candidates/canonical_world_state_p0_20261120/shadow_sink.py',tofile='b/video_architecture/candidates/canonical_world_state_p0_20261120/shadow_sink.py'))
out=CANDIDATE/'P6_2_PRODUCTION_SHADOW_INTEGRATION.patch'
out.write_text(patch,encoding='utf-8')
print('PATCH',out,'bytes',len(patch.encode()),'diff_lines',len(patch.splitlines()),'config_fields',server2.count('ai_director_p6_2_shadow_enabled'),'sink_allowlist', '"p6_2"' in sink2)
