import pytest

from pavrelio.errors import PdfToolError
from pavrelio.ranges import parse_page_range, parse_split_groups


def test_page_range_supports_ranges_order_and_duplicates():
    assert parse_page_range("1-3,5,2", 5) == [0, 1, 2, 4, 1]


def test_page_range_supports_all_aliases():
    assert parse_page_range("tümü", 3) == [0, 1, 2]
    assert parse_page_range("all", 2) == [0, 1]


@pytest.mark.parametrize("expression", ["", "0", "3-1", "one", "1-"])
def test_page_range_rejects_invalid_input(expression):
    with pytest.raises(PdfToolError):
        parse_page_range(expression, 3)


def test_page_range_reports_out_of_bounds():
    with pytest.raises(PdfToolError, match="toplam 3 sayfa"):
        parse_page_range("4", 3)


def test_split_groups():
    assert parse_split_groups("1-2; 4; 3,5", 5) == [[0, 1], [3], [2, 4]]
