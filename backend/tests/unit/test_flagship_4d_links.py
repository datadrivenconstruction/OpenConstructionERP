"""Flagship demo: every activity is linked to real model elements and the
programme is a finish-to-start sequence with one documented contradiction."""

from datetime import datetime

from app.scripts import seed_flagship as sf


def test_every_phase_links_model_elements_without_overlap():
    spec = sf._spec()
    ids = sf._phase_element_ids(spec)
    assert set(ids) == {"1", "2", "3", "4", "5"}
    assert all(ids[o] for o in ids), {o: len(v) for o, v in ids.items()}
    flat = [i for v in ids.values() for i in v]
    assert len(flat) == len(set(flat))
    # ids are the ones install_flagship gives the elements (deterministic)
    m = next(x for x in spec["models"] if x["model_format"] == "ifc")
    e = m["elements"][0]
    assert str(sf._u(m["id"], "el", e["stable_id"])) in flat


def test_dates_are_sequential_except_the_documented_logic_example():
    base = datetime(2026, 4, 1)
    ords = ["1", "2", "3", "4", "5"]
    d = sf._plan_phase_dates(base, [30, 40, 90, 50, 40], ords)
    for i in range(1, 5):
        prev_start, prev_end = d[i - 1]
        start, end = d[i]
        assert start < end
        if ords[i] == sf.LOGIC_EXAMPLE_PHASE:
            assert prev_start < start < prev_end  # roof starts before walls finish
        else:
            assert start > prev_end


def test_template_section_ordinals_match_the_link_rules():
    spec = sf._spec()
    assert [s[0] for s in sf._flagship_template(spec).sections] == [s["ordinal"] for s in spec["boq"]["sections"]]
