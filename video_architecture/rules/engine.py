"""Deterministic, data-driven rule registry and execution engine."""
from __future__ import annotations
import copy, json
from pathlib import Path
from typing import Callable
from .builtins import BUILTIN_RULES

_ROOT=Path(__file__).resolve().parent
_SEVERITIES={"info","warning","error","critical"}

class RuleEngineError(ValueError): pass

class RuleEngine:
    def __init__(self, validators: dict[str,Callable] | None=None, rule_sets_path: str | Path | None=None):
        self.validators=dict(BUILTIN_RULES if validators is None else validators)
        path=Path(rule_sets_path) if rule_sets_path else _ROOT/"rule_sets.json"
        try: data=json.loads(path.read_text(encoding="utf-8"))
        except (OSError,json.JSONDecodeError) as exc: raise RuleEngineError("cannot_load_rule_sets") from exc
        if not isinstance(data,dict) or data.get("schema_version")!=1 or not isinstance(data.get("rule_sets"),list):
            raise RuleEngineError("invalid_rule_set_registry")
        raw_sets={}
        for row in data["rule_sets"]:
            if not isinstance(row,dict): raise RuleEngineError("invalid_rule_set")
            rid=row.get("rule_set_id")
            if not isinstance(rid,str) or not rid or rid in raw_sets: raise RuleEngineError("invalid_or_duplicate_rule_set_id")
            raw_sets[rid]=copy.deepcopy(row)
        self.rule_sets={}
        resolving=set()
        def resolve(rid):
            if rid in self.rule_sets: return self.rule_sets[rid]
            if rid in resolving: raise RuleEngineError("rule_set_inheritance_cycle")
            if rid not in raw_sets: raise RuleEngineError("unknown_parent_rule_set")
            resolving.add(rid); row=raw_sets[rid]
            parent_id=row.get("extends")
            merged=[]
            if parent_id:
                parent=resolve(parent_id)
                merged=copy.deepcopy(parent["rules"])
            rules=row.get("rules")
            if not isinstance(rules,list): raise RuleEngineError("rule_set_requires_rules")
            positions={item["rule_id"]:i for i,item in enumerate(merged)}
            for item in rules:
                if not isinstance(item,dict) or item.get("rule_id") not in self.validators: raise RuleEngineError("unknown_rule_id")
                rule_id=item["rule_id"]
                if item.get("severity","error") not in _SEVERITIES: raise RuleEngineError("invalid_rule_severity")
                if not isinstance(item.get("enabled",True),bool) or not isinstance(item.get("parameters",{}),dict): raise RuleEngineError("invalid_rule_configuration")
                if rule_id in positions: merged[positions[rule_id]]=copy.deepcopy(item)
                else: positions[rule_id]=len(merged); merged.append(copy.deepcopy(item))
            merged=self._order_rules(merged)
            resolved={"rule_set_id":rid,"description":row.get("description",""),"rules":merged}
            self.rule_sets[rid]=resolved; resolving.remove(rid)
            return resolved
        for rid in raw_sets: resolve(rid)

    @staticmethod
    def _order_rules(rules):
        by_id={item["rule_id"]:item for item in rules}
        for item in rules:
            deps=item.get("depends_on",[])
            if not isinstance(deps,list) or any(not isinstance(dep,str) or dep not in by_id for dep in deps):
                raise RuleEngineError("rule_has_unknown_dependency")
            if item["rule_id"] in deps or len(deps)!=len(set(deps)):
                raise RuleEngineError("rule_has_invalid_dependency")
        ordered=[]; visiting=set(); visited=set()
        def visit(rule_id):
            if rule_id in visiting: raise RuleEngineError("rule_dependency_cycle")
            if rule_id in visited: return
            visiting.add(rule_id)
            for dep in by_id[rule_id].get("depends_on",[]): visit(dep)
            visiting.remove(rule_id); visited.add(rule_id); ordered.append(by_id[rule_id])
        for item in rules: visit(item["rule_id"])
        return ordered

    def evaluate(self, project: dict, rule_set_id: str="universal_video_v1", overrides: dict | None=None, context: dict | None=None) -> dict:
        if not isinstance(project,dict): raise RuleEngineError("project_must_be_object")
        if rule_set_id not in self.rule_sets: raise RuleEngineError("unknown_rule_set")
        overrides=overrides or {}
        if not isinstance(overrides,dict): raise RuleEngineError("invalid_rule_overrides")
        configured={x["rule_id"]:x for x in self.rule_sets[rule_set_id]["rules"]}
        if set(overrides)-set(configured): raise RuleEngineError("override_for_unregistered_rule")
        issues=[]; executed=[]; skipped=[]
        for rule_id,base in configured.items():
            cfg=copy.deepcopy(base); override=overrides.get(rule_id,{})
            if not isinstance(override,dict): raise RuleEngineError("invalid_rule_override")
            if "enabled" in override:
                if not isinstance(override["enabled"],bool): raise RuleEngineError("invalid_rule_override_enabled")
                cfg["enabled"]=override["enabled"]
            if "severity" in override:
                if override["severity"] not in _SEVERITIES: raise RuleEngineError("invalid_rule_override_severity")
                cfg["severity"]=override["severity"]
            if "parameters" in override:
                if not isinstance(override["parameters"],dict): raise RuleEngineError("invalid_rule_override_parameters")
                cfg["parameters"].update(copy.deepcopy(override["parameters"]))
            if not cfg.get("enabled",True):
                skipped.append(rule_id); continue
            parameters=copy.deepcopy(cfg.get("parameters",{})); parameters["__context__"]=copy.deepcopy(context or {})
            try: found=self.validators[rule_id](project,parameters)
            except Exception as exc: raise RuleEngineError("rule_execution_failed:"+rule_id) from exc
            if not isinstance(found,list): raise RuleEngineError("rule_must_return_issue_list:"+rule_id)
            for row in found:
                if not isinstance(row,dict): raise RuleEngineError("invalid_rule_issue:"+rule_id)
                item=copy.deepcopy(row); item["severity"]=cfg.get("severity","error")
                issues.append(item)
            executed.append(rule_id)
        order={rid:i for i,rid in enumerate(configured)}
        issues.sort(key=lambda x:(order.get(x.get("rule_id"),999),str(x.get("entity_id")),str(x.get("field_path")),str(x.get("issue_id"))))
        errors=sum(x["severity"] in ("error","critical") for x in issues)
        warnings=sum(x["severity"]=="warning" for x in issues)
        return {"rule_set_id":rule_set_id,"status":"blocked" if errors else "pass","rules_executed":executed,
                "rules_skipped":skipped,"issue_count":len(issues),"error_count":errors,
                "warning_count":warnings,"issues":issues}

_DEFAULT_ENGINE=None
def evaluate_project(project: dict, rule_set_id: str="universal_video_v1", overrides: dict | None=None, context: dict | None=None) -> dict:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None: _DEFAULT_ENGINE=RuleEngine()
    return _DEFAULT_ENGINE.evaluate(project,rule_set_id,overrides,context)
