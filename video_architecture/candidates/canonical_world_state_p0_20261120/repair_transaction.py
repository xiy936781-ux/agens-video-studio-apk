"""Atomic, fail-closed patch transactions for the canonical world-state shadow path.

Only narrow legacy presentation/action text slots are writable. Canonical facts,
entity registries, source prompts, world-state snapshots and operation identities
are always regenerated/validated and cannot be patched directly.
"""
from __future__ import annotations
import copy,hashlib,json
from canonical_world_state import WorldStateError,assert_fact_registry_unchanged
from legacy_adapter import legacy_plan_to_canonical
from rule_adapter import BLOCKING_MAPPING_CODES

class RepairTransactionError(ValueError): pass

TRANSACTION_VERSION=1
WRITABLE_SHOT_FIELDS={"visual_prompt","opening_state","closing_state","framing","camera_position","camera_movement","camera_move_type","composition"}
WRITABLE_BEAT_TEXT_FIELDS={"action","visible_result","world_state_delta"}
WRITABLE_STATE_CONTRACT_FIELDS={"character_start","character_end","prop_start","prop_end","cut_in_anchor","prop_cut_in_anchor"}
WRITABLE_HAND_FIELDS={"before","during","after"}


def canonical_json(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)

def digest(value): return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()

def make_document(legacy_plan,prompt=""):
    """Create an immutable-baseline repair document from a legacy plan."""
    plan=copy.deepcopy(legacy_plan)
    converted=legacy_plan_to_canonical(plan,prompt)
    source_prompt=str(prompt or "")
    return {"schema_version":1,"source_prompt":source_prompt,"legacy_plan":plan,
            "canonical_facts":copy.deepcopy(converted["facts"]),"beats":copy.deepcopy(converted["beats"]),
            "mapping_diagnostics":copy.deepcopy(converted["diagnostics"]),
            "validation_issues":copy.deepcopy(converted["validation"]),
            "source_prompt_sha256":digest(source_prompt),"source_plan_sha256":digest(plan)}

def _shot_rows(plan):
    shots=plan.get("shots") if isinstance(plan,dict) else None
    if not isinstance(shots,list): raise RepairTransactionError("legacy_plan_shots_missing")
    return shots

def _resolve_shot(plan,number):
    if isinstance(number,bool) or not isinstance(number,int): raise RepairTransactionError("shot_number_must_be_integer")
    matches=[x for i,x in enumerate(_shot_rows(plan),1) if isinstance(x,dict) and x.get("shot_number",i)==number]
    if len(matches)!=1: raise RepairTransactionError("shot_number_not_unique_or_missing:"+str(number))
    return matches[0]

def _stable_shot_id(shot,index):
    return str(shot.get("shot_id") or f"shot_{int(shot.get('shot_number',index)):04d}")

def _resolve_target_shot(plan,target):
    if not isinstance(target,dict) or set(target)!={"shot_id","shot_number","path"}:
        raise RepairTransactionError("target_requires_stable_shot_id_and_legacy_locator")
    matches=[]
    for i,shot in enumerate(_shot_rows(plan),1):
        if isinstance(shot,dict) and _stable_shot_id(shot,i)==target["shot_id"]:matches.append((i,shot))
    if len(matches)!=1:raise RepairTransactionError("stable_shot_id_not_unique_or_missing:"+str(target["shot_id"]))
    i,shot=matches[0]
    if shot.get("shot_number",i)!=target["shot_number"]:raise RepairTransactionError("stable_shot_id_legacy_locator_mismatch")
    return shot

def _path_tokens(path):
    if not isinstance(path,str) or not path or path.startswith("/") or path.endswith("/"):
        raise RepairTransactionError("patch_path_must_be_relative_slash_path")
    tokens=[]
    for token in path.split("/"):
        token=token.replace("~1","/").replace("~0","~")
        if not token or token in (".","..") or "[" in token or "]" in token:
            raise RepairTransactionError("invalid_patch_path_token")
        tokens.append(token)
    return tokens

def _get_parent(shot,tokens):
    node=shot
    for token in tokens[:-1]:
        if isinstance(node,list):
            if not token.isdigit(): raise RepairTransactionError("array_path_requires_numeric_index")
            index=int(token)
            if index>=len(node): raise RepairTransactionError("patch_array_index_out_of_range")
            node=node[index]
        elif isinstance(node,dict):
            if token not in node: raise RepairTransactionError("patch_path_not_found:"+token)
            node=node[token]
        else: raise RepairTransactionError("patch_path_traverses_scalar")
    return node,tokens[-1]

