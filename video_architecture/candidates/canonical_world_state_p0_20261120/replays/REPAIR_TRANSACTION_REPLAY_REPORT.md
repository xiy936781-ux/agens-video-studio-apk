# P2 repair transaction replay

- Mode: offline / read-only; no provider, vision or video calls.
- Historical source task snapshots were not edited.

## Task `972ea1d20ac74a768a22953fa123f9e7`
- Target issue: `legacy.target_side_lower_priority_conflict`
- Transaction: accepted=False, committed=False, reason=`target_semantic_issues_remain`
- Remaining issue codes: `["legacy.target_side_lower_priority_conflict"]`
- Overall shadow status: `blocked`
- Story Bible write attempt: `patch_field_not_writable:story_bible/story_beats/0/action`
- Source snapshot unchanged: `True` (cce5d939022c029ebc7d610393e2b6e37e7a5ca30834c4e984cdc942fa27838e)

## Task `3f29a353810c46379f00c9165c0e9f75`
- Target issue: `legacy.target_side_unresolved`
- Transaction: accepted=False, committed=False, reason=`target_semantic_issues_remain`
- Remaining issue codes: `["legacy.target_side_unresolved"]`
- Overall shadow status: `blocked`
- Story Bible write attempt: `patch_field_not_writable:story_bible/story_beats/0/action`
- Source snapshot unchanged: `True` (c2742376985277ca05cb407e4cb0f6ec0aa944f64bbce13223d1481fcc2ba5ff)

## Interpretation

The probes intentionally make a single narrow presentation patch. They are expected to roll back because one edit cannot clear the full set of derived side claims, and because an unresolved canonical side cannot be invented by changing camera/shot prose. A successful commit requires all explicitly targeted semantic blockers to disappear while the immutable fact registry and full canonical timeline remain valid.
