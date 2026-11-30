from add_project import apply_generated


def test_apply_generated_fills_only_empty_fields():
    record = {"id": "a/b", "description": "From GitHub", "topics": []}
    apply_generated(record, "Generated", ["cli", "rust"])
    assert record["description"] == "From GitHub"  # GitHub value kept
    assert record["topics"] == ["cli", "rust"]
    assert record["generated"] == ["topics"]
    # a generated field can be regenerated; marker stays unique
    apply_generated(record, None, ["cli"])
    assert record["topics"] == ["cli"] and record["generated"] == ["topics"]


def test_apply_generated_noop_without_values():
    record = {"id": "a/b", "topics": []}
    apply_generated(record, None, None)
    assert "generated" not in record
