def test_annotation_target(page):
    assert page.locator("nav button").count() == 3
    page.get_by_text("Blue", exact=True).click()
    note = page.get_by_label("Annotation")
    note.fill("Reviewed")
    page.get_by_text("Save", exact=True).click()
    page.get_by_text("Amber", exact=True).click()
    assert note.input_value() == ""
    page.get_by_text("Blue", exact=True).click()
    assert note.input_value() == "Reviewed"


def test_filter(page):
    page.get_by_label("Filter").fill("Lu")
    assert page.locator("nav button").all_text_contents() == ["Blue"]


def test_selection_after_refresh(page):
    assert page.locator("nav button").count() == 3
    page.get_by_text("Coral", exact=True).click()
    page.reload()
    assert page.locator("h2").inner_text() == "Coral"
