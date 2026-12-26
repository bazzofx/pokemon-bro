import pytest

from app.cli import MOCK_BANNER, main

URL = "https://www.pricecharting.com/game/pokemon-base-set/charizard-4"


@pytest.fixture(autouse=True)
def no_real_settings(monkeypatch, tmp_path):
    # An empty directory has no .env, so a developer's real token is never used.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PRICECHARTING_API_TOKEN", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))


def test_mock_run_is_labelled_and_reports_sales_as_unavailable(capsys):
    assert main([URL, "--mock"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(MOCK_BANNER)
    assert "123.45 USD (PriceCharting's estimate, not an average of sales)" in out
    assert "Recent ungraded sales: UNAVAILABLE" in out


def test_ten_newest_ungraded_sales_are_shown(capsys, tmp_path):
    lines = [f"2026-11-{day:02}, {day}.00, GBP, Near Mint" for day in range(1, 13)]
    lines.append("2026-11-30, 900.00, GBP, PSA 10")
    sales = tmp_path / "sales.txt"
    sales.write_text("\n".join(lines), encoding="utf-8")
    assert main([URL, "--mock", "--sales", str(sales)]) == 0
    out = capsys.readouterr().out
    assert "Recent ungraded sales: AVAILABLE" in out
    assert out.count("[manual]") == 10
    assert "PSA 10" not in out
    assert "2026-11-12" in out and "2026-11-02" not in out


def test_bad_sales_file_is_rejected_whole(capsys, tmp_path):
    sales = tmp_path / "sales.txt"
    sales.write_text("2026-11-01, 5.00, GBP, Near Mint\nrubbish", encoding="utf-8")
    assert main([URL, "--mock", "--sales", str(sales)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Line 2" in captured.err


def test_ambiguous_card_lists_exact_links(capsys):
    url = "https://www.pricecharting.com/game/pokemon-dragon-frontiers/togetic-holo-11"
    assert main([url, "--mock"]) == 1
    assert "https://www.pricecharting.com/game/900002" in capsys.readouterr().err


def test_invalid_url(capsys):
    assert main(["https://example.com/game/a/b", "--mock"]) == 1
    assert "www.pricecharting.com" in capsys.readouterr().err


def test_live_run_without_token_explains_what_is_missing(capsys):
    assert main([URL]) == 1
    assert "PRICECHARTING_API_TOKEN" in capsys.readouterr().err
