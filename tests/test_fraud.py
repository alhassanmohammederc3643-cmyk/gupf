from gupf_common.fraud import score

def test_low():
    s = score(500, "bank:gcb:main", "wallet:mtn:main", True, 0, hour=12)
    assert s["band"] == "low"

def test_high():
    s = score(900_00, "bank:gcb:main", "wallet:telecel:main", False, 12, hour=2)
    assert s["band"] == "high"
    assert "new_counterparty" in s["reasons"] and "high_velocity" in s["reasons"]
