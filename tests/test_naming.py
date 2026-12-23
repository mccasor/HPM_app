from datetime import datetime

import pytest

from hpm.core import naming

DT = datetime(2024, 3, 9, 7, 5, 1)


def test_default_like_original_script():
    assert naming.folder_for(naming.DEFAULT_FOLDER_TEMPLATE, DT) == "2024/March"
    assert naming.file_name(naming.DEFAULT_NAME_TEMPLATE, DT, "IMG_1.JPG", None) == "March_2024.jpg"
    assert naming.file_name(naming.DEFAULT_NAME_TEMPLATE, DT, "IMG_1.JPG", 2) == "March_2024_2.jpg"


def test_tokens_and_counter():
    t = "{year}-{month}-{day}_{hour}{minute}{second}_{name}_{n}"
    assert naming.file_name(t, DT, "vacanza.heic", None) == "2024-03-09_070501_vacanza_1.heic"
    assert naming.file_name(t, DT, "vacanza.heic", 3) == "2024-03-09_070501_vacanza_3.heic"


def test_bad_chars_are_cleaned():
    assert naming.file_name('{name}?*<', DT, 'a.jpg', None) == 'a___.jpg'


def test_validation():
    with pytest.raises(naming.TemplateError):
        naming.validate("{unknown}", allow_slash=False)
    with pytest.raises(naming.TemplateError):
        naming.validate("{year}/{month}", allow_slash=False)
    with pytest.raises(naming.TemplateError):
        naming.validate("{year}/{n}", allow_slash=True)
    naming.validate("{year}/{month_name}", allow_slash=True)


def test_tag_token():
    naming.validate("{year}/{tag}", allow_slash=True)
    assert naming.folder_for("{year}/{month_name}/{tag}", DT, "x.jpg", "Sea") == "2024/March/Sea"
    assert naming.folder_for("{year}/{tag}", DT, "x.jpg", "a/b") == "2024/a_b"
    assert naming.file_name("{tag}_{year}", DT, "x.JPG", None, "Sea") == "Sea_2024.jpg"
    assert naming.uses_tag("{year}/{tag}") and not naming.uses_tag("{year}")
