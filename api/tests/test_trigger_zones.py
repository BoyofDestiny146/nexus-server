from careconnect_api.trigger_zones import apply_zone_name, command_for_zone, zone_for_command


def test_zone_names_map_to_existing_nexus_commands():
    assert command_for_zone("Ashely_Video") == "nexus_show_ashely_video"
    assert command_for_zone("Ashely_Images") == "nexus_show_ashely_images"
    assert command_for_zone("Default_Content") == "nexus_show_default_content"
    assert zone_for_command("revel_show_ashely_video") == "Ashely_Video"
    mapped = apply_zone_name({"zoneName": "Ashely_Video", "phrases": ["video"]})
    assert mapped["commandName"] == "nexus_show_ashely_video"
    assert mapped["arguments"] == {"v": 1}
