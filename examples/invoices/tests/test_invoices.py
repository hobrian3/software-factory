from invoices import label


def test_label():
    assert label(1000) == "1,000 cents"
