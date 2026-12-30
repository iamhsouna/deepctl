from deepconnect.geo import (
    find_region_for_country,
    label_for,
    resolve_country,
    search_locations,
)


def test_resolve_exact_code():
    loc = resolve_country("FR")
    assert loc is not None
    assert loc.country_code == "FR"
    assert loc.region_code == "EUW"
    assert loc.country_name == "France"


def test_resolve_us_subregions():
    loc = resolve_country("us west")
    assert loc is not None
    assert loc.country_code == "UB"
    assert loc.region_code == "AMN"
    assert loc.country_name == "US West"

    loc_se = resolve_country("UF")
    assert loc_se is not None
    assert loc_se.country_name == "US Southeast"


def test_resolve_aliases_and_fuzzy_names():
    assert resolve_country("uk").country_code == "GB"
    assert resolve_country("uae").country_code == "AE"
    assert resolve_country("france").country_code == "FR"
    assert resolve_country("germany").country_code == "DE"
    assert resolve_country("nonexistent_place_xyz") is None


def test_labels_and_search():
    assert label_for("ZZ") == "None / Default"
    assert label_for("LL") == "Direct Access"
    assert label_for("TG") == "Togo"
    assert label_for("TK") == "Tokelau"
    assert find_region_for_country("JP") == "ASE"
    results = search_locations("united")
    codes = {r.country_code for r in results}
    assert "US" in codes
    assert "GB" in codes
    assert "AE" in codes
