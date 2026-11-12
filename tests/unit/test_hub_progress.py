"""Public SDK progress hooks measure transfer increments without display text."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from huggingface_hub.utils.tqdm import _create_progress_bar

from hfcache.identity import CommitSha
from hfcache.job_execution import (
    ExecutionControlLost,
    ExecutionHooks,
    current_execution,
    execution_hooks,
)
from tests.unit.test_hub import MODEL, SHA, FakeApi, client, snapshot_in


class MeasuredApi(FakeApi):
    factory = None
    thread_contexts = None
    swallow = False

    def snapshot_download(self, repo_id, **arguments) -> Any:
        self.calls.append({"repo_id": repo_id, **arguments})
        self.factory = arguments.get("tqdm_class")
        if self.factory is None:
            return self.snapshot
        transfer = _create_progress_bar(
            cls=self.factory,
            name="huggingface_hub.snapshot_download.transfer",
            log_level=20,
            total=100,
            initial=37,
            desc="signed-url-secret?token=never-retained",
            unit="B",
        )
        reconstruction = self.factory(
            name="huggingface_hub.snapshot_download", total=100, initial=80
        )
        count = self.factory(total=8)
        reconstruction.update(7000)
        count.update(99)
        transfer.update(-37)
        transfer.update(0)
        transfer.update(1.5)
        contexts = []
        self.thread_contexts = contexts

        def transferred(_):
            contexts.append(current_execution())
            transfer.update(17)

        try:
            with ThreadPoolExecutor(max_workers=4) as executor:
                list(executor.map(transferred, range(40)))
        except ExecutionControlLost:
            if not self.swallow:
                raise
        transfer.total = 9000000  # SDK display denominators are not measurements.
        transfer.total = transfer.n
        transfer.refresh()
        transfer.close()
        reconstruction.close()
        count.close()
        return self.snapshot


def prepared(tmp_path, callback):
    cache = tmp_path / "hub"
    snapshot = snapshot_in(cache)
    api = MeasuredApi(snapshot=str(snapshot))
    hooks = ExecutionHooks("a" * 64, (), {}, None, lambda *_: None, progress=callback)
    return api, hooks, cache, snapshot


def test_public_sdk_hook_captures_scope_across_threads_and_suppresses_raw_output(tmp_path, capsys):
    observed = []
    api, hooks, cache, snapshot = prepared(tmp_path, observed.append)
    with execution_hooks(hooks):
        result = client(api).download(MODEL, CommitSha(SHA), cache_dir=cache, max_workers=4)
    assert result == snapshot.resolve()
    assert len(observed) == 40
    assert sum(value.delta for value in observed) == 40 * 17
    assert all(value.total is None and value.metric == "transferred_bytes" for value in observed)
    assert all(value.repository_id == MODEL.id for value in observed)
    assert api.thread_contexts == [None] * 40
    assert capsys.readouterr() == ("", "")
    assert "signed-url-secret" not in repr(observed)


def test_legacy_download_does_not_install_measurement_hook(tmp_path):
    api, _, cache, _ = prepared(tmp_path, lambda *_: None)
    client(api).download(MODEL, CommitSha(SHA), cache_dir=cache, max_workers=1)
    assert api.factory is None
    assert "tqdm_class" not in api.calls[-1]


@pytest.mark.parametrize("swallow", [False, True])
def test_callback_failure_remains_fatal_even_if_sdk_wraps_or_swallows_it(tmp_path, swallow):
    def failed(_):
        message = "owned counter refusal"
        raise ValueError(message)

    api, hooks, cache, _ = prepared(tmp_path, failed)
    api.swallow = swallow
    with execution_hooks(hooks), pytest.raises(ExecutionControlLost):
        client(api).download(MODEL, CommitSha(SHA), cache_dir=cache, max_workers=4)
    with pytest.raises(ExecutionControlLost):
        hooks.require_control()


def test_estimate_and_local_only_assembly_never_install_transfer_measurement(tmp_path):
    api, hooks, cache, _ = prepared(tmp_path, lambda _: pytest.fail("measured metadata work"))
    api.dry_run_result = []
    # Use the ordinary fake here: these two calls must not contain tqdm_class.
    ordinary = FakeApi(snapshot=api.snapshot, dry_run_result=[])
    with execution_hooks(hooks):
        client(ordinary).estimate(MODEL, CommitSha(SHA), cache_dir=cache, max_workers=1)
        client(ordinary).verify_local(MODEL, CommitSha(SHA), cache_dir=cache)
    assert all("tqdm_class" not in call for call in ordinary.calls)
