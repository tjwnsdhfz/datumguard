"""Run from the DatumGuard root. Synthetic IFC4 clearance screening only."""

import json
from pathlib import Path

import ifcopenshell

from datumguard.ifc_evidence import canonical_json_bytes, open_ifc_bytes, sha256_bytes
from datumguard.openbim_models import OpenBimProfile, OpenBimSourceHashes
from datumguard.openbim_rules import validate_clearance

root = Path("fixtures/openbim")
case = root / "representative"
profile = OpenBimProfile.model_validate_json((root / "virtual_fab_profile.json").read_bytes())
truth = json.loads((case / "truth.json").read_bytes())["candidates"]
baseline = sha256_bytes((case / "v0_clean.ifc").read_bytes())
ids = sha256_bytes((root / "virtual_fab_v1.ids").read_bytes())
settings = sha256_bytes(canonical_json_bytes(profile.model_dump(mode="json")))

print(f"IfcOpenShell {ifcopenshell.version} | GEO-01 maintenance envelopes")
for revision in ("v1_authorized", "v1_faulty", "v2_corrected"):
    data = (case / f"{revision}.ifc").read_bytes()
    model = open_ifc_bytes(data)
    assert model.schema == "IFC4"
    hashes = OpenBimSourceHashes(
        baseline=baseline, candidate=sha256_bytes(data), ids=ids, profile=settings
    )
    (result,), issues = validate_clearance(model, profile, hashes)
    expected = sorted(
        i["global_id_pair"] for i in truth[revision]["expected_issues"] if i["rule_id"] == "GEO-01"
    )
    assert result.evaluated_count == 96
    assert result.status == ("failed" if expected else "passed")
    assert sorted(i.entity_pair for i in issues) == expected
    print(f"{revision}: {result.evaluated_count} pairs, {len(issues)} AABB overlaps")
    for issue in issues:
        classes = sorted(model.by_guid(gid).is_a() for gid in issue.entity_pair)
        assert issue.location is not None
        print(f"  {' + '.join(classes)}: overlap center {issue.location} m")