def _classify_path(plan,shot,tokens):
    root=tokens[0]
    if len(tokens)==1 and root in WRITABLE_SHOT_FIELDS:
        return "shot_text"
    if root=="action_steps" and len(tokens)==2 and tokens[1].isdigit():
        values=shot.get("action_steps")
        if not isinstance(values,list) or int(tokens[1])>=len(values): raise RepairTransactionError("action_step_index_out_of_range")
        return "action_step_text"
    if root=="state_contract" and len(tokens)==2 and tokens[1] in WRITABLE_STATE_CONTRACT_FIELDS:
        contract=shot.get("state_contract")
        if not isinstance(contract,dict) or not isinstance(contract.get(tokens[1]),str): raise RepairTransactionError("state_contract_text_field_missing")
        return "state_contract_text"
    if root=="action_beats" and len(tokens)==3 and tokens[1].isdigit() and tokens[2] in WRITABLE_BEAT_TEXT_FIELDS:
        rows=shot.get("action_beats")
        if not isinstance(rows,list) or int(tokens[1])>=len(rows): raise RepairTransactionError("action_beat_index_out_of_range")
        return "beat_text"
    if (root=="action_beats" and len(tokens)==7 and tokens[1].isdigit()
            and tokens[2:4]==["hand_tool_state","participants"]
            and tokens[4] and tokens[5] in ("left_hand","right_hand") and tokens[6] in WRITABLE_HAND_FIELDS):
        rows=shot.get("action_beats")
        if not isinstance(rows,list) or int(tokens[1])>=len(rows): raise RepairTransactionError("action_beat_index_out_of_range")
        actor_ids={x.get("id") for x in (plan.get("story_bible") or {}).get("characters",[]) if isinstance(x,dict)}
        if tokens[4] not in actor_ids: raise RepairTransactionError("hand_patch_actor_not_registered")
        return "hand_state_text"
    raise RepairTransactionError("patch_field_not_writable:"+"/".join(tokens))

def _get_at(shot,tokens):
    node=shot
    for token in tokens:
        if isinstance(node,list):
            if not token.isdigit() or int(token)>=len(node): raise RepairTransactionError("patch_target_not_found")
            node=node[int(token)]
        elif isinstance(node,dict):
            if token not in node: raise RepairTransactionError("patch_target_not_found:"+token)
            node=node[token]
        else: raise RepairTransactionError("patch_target_not_found")
    return copy.deepcopy(node)

def _set_at(shot,tokens,value):
    parent,key=_get_parent(shot,tokens)
    if isinstance(parent,list):
        if not key.isdigit() or int(key)>=len(parent): raise RepairTransactionError("patch_target_not_found")
        parent[int(key)]=copy.deepcopy(value)
    elif isinstance(parent,dict):
        if key not in parent: raise RepairTransactionError("patch_target_not_found:"+key)
        parent[key]=copy.deepcopy(value)
    else: raise RepairTransactionError("patch_parent_not_container")

def _path_overlap(a,b):
    aa=tuple(a);bb=tuple(b)
    return aa==bb or aa[:len(bb)]==bb or bb[:len(aa)]==aa

