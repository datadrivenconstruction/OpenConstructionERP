"""Packages carrying groups.json, scope.json and the optional layers / classification columns pass intake."""

from __future__ import annotations

import json
import uuid

from app.modules.design.intake import Limits, verify_package
from app.modules.design.revisions import element_properties

from .ddcrev import example_rows, package

LAYERS = [{"function": "structure", "material": "concrete C30/37", "thickness_m": 0.2, "area_m2": 4.0}]


def _limits() -> Limits:
    return Limits(max_unpacked=200_000_000, max_json=5_000_000, max_glb_json=5_000_000, max_rows=100_000)


def test_groups_scope_and_layer_columns_are_accepted(tmp_path):
    project = uuid.uuid4()
    rows = example_rows()
    for r in rows:
        r["layers"] = json.dumps(LAYERS)
        r["classification"] = json.dumps({"din276": "331"})
    groups = {"schema": "ddc-groups/1", "groups": [{"type_key": rows[0]["type_key"], "count": 1}]}

    def roles(m):
        for f in m["files"]:
            if f["path"] == "groups.json":
                f["role"] = "groups"
            if f["path"] == "scope.json":
                f["role"] = "scope"

    data, _m = package(
        project,
        rows,
        files={"groups.json": json.dumps(groups).encode(), "scope.json": b'{"schema":"scope/1"}'},
        manifest_edit=roles,
    )
    pkg_path = tmp_path / "rev.ddcrev"
    pkg_path.write_bytes(data)
    pkg = verify_package(pkg_path, tmp_path / "work", project_id=str(project), limits=_limits())
    assert pkg.roles["groups"] == "groups.json"
    assert pkg.roles["scope"] == "scope.json"
    first = next(iter(pkg.rows()))
    props = element_properties(first)
    assert props["layers"] == LAYERS
    assert props["classification"] == {"din276": "331"}
