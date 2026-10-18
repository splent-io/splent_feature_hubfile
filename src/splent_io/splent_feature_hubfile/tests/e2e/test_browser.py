"""
End-to-end tests for splent_feature_hubfile: the workbench in a browser.

Run with:  splent feature:test splent_feature_hubfile --e2e
(needs the seeded sample datasets and files: splent db:seed)
"""

import pytest
from selenium.webdriver.common.by import By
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


def test_the_workbench_loads_and_moves_between_models(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    wait = WebDriverWait(browser, 20)

    wait.until(lambda d: _editor_text(d).startswith("features"))
    assert browser.find_element(By.ID, "model-picker-current").text == "file1.uvl"

    browser.find_element(By.ID, "workbench-next").click()
    wait.until(
        lambda d: d.find_element(By.ID, "model-picker-current").text == "file2.uvl"
    )
    assert browser.current_url.endswith("/doi/10.1234/dataset1/files/file2.uvl")

    browser.find_elements(By.CSS_SELECTOR, "#file-tree .tree-file .tree-row")[2].click()
    wait.until(
        lambda d: d.find_element(By.ID, "model-picker-current").text == "file3.uvl"
    )


def test_the_latex_export_shows_the_code(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    wait = WebDriverWait(browser, 20)
    wait.until(lambda d: _editor_text(d))

    browser.find_element(By.ID, "workbench-export-latex").click()
    wait.until(EC.visibility_of_element_located((By.ID, "latexExportModal")))
    browser.find_element(By.ID, "latexExportViewOption").click()
    wait.until(EC.visibility_of_element_located((By.ID, "latexViewModal")))

    assert (
        "\\usepackage{uvlhighlight}"
        in browser.find_element(By.ID, "latexCodeBlock").text
    )
