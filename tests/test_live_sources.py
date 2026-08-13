"""Opt-in live source checks; excluded from normal offline operation."""

import os

import pytest

from src.ingestion.capacity import SOURCE as CAPACITY_SOURCE
from src.ingestion.capacity import scrape_capacity
from src.ingestion.directory import SOURCE as DIRECTORY_SOURCE
from src.ingestion.directory import scrape_directory

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("RUN_LIVE_INGEST") != "1",
        reason="set RUN_LIVE_INGEST=1 to fetch County sources",
    ),
]


def test_live_directory_contract_without_volatile_count_assertion():
    batch = scrape_directory()

    assert batch.source == DIRECTORY_SOURCE
    assert batch.source_published_at is not None
    assert batch.resources


def test_live_capacity_contract_without_volatile_count_assertion():
    batch = scrape_capacity()

    assert batch.source == CAPACITY_SOURCE
    assert batch.source_published_at is not None
    assert batch.resources
