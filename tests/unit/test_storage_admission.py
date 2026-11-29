"""INV-026: exact scope capture and finite byte admission use the real SQL owner."""

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

import hfcache.storage_job_scope as scope_module
from hfcache.errors import HfcacheError, RequestError
from hfcache.job_state import _USAGE, job_usage_sql, selected_job_usage_sql
from hfcache.storage_models import BindStorageTarget
from hfcache.storage_state import TargetState
from tests.fixtures.storage_examples import policy
from tests.unit.test_job_state import _admit, _open
from tests.unit.test_library_state import ADMIN, _rows


def test_spec_change_between_capture_and_commit_refuses_without_partial_admission(
    tmp_path, monkeypatch
):
    with _open(tmp_path) as (index, library, jobs):
        targets = TargetState(index, library.bootstrap, policy())
        captured, release = threading.Event(), threading.Event()
        original = scope_module.capture_job_storage_scope

        def paused(*args, **kwargs):
            result = original(*args, **kwargs)
            captured.set()
            assert release.wait(10)
            return result

        monkeypatch.setattr(scope_module, "capture_job_storage_scope", paused)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_admit, jobs)
            try:
                assert captured.wait(10)
                bound = targets.bind(
                    "default",
                    BindStorageTarget(
                        expected_version=1, expected_spec_version=1, binding_id="original"
                    ),
                    ADMIN,
                )
                assert bound.spec_version == 2
            finally:
                release.set()
            with pytest.raises(RequestError) as error:
                future.result(10)
        assert error.value.problems[0].code == "HFAPI007"
        assert error.value.status_code == 409
        for table in ("jobs", "job_specifications", "job_bindings", "job_storage_scopes"):
            assert _rows(index, f"SELECT COUNT(*) FROM {table}") == ((0,),)
        assert not library.bootstrap.storage.archive_root.exists()


def test_storage_scope_bytes_prevent_admission_that_fits_the_old_budget(tmp_path):
    # Equal-length owned roots keep the private spec's byte length identical.
    # Measure a real complete admission, then try the old budget on fresh state.
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    with _open(tmp_path / "a") as (index, _, jobs):
        _admit(jobs)
        legacy_usage = _rows(index, "SELECT " + _USAGE)[0][0]
        schema14_usage = _rows(index, "SELECT " + job_usage_sql(storage_owned=True))[0][0]
        ((scope_bytes,),) = _rows(index, "SELECT byte_count FROM job_storage_scopes")
        assert schema14_usage - legacy_usage == scope_bytes > 1024
        with index.snapshot() as view:
            current_usage = view.query("SELECT " + selected_job_usage_sql(view))[0][0]
        # Keep every other charge on the selected schema, including its mode and hold rows.
        old_admission_peak = current_usage - scope_bytes + 1024
    with _open(tmp_path / "b") as (index, _, jobs):
        jobs.limits = replace(jobs.limits, max_bytes=old_admission_peak)
        with pytest.raises(HfcacheError) as error:
            _admit(jobs)
        assert error.value.problems[0].code == "HFAPI005"
        for table in ("jobs", "job_specifications", "job_bindings", "job_storage_scopes"):
            assert _rows(index, f"SELECT COUNT(*) FROM {table}") == ((0,),)
