from labels import caption, tag, title


def test_formats():
    assert title(" cat ") == "@Cat"
    assert caption(" DOG ") == "@dog"
    assert tag(" hen ") == "@HEN"
