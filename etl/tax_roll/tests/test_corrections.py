"""421-a flags, condo units, condo billing lots, sale flags, ZIP cleaning and the condo index."""

import pandas as pd

from pipeline import config
from pipeline.stage2_clean import classify_sales, clean_zip, is_421a_code
from pipeline.stage3_join import aggregate_condo_buildings, condo_billing_lots, fill_from_billing_lots, resolve_units
from pipeline.stage5_output import sale_tax_share
from pipeline.utils import load_nta_crosswalk


def test_421a_codes_come_from_exemptions():
    codes = pd.Series(["5110", "5114-C", "5121", "5111", "1925L", "5124", "5134", "1017", None])
    assert is_421a_code(codes).tolist() == [True, True, True, False, False, False, False, False, False]


def test_clean_zip():
    zips = pd.Series(["10001", "11354-4000", "0", "00000", "12345", "", None, " 11201 "])
    assert clean_zip(zips).tolist() == ["10001", "11354", "", "", "", "", "", "11201"]


def test_condo_apartment_lot_is_one_unit():
    core = pd.DataFrame({
        "bldg_class": ["R4", "R4", "R5", "R9", "D1", "C1", "R4"],
        "condo_no": ["100001", "100001", "100001", "100001", "", "", ""],
        "units_res": [None, None, None, None, 50, 0, None],
        "hpd_units": [None, 278, None, 54, 60, 8, None],
    })
    units, source = resolve_units(core)
    assert units.fillna(0).tolist() == [1, 1, 0, 54, 50, 8, 0]
    assert source.tolist() == ["condo_unit", "condo_unit", "unknown", "hpd", "pluto", "hpd", "unknown"]


def test_condo_billing_lots_use_the_roll_condo_number():
    pluto = pd.DataFrame({
        "bbl": ["1010907501", "3000017502", "1000010001", "2000017501"],
        "condo_no": ["2589", "77", "5", ""],
        "units_res": [1166, 10, 1, 4], "units_total": [1170, 11, 1, 4], "res_area": [1, 2, 3, 4],
    })
    out = condo_billing_lots(pluto).set_index("billing_bbl")["condo_no"].to_dict()
    assert out == {"1010907501": "102589", "3000017502": "300077"}


def test_unit_lot_takes_location_from_the_billing_lot_on_its_block():
    pluto = pd.DataFrame({
        "bbl": ["2039377501", "2039387501"], "condo_no": ["9", "9"], "units_res": 1, "units_total": 1, "res_area": 1,
        "latitude": [40.1, 40.2], "longitude": [-73.1, -73.2], "ct2020": ["000100", "000200"],
        "cd": "209", "council_district": "18", "zoning_district": "R6",
    })
    blank = {c: None for c in ("latitude", "longitude", "ct2020", "cd", "council_district", "zoning_district")}
    core = pd.DataFrame([
        {"bbl": "2039381001", "condo_no": "200009", **blank},
        {"bbl": "2039991001", "condo_no": "200009", **blank},
        {"bbl": "2000010001", "condo_no": "", **blank, "latitude": 40.9, "ct2020": "000900"},
    ])
    out = fill_from_billing_lots(core, pluto)
    assert out["latitude"].tolist() == [40.2, 40.1, 40.9]
    assert out["ct2020"].tolist() == ["000200", "000100", "000900"]


def _condo_core():
    rows = [("1000011001", "100001", "RR", "605 WEST LLC"), ("1000011002", "100001", "R5", "X HOUSING DEV FUND CORP"),
            ("1000021001", "100002", "R4", "A"), ("1000021002", "100002", "R4", "B"), ("1000021003", "100002", "RP", "B"),
            ("1000031001", "100003", "RB", "OFFICE LLC"), ("1000031002", "100003", "RK", "SHOP LLC")]
    core = pd.DataFrame(rows, columns=["bbl", "condo_no", "bldg_class", "owner"])
    for c in ("cur_market_total", "cur_actual_assessed", "cur_taxable_assessed", "total_exempt_value",
              "total_abatement_amount", "latitude", "longitude", "year_built"):
        core[c] = 1
    return core.assign(full_address="1 X STREET", borough=1, has_421a=False, has_j51=False)


def test_condo_building_units_are_apartments_not_lots():
    billing = pd.DataFrame({"billing_bbl": ["1000017501", "1000027501"], "condo_no": ["100001", "100002"], "units_res": [1166, 0]})
    out = aggregate_condo_buildings(_condo_core(), billing=billing).set_index("condo_no")
    assert out["total_units"].to_dict() == {"100001": 1166, "100002": 2, "100003": 0}
    assert out["units_source"].to_dict() == {"100001": "pluto", "100002": "unit_lots", "100003": "none"}
    assert out["has_hdfc_lot"].to_dict() == {"100001": True, "100002": False, "100003": False}


def test_package_sales_and_transfer_codes():
    sales = pd.DataFrame({
        "bbl": ["1000010001", "1000010002", "1000010003", "1000020001", "1000020001"],
        "sale_price": [5e6, 5e6, 5e6, 4e5, 4e5],
        "sale_date": ["2026-01-02", "2026-01-02", "2026-01-03", "2026-01-02", "2026-01-02"],
        "building_class_at_sale": ["D1", "D1", "D1", "D4", "D4"],
    })
    out = classify_sales(sales, pd.Series(["A", "A", "A", "A", "J"]), pd.Series([None, "O", None, None, None]))
    assert out["sale_lot_count"].tolist() == [2, 2, 1, 1, 1]
    assert out["sale_scope"].tolist() == ["multi_lot", "multi_lot", "lot", "coop_unit", "coop_unit"]
    assert out["sale_arms_length"].tolist() == [1, 0, 1, 1, 0]


def test_sale_tax_share_ignores_package_sales():
    core = pd.DataFrame({
        "property_type": "condo", "taxclass": "2", "sale_scope": ["lot"] * 100 + ["multi_lot"] * 100,
        "sale_arms_length": 1, "sale_price": 1_000_000, "taxable_assessed": 1, "net_tax": [10_000] * 100 + [90_000] * 100,
    })
    assert sale_tax_share(core, "condo") == 0.01
    assert sale_tax_share(core, "rental") is None


def test_nta_crosswalk():
    nta = load_nta_crosswalk(config.NTA_CROSSWALK_PATH)
    assert len(nta) > 2_300 and all(len(k) == 11 and v for k, v in nta.items())


def test_every_roll_has_tax_rates():
    import json
    rates = json.loads((config.MANUAL_DIR / "tax_rates.json").read_text())
    assert set(config.ROLLS) == set(rates)
    assert all(set(r) == {"1", "2", "3", "4"} for r in rates.values())
