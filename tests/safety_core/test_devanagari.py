"""Unit tests: deterministic Devanagari -> Roman Urdu transliteration (safety/translit.py)."""

import pytest

from services.safety.translit import has_devanagari, to_roman


@pytest.mark.parametrize(
    "text",
    ["chest pain", "سینے میں درد", "seene mein dard", "", "2.5 mg", "دَرْد ¿ é"],
)
def test_non_devanagari_is_returned_unchanged(text: str) -> None:
    assert not has_devanagari(text)
    assert to_roman(text) is text


@pytest.mark.parametrize(
    ("dev", "roman"),
    [
        ("दिन में दो बार", "din me do baar"),
        ("सीने में दर्द", "seene me dard"),
        ("धड़कन", "dharkan"),  # nukta + medial schwa deletion
        ("समझ", "samajh"),
        ("बताया", "bataayaa"),
        ("मुझे सांस नहीं आ रही", "mujhe saans nahee aa rahee"),
        ("बच्चा", "bachaa"),  # gemination
        ("ज़रूरत", "zaroorat"),
        ("फ़ौरी", "fauree"),
        ("मेटफ़ॉर्मिन", "metformin"),
        ("१२२", "122"),
        ("ठीक है। अब", "theek hai. ab"),
        ("chest में दर्द", "chest me dard"),
    ],
)
def test_transliteration(dev: str, roman: str) -> None:
    assert to_roman(dev) == roman


def test_deterministic() -> None:
    t = "आप ने जो बताया है उस के लिए फ़ौरी मदद की ज़रूरत हो सकती है।"
    assert {to_roman(t) for _ in range(5)} == {to_roman(t)}