def _dependency_closure(plan,patch_rows):
    shots=_shot_rows(plan);ordered=[]
    for i,shot in enumerate(shots,1):
        if isinstance(shot,dict): ordered.append((shot.get("shot_number",i),i,shot))
    touched=set();beat_indexes={};reasons=[];affected_beats=set()
    for op in patch_rows:
        target=op["target"];n=target["shot_number"];tokens=_path_tokens(target["path"]);shot=_resolve_target_shot(plan,target)
        touched.add(n)
        if tokens[0]=="action_beats": beat_indexes.setdefault(n,set()).add(int(tokens[1]))
        else:
            for bi in range(len(shot.get("action_beats") or [])): affected_beats.add((n,bi))
    closure=set(touched)
    for n,indices in beat_indexes.items():
        shot=_resolve_shot(plan,n);beats=shot.get("action_beats") or []
        for bi in indices:
            affected_beats.add((n,bi))
            if bi>0: affected_beats.add((n,bi-1));reasons.append({"shot_number":n,"beat_index":bi-1,"reason":"preceding beat state dependency"})
            if bi+1<len(beats): affected_beats.add((n,bi+1));reasons.append({"shot_number":n,"beat_index":bi+1,"reason":"following beat state dependency"})
    positions=[i for n,i,row in ordered if n in touched]
    for pos in positions:
        # A cut couples the previous shot's final beat and next shot's first beat.
        for neighbor in (pos-1,pos+1):
            if 1<=neighbor<=len(shots) and isinstance(shots[neighbor-1],dict):
                row=shots[neighbor-1];number=row.get("shot_number",neighbor);closure.add(number)
                other_beats=row.get("action_beats") or []
                if other_beats:
                    bi=len(other_beats)-1 if neighbor<pos else 0
                    affected_beats.add((number,bi))
                    reasons.append({"shot_number":number,"beat_index":bi,"reason":"adjacent shot cut boundary"})
    return {"touched_shots":sorted(touched),"affected_shots":sorted(closure),
            "affected_beats":[{"shot_number":n,"beat_index":i} for n,i in sorted(affected_beats)],
            "dependency_reasons":reasons}

def _blocking_codes(converted):
    found=set()
    for row in converted.get("diagnostics") or []:
        if isinstance(row,dict) and row.get("code") in BLOCKING_MAPPING_CODES: found.add(row["code"])
    for row in converted.get("validation") or []:
        if isinstance(row,dict): found.add(row.get("rule_id"))
    return found

def _semantic_snapshot(doc):
    converted=legacy_plan_to_canonical(doc["legacy_plan"],doc.get("source_prompt",""))
    return converted

