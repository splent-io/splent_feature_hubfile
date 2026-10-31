"""
End-to-end tests for splent_feature_hubfile: the workbench in a browser.

Run with:  splent feature:test splent_feature_hubfile --e2e
(needs the seeded sample datasets and files: splent db:seed)
"""

import time
import zipfile

import pytest
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.file_detector import LocalFileDetector
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from splent_framework.environment.host import get_host_for_selenium_testing
from splent_framework.selenium.common import close_driver, initialize_driver


@pytest.fixture()
def browser():
    driver = initialize_driver()
    yield driver
    close_driver(driver)


def _editor_text(driver):
    return driver.execute_script(
        "const c = document.querySelector('.CodeMirror');"
        "return c && c.CodeMirror ? c.CodeMirror.getValue() : '';"
    )


def _open_name(driver):
    return driver.find_element(By.ID, "workbench-file-name").text


def _current_in_tree(driver):
    return driver.find_element(
        By.CSS_SELECTOR, "#file-tree [aria-current='page'] .workbench-tree-name"
    ).text


def test_the_workbench_loads_and_moves_between_models(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    wait = WebDriverWait(browser, 20)

    wait.until(lambda d: _editor_text(d).startswith("features"))
    assert _open_name(browser) == "file1.uvl"
    assert _current_in_tree(browser) == "file1.uvl"

    # A click opens the file and keeps the address of its page.
    links = browser.find_elements(By.CSS_SELECTOR, "#file-tree .workbench-tree-link")
    _click(browser, links[1])
    wait.until(lambda d: _open_name(d) == "file2.uvl")
    assert _current_in_tree(browser) == "file2.uvl"
    assert browser.current_url.endswith("/doi/10.1234/dataset1/files/file2.uvl")

    # The arrow keys move through the tree and open the file they rest on.
    links[1].send_keys(Keys.ARROW_DOWN)
    wait.until(lambda d: _open_name(d) == "file3.uvl")

    # Back goes to the file before the click.
    browser.back()
    wait.until(lambda d: _open_name(d) == "file1.uvl")

    # The filter narrows the tree, and Enter opens its first match.
    search = browser.find_element(By.ID, "workbench-filter")
    search.send_keys("file2")
    shown = [
        a.text
        for a in browser.find_elements(
            By.CSS_SELECTOR, "#file-tree .workbench-tree-link"
        )
        if a.is_displayed()
    ]
    assert len(shown) == 1 and "file2.uvl" in shown[0]
    search.send_keys(Keys.ENTER)
    wait.until(lambda d: _open_name(d) == "file2.uvl")


def test_the_fact_label_is_a_tab_beside_the_code(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    wait = WebDriverWait(browser, 20)
    tabs = browser.find_elements(By.CSS_SELECTOR, "[data-workbench-tabs] [role='tab']")
    if len(tabs) < 2:
        pytest.skip("no view besides the code in this product")

    _click(browser, tabs[1])
    view = browser.find_element(By.ID, tabs[1].get_attribute("aria-controls"))
    wait.until(lambda d: view.is_displayed())
    assert tabs[1].get_attribute("aria-selected") == "true"
    assert not browser.find_element(By.ID, "workbench-view-code").is_displayed()
    tabs[1].send_keys(Keys.ARROW_LEFT)
    wait.until(lambda d: tabs[0].get_attribute("aria-selected") == "true")


# Where an open menu sits against its toggle: right under it, or right over
# it where Popper flips it for want of room below, and beside it. AdminKit's
# opening animation of .dropdown-menu once beat Popper's placement, and the
# workbench's menus opened over their own buttons.
MENU_AGAINST_TOGGLE = """
const [t, m] = [arguments[0], arguments[1]].map(e => e.getBoundingClientRect());
return {
    below: m.top >= t.bottom - 2 && m.top <= t.bottom + 12,
    above: m.bottom <= t.top + 2 && m.bottom >= t.top - 12,
    beside: m.left < t.right && m.right > t.left,
};
"""


def test_the_workbench_menus_open_under_their_buttons(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    wait = WebDriverWait(browser, 20)

    for menu_selector in ("#workbench-export-menu",):
        menu = browser.find_element(By.CSS_SELECTOR, menu_selector)
        toggle = menu.find_element(By.XPATH, "../*[@data-bs-toggle='dropdown']")
        _click(browser, toggle)
        wait.until(lambda d: menu.is_displayed())
        # Where the opening animation (a quarter of a second) leaves it.
        time.sleep(0.5)
        at = browser.execute_script(MENU_AGAINST_TOGGLE, toggle, menu)
        assert (at["below"] or at["above"]) and at["beside"], (menu_selector, at)
        _click(browser, toggle)
        wait.until(lambda d: not menu.is_displayed())


# ── The upload zone of dataset's form ────────────────────────────────────────
#
# These sign in as the seeded user1 and delete the dataset they create.

SEEDED_USER = ("user1@example.com", "1234")
NEXT = "[data-stepper-action=next]"
MODEL = "features\n    Pizza\n        optional\n            Cheese\n"


def _click(browser, element):
    # Instantly: Bootstrap scrolls smoothly, and a click aimed while the page
    # still moves lands on whatever is there by then.
    browser.execute_script(
        "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});", element
    )
    time.sleep(0.3)
    element.click()


def _upload_step(browser):
    """Sign in, open the upload form as a draft and go to its upload step."""
    host = get_host_for_selenium_testing()
    browser.file_detector = LocalFileDetector()
    browser.get(f"{host}/login")
    browser.find_element(By.NAME, "email").send_keys(SEEDED_USER[0])
    browser.find_element(By.NAME, "password").send_keys(SEEDED_USER[1])
    browser.find_element(By.CSS_SELECTOR, "form [type=submit]").click()
    wait = WebDriverWait(browser, 20)
    wait.until(lambda d: "/login" not in d.current_url)
    browser.get(f"{host}/datasets/upload")
    wait.until(lambda d: _files(d) is not None)
    _click(browser, browser.find_element(By.CSS_SELECTOR, "label[for=draft]"))
    wait.until(lambda d: d.find_element(By.ID, "step_1_summary").text == "Draft")
    _click(browser, browser.find_element(By.CSS_SELECTOR, NEXT))
    wait.until(
        lambda d: d.find_element(
            By.CSS_SELECTOR, "[data-hubfile-upload]"
        ).is_displayed()
    )
    return host, wait


def _files(browser):
    """What the zone tells dataset's form through the upload contract."""
    return browser.execute_script(
        "const p = window.SPLENT && SPLENT.dataset.uploads.provider();"
        "return p ? p.files().map(f => [f.name, f.status]) : null;"
    )


def _attach(browser, path):
    browser.find_element(By.CSS_SELECTOR, "input.dz-hidden-input").send_keys(str(path))


def _error_box(browser):
    return browser.execute_script(
        "const b = document.getElementById('upload-error');"
        "return b.classList.contains('d-none') ? '' : b.textContent;"
    )


def test_a_refused_file_holds_the_form_until_it_is_removed(browser, tmp_path):
    model, notes = tmp_path / "pizza.uvl", tmp_path / "notes.txt"
    model.write_text(MODEL)
    notes.write_text("not a model")
    _, wait = _upload_step(browser)
    next_button = browser.find_element(By.CSS_SELECTOR, NEXT)

    _attach(browser, model)
    wait.until(lambda d: _files(d) == [["pizza.uvl", "success"]])
    assert next_button.is_enabled()

    _attach(browser, notes)
    wait.until(lambda d: ["notes.txt", "error"] in _files(d))
    assert not next_button.is_enabled()
    assert _error_box(browser).startswith("notes.txt: ")

    row = [
        r
        for r in browser.find_elements(By.CSS_SELECTOR, ".hubfile-upload-item")
        if "notes.txt" in r.text
    ][0]
    _click(browser, row.find_element(By.CSS_SELECTOR, "[data-dz-remove]"))
    wait.until(lambda d: _files(d) == [["pizza.uvl", "success"]])
    assert next_button.is_enabled()
    assert _error_box(browser) == ""


def test_a_zip_keeps_its_folders_in_the_dataset(browser, tmp_path):
    title = f"E2E zip {int(time.time())}"
    archive = tmp_path / "models.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("models/calzone.uvl", "features\n    Calzone\n")
        zf.writestr("models/pizzas/margherita.uvl", "features\n    Margherita\n")
    host, wait = _upload_step(browser)

    _attach(browser, archive)
    wait.until(lambda d: _files(d) == [["models.zip", "success"]])
    _click(browser, browser.find_element(By.CSS_SELECTOR, NEXT))
    browser.find_element(By.ID, "dataset_title").send_keys(title)
    browser.switch_to.frame(browser.find_element(By.ID, "dataset_editor_ifr"))
    body = browser.find_element(By.TAG_NAME, "body")
    body.click()
    body.send_keys("Two models in folders.")
    browser.switch_to.default_content()
    _click(browser, browser.find_element(By.CSS_SELECTOR, NEXT))
    _click(browser, browser.find_element(By.ID, "add-author-btn"))
    browser.find_element(By.CSS_SELECTOR, "#authors-container .author-name").send_keys(
        "Ana First"
    )
    _click(browser, browser.find_element(By.CSS_SELECTOR, NEXT))
    _click(
        browser, browser.find_element(By.CSS_SELECTOR, "[data-stepper-action=submit]")
    )
    wait.until(lambda d: "/datasets/list" in d.current_url)

    try:
        # The app may restart in development when the archive lands in
        # uploads/, so the list is asked for again until it answers.
        link = None
        for _ in range(20):
            try:
                browser.get(f"{host}/datasets/list")
                links = [
                    a
                    for a in browser.find_elements(
                        By.CSS_SELECTOR, "#myDatasetsTable a"
                    )
                    if a.text == title
                ]
                if links:
                    link = links[0].get_attribute("href")
                    break
            except Exception:
                pass
            time.sleep(1)
        assert link, "the dataset is not in My datasets"
        browser.get(link)
        wait.until(lambda d: _editor_text(d).startswith("features"))
        tree = browser.find_element(By.ID, "file-tree").text
        assert "pizzas" in tree and "margherita.uvl" in tree and "calzone.uvl" in tree
        first = _open_name(browser)
        other = [
            a
            for a in browser.find_elements(
                By.CSS_SELECTOR, "#file-tree .workbench-tree-link"
            )
            if first not in a.text
        ][0]
        _click(browser, other)
        wait.until(lambda d: _open_name(d) != first)
    finally:
        browser.get(f"{host}/datasets/list")
        rows = [
            r
            for r in browser.find_elements(By.CSS_SELECTOR, "tbody tr")
            if title in r.text
        ]
        for row in rows[:1]:
            # Its row's menu, then the framework's confirmation.
            _click(
                browser,
                row.find_element(By.CSS_SELECTOR, "[aria-label^='More actions for']"),
            )
            _click(
                browser,
                row.find_element(
                    By.CSS_SELECTOR, "form[action*='/dataset/delete/'] [type=submit]"
                ),
            )
            accept = wait.until(
                EC.visibility_of_element_located(
                    (
                        By.CSS_SELECTOR,
                        "[aria-labelledby='splent-confirm-title'] .btn-danger",
                    )
                )
            )
            _click(browser, accept)
            wait.until(EC.staleness_of(row))


def test_the_import_from_github_stages_a_file_of_a_public_repository(browser):
    # Needs the server to reach GitHub; no credentials are involved.
    _, wait = _upload_step(browser)
    # The import is a tab of its own, next to the upload from the computer.
    _click(browser, browser.find_element(By.ID, "hubfile_source_github_tab"))
    wait.until(lambda d: d.find_element(By.ID, "github_repo_url").is_displayed())
    browser.find_element(By.ID, "github_repo_url").send_keys(
        "https://github.com/Universal-Variability-Language/uvl-models"
    )
    browser.find_element(By.ID, "github_path").send_keys(
        "test_resources/parsing/boolean_level"
    )
    _click(browser, browser.find_element(By.ID, "github_upload_btn"))
    status = browser.find_element(By.ID, "github_upload_status")
    WebDriverWait(browser, 30).until(
        lambda d: d.find_elements(By.CSS_SELECTOR, ".github-file-checkbox")
        or "text-danger" in status.get_attribute("class")
    )
    if "text-danger" in status.get_attribute("class"):
        pytest.skip(f"GitHub could not be reached: {status.text}")

    for box in browser.find_elements(By.CSS_SELECTOR, ".github-file-checkbox"):
        if box.get_attribute("value") != "boolean.uvl":
            _click(browser, box)
    _click(browser, browser.find_element(By.ID, "github_upload_btn"))

    wait.until(lambda d: _files(d) == [["boolean.uvl", "success"]])
    assert "Downloaded 1 file(s) successfully" in status.text
    assert browser.find_element(By.CSS_SELECTOR, NEXT).is_enabled()
