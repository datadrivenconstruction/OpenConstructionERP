"""The encoder install is installation-wide, so it is admin only."""

from app.modules.ai_estimator.router import router


def _deps(path: str, method: str) -> list[object]:
    for r in router.routes:
        if r.path.endswith(path) and method in r.methods:
            return [d.call for d in r.dependant.dependencies]
    raise AssertionError(path)


def test_install_is_gated_by_the_admin_role() -> None:
    calls = _deps("/embedding-model/install", "POST")
    assert any(type(c).__name__ == "RequireRole" and c.required == "admin" for c in calls)
