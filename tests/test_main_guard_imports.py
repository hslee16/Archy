"""An import that runs only as a script cannot close an import-time cycle (#1941)."""

from __future__ import annotations

import pytest

from archy.parser import parse_source

GUARD = 'if __name__ == "__main__":'


@pytest.mark.parametrize(
    ("source", "deferred"),
    [
        (f"{GUARD}\n    import x\n", True),
        (f"{GUARD} import x\n", True),
        ("if '__main__' == __name__:\n    from x import y\n", True),
        (f"{GUARD}\n    if y:\n        import x\n", True),
        (f"if y:\n    {GUARD}\n        import x\n", True),
        (f"{GUARD}\n    pass\nelse:\n    import x\n", False),
        (f"{GUARD}\n    pass\nelif y:\n    import x\n", False),
        ('if __name__ != "__main__":\n    import x\n', False),
        ('if __name__ == "__main__" or y:\n    import x\n', False),
        (f"{GUARD}\n    pass\nimport x\n", False),
    ],
)
def test_only_the_guard_body_is_deferred(source: str, deferred: bool) -> None:
    (ref,) = parse_source(source.encode()).imports

    assert ref.deferred is deferred
