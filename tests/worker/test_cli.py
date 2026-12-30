import pytest

from invoice_desk.cli import main


@pytest.fixture(autouse=True)
def use_test_database(database, connect, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", database)


def test_submit_and_show(tmp_path, capsys):
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"%PDF fake")
    main(["migrate"])
    main(["submit", str(pdf)])
    invoice_id = capsys.readouterr().out.split()[-1]
    main(["submit", str(pdf)])
    assert "already" in capsys.readouterr().out
    main(["show"])
    assert invoice_id in capsys.readouterr().out
    main(["show", invoice_id])
    assert "received" in capsys.readouterr().out


@pytest.mark.parametrize(
    "arguments",
    [
        ["submit", "missing.pdf"],
        ["show", "not-an-id"],
        ["show", "00000000-0000-0000-0000-000000000000"],
    ],
)
def test_mistakes_are_explained_without_a_traceback(arguments, capsys):
    with pytest.raises(SystemExit) as stopped:
        main(arguments)
    assert stopped.value.code == 2
    assert "error:" in capsys.readouterr().err


def test_a_missing_file_stops_the_whole_submission(tmp_path, capsys):
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"%PDF fake")
    with pytest.raises(SystemExit):
        main(["submit", str(pdf), str(tmp_path / "missing.pdf")])
    capsys.readouterr()
    main(["show"])
    assert "no invoices" in capsys.readouterr().out.lower()


@pytest.mark.parametrize(
    "address", ["desk:s3cret@127.0.0.1/desk", "postgresql://desk:s3cret%zz@127.0.0.1/desk"]
)
def test_a_wrong_address_never_shows_its_password(address, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", address)
    with pytest.raises(SystemExit) as stopped:
        main(["show"])
    assert "s3cret" not in capsys.readouterr().err + str(stopped.value)


def test_retry_explains_when_there_is_nothing_to_retry(tmp_path, capsys):
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"%PDF fake")
    main(["submit", str(pdf)])
    invoice_id = capsys.readouterr().out.split()[-1]
    main(["retry", invoice_id])
    assert "has not failed" in capsys.readouterr().out