def apply_repair_transaction(document,patch):
    """Apply a batch atomically; either every target issue clears or nothing commits."""
    if not isinstance(document,dict) or document.get("schema_version")!=1: raise RepairTransactionError("repair_document_schema_invalid")
    if (not isinstance(patch,dict) or patch.get("transaction_version")!=TRANSACTION_VERSION
            or patch.get("patch_format")!="canonical_shadow_patch_v1"
            or set(patch)!={"transaction_version","patch_format","base_plan_sha256","target_issue_codes","operations"}):
        raise RepairTransactionError("patch_schema_invalid")
    baseline_plan=document.get("legacy_plan")
    if not isinstance(baseline_plan,dict): raise RepairTransactionError("legacy_plan_missing")
    if document.get("source_plan_sha256")!=digest(baseline_plan): raise RepairTransactionError("stale_or_mutated_repair_document")
    if document.get("source_prompt_sha256")!=digest(document.get("source_prompt","")): raise RepairTransactionError("source_prompt_fingerprint_mismatch")
    baseline=_semantic_snapshot(document)
    try: assert_fact_registry_unchanged(document.get("canonical_facts"),baseline["facts"])
    except WorldStateError as exc: raise RepairTransactionError(str(exc)) from exc
    if (document.get("beats")!=baseline["beats"]
            or document.get("mapping_diagnostics")!=baseline["diagnostics"]
            or document.get("validation_issues")!=baseline["validation"]):
        raise RepairTransactionError("derived_baseline_state_tampered")
    if patch.get("base_plan_sha256")!=document["source_plan_sha256"]: raise RepairTransactionError("patch_base_fingerprint_mismatch")
    rows=patch.get("operations")
    if not isinstance(rows,list) or not rows: raise RepairTransactionError("patch_operations_empty")
    targets=[];seen=[];resolved=[]
    # Validate the complete patch before touching the working copy.
    for i,op in enumerate(rows):
        if not isinstance(op,dict) or op.get("op")!="set" or set(op)!={"op","target","expected_before_sha256","value"}:
            raise RepairTransactionError(f"operation_{i}_must_be_strict_set")
        target=op.get("target")
        if not isinstance(target,dict) or set(target)!={"shot_id","shot_number","path"}: raise RepairTransactionError(f"operation_{i}_target_invalid")
        shot=_resolve_target_shot(baseline_plan,target);tokens=_path_tokens(target["path"])
        classification=_classify_path(baseline_plan,shot,tokens)
        before=_get_at(shot,tokens)
        if digest(before)!=op.get("expected_before_sha256"): raise RepairTransactionError(f"operation_{i}_precondition_failed")
        value=op.get("value")
        if classification in ("shot_text","action_step_text","state_contract_text","beat_text","hand_state_text") and not isinstance(value,str): raise RepairTransactionError(f"operation_{i}_value_must_be_text")
        if not value or (isinstance(value,str) and len(value)>12000): raise RepairTransactionError(f"operation_{i}_value_empty_or_too_large")
        for oldshot,oldtokens in seen:
            if oldshot==target["shot_id"] and _path_overlap(oldtokens,tokens): raise RepairTransactionError("overlapping_patch_targets")
        seen.append((target["shot_id"],tokens));targets.append((shot,tokens,value))
        resolved.append({"operation_index":i,"shot_number":target["shot_number"],"path":target["path"],"classification":classification,"before_sha256":digest(before),"after_sha256":digest(value)})
    target_codes=patch.get("target_issue_codes")
    if (not isinstance(target_codes,list) or not target_codes
            or any(not isinstance(x,str) or not x for x in target_codes)
            or len(set(target_codes))!=len(target_codes)):
        raise RepairTransactionError("target_issue_codes_required_and_unique")
    baseline_codes=_blocking_codes(baseline)
    missing=set(target_codes)-baseline_codes
    if missing: raise RepairTransactionError("target_issue_not_present:"+",".join(sorted(missing)))
    closure=_dependency_closure(baseline_plan,rows)
    working=copy.deepcopy(document)
    for op in rows:
        target=op["target"];shot=_resolve_target_shot(working["legacy_plan"],target)
        _set_at(shot,_path_tokens(target["path"]),op["value"])
    converted=_semantic_snapshot(working)
    try: assert_fact_registry_unchanged(document["canonical_facts"],converted["facts"])
    except WorldStateError as exc: raise RepairTransactionError(str(exc)) from exc
    after_codes=_blocking_codes(converted)
    remaining=set(target_codes)&after_codes
    if remaining:
        return {"accepted":False,"committed":False,"reason":"target_semantic_issues_remain","remaining_issue_codes":sorted(remaining),"dependency_closure":closure,"operations_checked":resolved,"before_issue_codes":sorted(baseline_codes),"after_issue_codes":sorted(after_codes),"document":copy.deepcopy(document)}
    # Also require full deterministic canonical validation, not just disappearance of labels.
    if converted.get("validation"):
        return {"accepted":False,"committed":False,"reason":"canonical_validation_failed","validation_issues":converted["validation"],"dependency_closure":closure,"operations_checked":resolved,"before_issue_codes":sorted(baseline_codes),"after_issue_codes":sorted(after_codes),"document":copy.deepcopy(document)}
    working.update({"canonical_facts":copy.deepcopy(converted["facts"]),"beats":copy.deepcopy(converted["beats"]),"mapping_diagnostics":copy.deepcopy(converted["diagnostics"]),"validation_issues":copy.deepcopy(converted["validation"]),"source_plan_sha256":digest(working["legacy_plan"])})
    return {"accepted":True,"committed":True,"overall_shadow_status":"pass" if not after_codes else "blocked","remaining_blocking_codes":sorted(after_codes),"reason":"all_target_issue_codes_cleared_and_canonical_validation_passed","dependency_closure":closure,"operations_checked":resolved,"before_issue_codes":sorted(baseline_codes),"after_issue_codes":sorted(after_codes),"document":working}


def make_set_operation(document,shot_number,path,value):
    """Build a compare-and-set operation against the current document value."""
    shot=_resolve_shot(document["legacy_plan"],shot_number);tokens=_path_tokens(path);_classify_path(document["legacy_plan"],shot,tokens)
    index=next(i for i,row in enumerate(_shot_rows(document["legacy_plan"]),1) if row is shot)
    return {"op":"set","target":{"shot_id":_stable_shot_id(shot,index),"shot_number":shot_number,"path":path},"expected_before_sha256":digest(_get_at(shot,tokens)),"value":value}


def make_patch(document,operations,target_issue_codes):
    return {"transaction_version":TRANSACTION_VERSION,"patch_format":"canonical_shadow_patch_v1","base_plan_sha256":document["source_plan_sha256"],"target_issue_codes":list(target_issue_codes),"operations":copy.deepcopy(operations)}
