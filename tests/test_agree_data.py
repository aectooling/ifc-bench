"""Comparison of hand-made `data` results. No engine, build or download is involved."""
import copy
from types import SimpleNamespace

import pytest

from ifc_bench import agree, agree_data

FILE = """DATA;
#1=IFCWALL('guid','It''s, a (wall)',$,#2,.STANDARD.,.T.,0.1,(#2,#3));
#2=IFCPLACE((1.,2.),'#9');
#3=IFCPLACE((3.,4.),$);
"""
SCHEMA = SimpleNamespace(attributes={
    "IFCWALL": [None, None, None, None, ("STANDARD", "OTHER"), None, None, None],
    "IFCPLACE": [None, None]}.get)


def result() -> dict:
    return {"ok": True, "schema": "IFC4", "count": 3, "types": {"IFCWALL": 1, "IFCPLACE": 2},
            "products": [[1, "IFCWALL", "guid", "It's, a (wall)"]],
            "rows": {"1": ["IFCWALL", [["s", "guid"], ["s", "It's, a (wall)"], None, ["#", 2], ["s", "STANDARD"], ["b", True],
                                       ["r", "0.1"], ["l", [["#", 2], ["#", 3]]]]],
                     "2": ["IFCPLACE", [["l", [["r", "1.0"], ["r", "2.0"]]], ["s", "#9"]]],
                     "3": ["IFCPLACE", [["l", [["r", "3.0"], ["r", "4.0"]]], None]]}}


def compare(a: dict, b: dict, text: str = FILE) -> list[dict]:
    return list(agree_data.compare(a, b, agree_data.Source(lambda: text, agree_data.entity_types(a, b), SCHEMA)))


def test_unchanged_pair_is_equal():
    assert compare(result(), result()) == []


def test_record_is_split_at_its_own_commas():
    source = agree_data.Source(lambda: FILE, {}, None)
    assert source.arguments("1") == ["'guid'", "'It''s, a (wall)'", "$", "#2", ".STANDARD.", ".T.", "0.1", "(#2,#3)"]
    assert source.record("3") == "#3=IFCPLACE((3.,4.),$)"


def change_schema(r): r["schema"] = "IFC2X3"
def change_count(r): r["count"] = 4
def change_types(r): r["types"]["IFCPLACE"] = 1
def drop_product(r): r["products"].clear()
def rename_product(r): r["products"][0][3] = "other"
def drop_entity(r): del r["rows"]["3"]
def change_type(r): r["rows"]["3"][0] = "IFCWALL"
def drop_attribute(r): r["rows"]["3"][1].pop()
def change_text(r): r["rows"]["1"][1][1] = ["s", "It's, a wall"]
def change_real(r): r["rows"]["2"][1][0][1][1] = ["r", "2.00000000001"]
def change_reference(r): r["rows"]["1"][1][3] = ["#", 3]
def lose_list_item(r): r["rows"]["1"][1][7][1].pop()
def flip_boolean(r): r["rows"]["1"][1][5] = ["s", "F"]
def fail_to_read(r): r["rows"]["1"][1][3] = ["!", "KeyError"]


@pytest.mark.parametrize("fault, kind, attribute", [
    (change_schema, "schema", None), (change_count, "count", None), (change_types, "types", None),
    (drop_product, "product", None), (rename_product, "product", None), (drop_entity, "entity", None),
    (change_type, "type", None), (drop_attribute, "arity", None), (change_text, "value", 1), (change_real, "value", 0),
    (change_reference, "value", 3), (lose_list_item, "value", 7), (flip_boolean, "value", 5), (fail_to_read, "value", 3)])
def test_every_fault_is_caught_and_never_explained(fault, kind, attribute):
    """The real differences.toml must not excuse a fault injected into a valid file."""
    changed = result()
    fault(changed)
    reviewed = agree.Reviewed.load("data")
    for pair in ((result(), changed), (changed, result())):
        [difference] = compare(*pair)
        assert (difference["kind"], difference["attribute"]) == (kind, attribute)
        assert reviewed.explain(difference | {"file": "f", "engines": ("ifcopenshell", "slopifc-python")}) is None


def test_rounding_in_the_last_digit_is_equal():
    changed = result()
    changed["rows"]["1"][1][6] = ["r", "0.10000000000000002"]
    assert compare(result(), changed) == []


@pytest.mark.parametrize("a, b, same", [
    (["b", True], ["s", "T"], True), (["b", False], ["s", "F"], True), (["b", None], ["s", "U"], True),
    (["s", "UNKNOWN"], ["s", "U"], True), (["b", True], ["s", "F"], False), (["b", None], None, False),
    (["s", "111111110000000010101010"], ["x", "0FF00AA"], True), (["s", "101"], ["x", "15"], True),
    (["s", "101"], ["x", "14"], False)])
def test_spelling(a, b, same):
    assert agree_data.same_but_spelled(a, b) is same
    assert agree_data.same_but_spelled(b, a) is same


def only(reference_value, other_value, written: str, entity="1", index=3) -> str | None:
    """The cause given for one attribute that the two engines read differently."""
    a, b = result(), result()
    a["rows"][entity][1][index], b["rows"][entity][1][index] = reference_value, other_value
    old = agree_data.Source(lambda: FILE, {}, None).arguments(entity)[index]
    [difference] = compare(a, b, FILE.replace(f",{old},", f",{written},", 1).replace(f",{old})", f",{written})", 1))
    return difference["cause"]


