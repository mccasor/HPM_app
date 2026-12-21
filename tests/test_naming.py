from datetime import datetime

import pytest

from hpm.core import naming

DT = datetime(2024, 3, 9, 7, 5, 1)


def test_default_like_original_script():
    assert naming.folder_for(naming.DEFAULT_FOLDER_TEMPLATE, DT) == "2024/Marzo"
    assert naming.file_name(naming.DEFAULT_NAME_TEMPLATE, DT, "IMG_1.JPG", None) == "Marzo_2024.jpg"
    assert naming.file_name(naming.DEFAULT_NAME_TEMPLATE, DT, "IMG_1.JPG", 2) == "Marzo_2024_2.jpg"


def test_tokens_and_counter():
    t = "{anno}-{mese}-{giorno}_{ora}{minuto}{secondo}_{nome}_{n}"
    assert naming.file_name(t, DT, "vacanza.heic", None) == "2024-03-09_070501_vacanza_1.heic"
    assert naming.file_name(t, DT, "vacanza.heic", 3) == "2024-03-09_070501_vacanza_3.heic"


def test_bad_chars_are_cleaned():
    assert naming.file_name('{nome}?*<', DT, 'a.jpg', None) == 'a___.jpg'


def test_validation():
    with pytest.raises(naming.TemplateError):
        naming.validate("{sconosciuto}", allow_slash=False)
    with pytest.raises(naming.TemplateError):
        naming.validate("{anno}/{mese}", allow_slash=False)
    with pytest.raises(naming.TemplateError):
        naming.validate("{anno}/{n}", allow_slash=True)
    naming.validate("{anno}/{mese_nome}", allow_slash=True)


def test_tag_token():
    naming.validate("{anno}/{etichetta}", allow_slash=True)
    assert naming.folder_for("{anno}/{mese_nome}/{etichetta}", DT, "x.jpg", "Mare") == "2024/Marzo/Mare"
    assert naming.folder_for("{anno}/{etichetta}", DT, "x.jpg", "a/b") == "2024/a_b"
    assert naming.file_name("{etichetta}_{anno}", DT, "x.JPG", None, "Mare") == "Mare_2024.jpg"
    assert naming.uses_tag("{anno}/{etichetta}") and not naming.uses_tag("{anno}")
