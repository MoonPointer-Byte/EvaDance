from slicer.episode_discovery import episode_from_name, parse_episode_selector


def test_episode_from_name_handles_dash_episode_pattern() -> None:
    assert episode_from_name("Daddy's Little Assassin A版-10.mp4") == 10
    assert episode_from_name("ep003.srt") == 3


def test_episode_from_name_handles_numeric_only_filename() -> None:
    assert episode_from_name("1.mp4") == 1
    assert episode_from_name("035.srt") == 35
    assert episode_from_name("20260713.mp4") is None


def test_parse_episode_selector() -> None:
    assert parse_episode_selector("1,3-5") == {1, 3, 4, 5}