def test_dangling_reference():
    assert only(None, ["!", "KeyError"], "#77") == "dangling reference"
    assert only(None, ["#", 77], "#77") == "dangling reference"
    assert only(["l", [["#", 2]]], ["!", "KeyError"], "(#2,#77)", index=7) == "dangling reference"
    assert only(["l", []], ["!", "KeyError"], "(#2,#77)", index=7) is None  # the reference lost #2 as well
    assert only(None, ["#", 2], "#77") is None  # nothing in the file says #2


def test_enumeration_value():
    assert only(None, ["s", "ODD"], ".ODD.", index=4) == "invalid enumeration value"
    assert only(None, ["s", "OTHER"], ".OTHER.", index=4) is None  # valid, so the reference should have it
    assert only(None, ["s", "ODD"], ".OTHER.", index=4) is None  # not what the file says


def test_type_outside_the_schema():
    a, b = result(), result()
    text = FILE.replace("#3=IFCPLACE", "#3=IFCNEW")
    b["rows"]["3"][0], b["types"] = "IFCNEW", {"IFCWALL": 1, "IFCPLACE": 1, "IFCNEW": 1}
    del a["rows"]["3"]
    a["types"], a["count"] = {"IFCWALL": 1, "IFCPLACE": 1}, 2
    a["rows"]["1"][1][7] = ["l", [["#", 2]]]
    found = {d["kind"]: d["cause"] for d in compare(a, b, text)}
    assert found == {"count": "unknown type", "types": "unknown type", "value": "reference to unknown type", "entity": "unknown type"}


def test_rejecting_a_file():
    good, bad = {"ok": True}, {"ok": False, "error": "no"}
    assert agree_data.compare_open(good, good) is None
    assert agree_data.compare_open(bad, bad) is None
    assert agree_data.compare_open(good, bad)["other"] == "no"


def test_a_binding_that_rejects_what_another_opens():
    opens, rejects = {"ok": True, "error": None}, {"ok": False, "error": "unsupported"}
    [difference] = agree_data.compare_bindings({"slopifc-python": opens, "slopifc-wasm": rejects})
    assert difference["engines"] == ("slopifc-python", "slopifc-wasm") and difference["other"] == "unsupported"
    agree_data.mark_failing([difference])
    assert difference["fails"]
    assert agree_data.compare_bindings({"slopifc-python": rejects, "slopifc-wasm": rejects}) == []


def test_slopifc_fails_unless_another_engine_agrees_with_it():
    def difference(engine, other):
        return {"kind": "value", "id": 1, "entity": "IFCWALL", "attribute": 1, "other": other, "engines": ("ifcopenshell", engine)}

    alone = [difference("slopifc-python", "'a'"), difference("slopifc-wasm", "'a'"), difference("web-ifc", "'b'")]
    agree_data.mark_failing(alone)
    assert [d["fails"] for d in alone] == [True, True, False]
    backed = [difference("slopifc-python", "'a'"), difference("web-ifc", "'a'")]
    agree_data.mark_failing(backed)
    assert [d["fails"] for d in backed] == [False, False]


ENTRY = {"id": "x", "command": "data", "engines": ["ifcopenshell", "slopifc-*"], "kind": "value", "entity": "IFCWALL*",
         "reason": "because", "verdict": "convention"}
DIFFERENCE = {"engines": ("ifcopenshell", "slopifc-wasm"), "kind": "value", "entity": "IFCWALLTYPE", "file": "a"}


def test_an_entry_matches_only_what_it_describes():
    explain = lambda **change: agree.Reviewed([ENTRY], "data").explain(DIFFERENCE | change)
    assert explain() == "x"
    assert explain(entity="IFCSLAB") is None
    assert explain(kind="type") is None
    assert explain(engines=("ifcopenshell", "web-ifc")) is None
    assert explain(engines=("slopifc-python", "slopifc-wasm")) is None
    assert agree.Reviewed([ENTRY], "geometry").explain(DIFFERENCE) is None
    by_id = agree.Reviewed([ENTRY | {"ids": [7, 8]}], "data")
    assert [by_id.explain(DIFFERENCE | {"id": i}) for i in (7, 8, 9, None)] == ["x", "x", None, None]


def test_counts_and_stale_entries():
    reviewed = agree.Reviewed([ENTRY, ENTRY | {"id": "unused", "entity": "IFCDOOR"}], "data")
    groups = agree.Groups(reviewed, ("explained", "kind", "engines"))
    for name in "ab":
        groups.add(DIFFERENCE | {"file": name, "fails": False, "explained": reviewed.explain(DIFFERENCE)})
    [group] = groups.result()
    assert (group["count"], group["files"], len(group["examples"])) == (2, 2, 2)
    assert reviewed.stale() == ["unused"]


@pytest.mark.parametrize("change", [{"verdict": "fine"}, {"reason": None}, {"kind": None, "entity": None}])
def test_a_bad_entry_is_refused(change):
    entry = {k: v for k, v in (ENTRY | change).items() if v is not None}
    with pytest.raises(SystemExit):
        agree.Reviewed([entry], "data")


def test_inputs_are_not_modified():
    a, b = result(), result()
    before = copy.deepcopy((a, b))
    compare(a, b)
    assert (a, b) == before
