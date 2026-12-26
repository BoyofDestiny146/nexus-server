from careconnect_api.revel_nexus import build_custom_command
from careconnect_api.trigger_zones import apply_zone_name, zone_from_arguments


def test_typed_zone_name_goes_into_display_json():
    mapped = apply_zone_name({"zoneName": "Weather Board", "phrases": ["weather"]})
    assert mapped["commandName"] == "nexus_show_zone"
    assert mapped["arguments"] == {"v": 1, "zone": "Weather Board"}
    assert zone_from_arguments(mapped["arguments"]) == "Weather Board"
    preview = build_custom_command(mapped["commandName"], mapped["arguments"])
    assert preview["name"] == "nexus_show_zone"
    assert preview["arg"] == '{"v":1,"zone":"Weather Board"}'
