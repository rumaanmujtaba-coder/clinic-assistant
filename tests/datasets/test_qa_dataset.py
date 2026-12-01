"""The Q&A gold answers match the loaded small population (ADR 0012 §9).

Runs against `population_db` (the same generator, size small, default seed and as_of).
"""

from __future__ import annotations

import pytest
from psycopg import sql

from datasets.qa.build import LAB_NAMES
from datasets.tools.core import Dataset

CODE_BY_LAB = {v: k for k, v in LAB_NAMES.items()}


@pytest.fixture(scope="module")
def qa_items() -> list[dict]:
    return [item for _, item in Dataset.load("qa").all_items()]


def test_size_and_not_in_record_share(qa_items) -> None:
    assert len(qa_items) == 150
    nir = sum(not i["answerable"] for i in qa_items)
    assert 0.15 <= nir / len(qa_items) <= 0.25


def test_every_supporting_record_exists_and_belongs_to_the_same_patient(
    qa_items, population_db_conn
) -> None:
    for item in qa_items:
        for ref in item["supporting_records"]:
            row = population_db_conn.execute(
                sql.SQL("SELECT patient_id::text FROM {} WHERE id = %s").format(
                    sql.Identifier(ref["table"])
                ),
                (ref["id"],),
            ).fetchone()
            assert row is not None, (item["id"], ref)
            assert row[0] == item["patient_id"], (item["id"], ref)


def test_latest_result_answers_are_the_latest_approved_result(qa_items, population_db_conn) -> None:
    for item in qa_items:
        if item["question_type"] != "latest_result":
            continue
        rid = item["supporting_records"][0]["id"]
        newer = population_db_conn.execute(
            "SELECT count(*) FROM results r JOIN results x ON x.patient_id = r.patient_id "
            "AND x.code = r.code AND x.observed_at > r.observed_at AND x.state = 'approved' "
            "WHERE r.id = %s",
            (rid,),
        ).fetchone()[0]
        assert newer == 0, item["id"]


def test_absent_labs_are_really_absent(qa_items, population_db_conn) -> None:
    for item in qa_items:
        if item["question_type"] != "absent_lab":
            continue
        lab = next(name for name in CODE_BY_LAB if name in item["question"])
        n = population_db_conn.execute(
            "SELECT count(*) FROM results "
            "WHERE patient_id = %s AND code = %s AND state = 'approved'",
            (item["patient_id"], CODE_BY_LAB[lab]),
        ).fetchone()[0]
        assert n == 0, item["id"]
