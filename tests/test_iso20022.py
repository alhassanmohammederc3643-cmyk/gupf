from gupf_common import iso20022

def test_pain001_roundtrip():
    xml = iso20022.build_pain001("MSG1", "Ama Mensah", "bank:gcb:main", 250_00, "GHS",
                                 "Kofi Boateng", "wallet:mtn:233201234567", "E2E-1")
    parsed = iso20022.parse_pain001(xml)
    assert parsed["msg_id"] == "MSG1"
    assert parsed["dbtr_acct"] == "bank:gcb:main"
    assert parsed["amount_minor"] == 250_00
    assert parsed["currency"] == "GHS"
    assert parsed["cdtr_acct"] == "wallet:mtn:233201234567"
    assert parsed["end_to_end_id"] == "E2E-1"

def test_pacs008_roundtrip():
    xml = iso20022.build_pacs008("MSG2", "bank:gcb:main", "wallet:mtn:main", 10_00, "GHS", "E2E-2")
    p = iso20022.parse_pacs008(xml)
    assert (p["msg_id"], p["dbtr_acct"], p["cdtr_acct"], p["amount_minor"], p["end_to_end_id"]) == \
        ("MSG2", "bank:gcb:main", "wallet:mtn:main", 10_00, "E2E-2")

def test_pacs002():
    xml = iso20022.build_pacs002("MSG3", "E2E-3", "ACSC", "approved")
    assert "ACSC" in xml and "E2E-3" in xml
