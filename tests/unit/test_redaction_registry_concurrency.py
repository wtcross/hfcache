"""ADR169/INV-002: immutable registry reads and callback-safe commit stability."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import hfcache.read_visibility as visibility
from hfcache import redaction


@pytest.mark.parametrize("operation", ["capture", "current", "visibility", "redact"])
def test_immutable_reads_proceed_while_registration_is_fenced(operation):
    redaction.register_secret("existing-private")
    captured = redaction.RedactionSnapshot.capture()
    registered, attempted = threading.Event(), threading.Event()

    def register():
        attempted.set()
        redaction.register_secret("new-private")
        registered.set()

    def read():
        if operation == "capture":
            return redaction.RedactionSnapshot.capture().current()
        if operation == "current":
            return captured.current()
        if operation == "visibility":
            return visibility.ReadVisibility.capture().literals == ("existing-private",)
        return redaction.redact_text("existing-private") == redaction.REDACTED

    # The executor outlives the scope so a failing old implementation releases
    # the barrier before joining its blocked reader/registration threads.
    with ThreadPoolExecutor(max_workers=2) as pool:
        with redaction.stable_registry():
            registering = pool.submit(register)
            assert attempted.wait(5)
            assert not registered.wait(0.05)
            assert pool.submit(read).result(timeout=1) is True
            assert not registered.is_set()
        registering.result(timeout=5)
    assert registered.is_set()
    assert not captured.current()


class _OrderedLock:
    """Real reentrant locks that fail an inverse acquisition before deadlocking."""

    def __init__(self, name, held):
        self.name, self.held = name, held
        self.lock = threading.RLock()

    def __enter__(self):
        if self.name == "stability" and getattr(self.held, "data", 0):
            assert getattr(self.held, "stability", 0), "DATA-only callback inverted lock order"
        self.lock.acquire()
        setattr(self.held, self.name, getattr(self.held, self.name, 0) + 1)
        return self

    def __exit__(self, *_error):
        setattr(self.held, self.name, getattr(self.held, self.name) - 1)
        self.lock.release()


@pytest.fixture
def ordered_registry(monkeypatch):
    redaction.register_secret("duplicate-private")
    held = threading.local()
    data, stability = _OrderedLock("data", held), _OrderedLock("stability", held)
    monkeypatch.setattr(redaction, "_registry_lock", data)
    monkeypatch.setattr(visibility, "_registry_lock", data)
    monkeypatch.setattr(redaction, "_registry_stability_lock", stability, raising=False)
    return held


def _depths(held):
    return bool(getattr(held, "stability", 0)), bool(getattr(held, "data", 0))


@pytest.mark.parametrize("operation", ["casefold", "constructor", "property"])
def test_generic_callbacks_keep_atomic_reentrant_order(ordered_registry, operation):
    held = ordered_registry
    callbacks = []

    def callback():
        callbacks.append(_depths(held))
        redaction.register_secret("duplicate-private")
        with redaction.stable_registry():
            assert redaction.RedactionSnapshot.capture().current()

    if operation == "casefold":

        class CustomString(str):
            def casefold(self):
                callback()
                return super().casefold()

        redaction.register_secret(CustomString("custom-private"))
        assert visibility.ReadVisibility.capture().literals == (
            "custom-private",
            "duplicate-private",
        )
    elif operation == "constructor":

        class CustomSnapshot(redaction.RedactionSnapshot):
            def __init__(self, secrets):
                callback()
                super().__init__(secrets)

        assert CustomSnapshot.capture().current()
    else:

        class PropertySnapshot(redaction.RedactionSnapshot):
            def __getattribute__(self, name):
                if name == "_secrets":
                    callback()
                return super().__getattribute__(name)

        assert PropertySnapshot.capture().current()
    assert callbacks
    assert all(value == (True, True) for value in callbacks)


def test_contains_secret_retains_callback_and_shape_scope(ordered_registry):
    held = ordered_registry
    callbacks = []

    def charge(work):
        callbacks.append((work, _depths(held)))
        redaction.register_secret("duplicate-private")

    assert not redaction.contains_secret("safe", charge=charge)
    assert callbacks == [
        (4, (True, True)),
        (len("duplicate-private") + 4, (True, True)),
        (4, (False, False)),
        (8, (False, False)),
    ]


def test_generic_casefold_mutation_retains_original_set_iteration_error(ordered_registry):
    class MutatingString(str):
        def casefold(self):
            redaction.register_secret("learned-during-casefold")
            return super().casefold()

    redaction.register_secret(MutatingString("custom-private"))
    with pytest.raises(RuntimeError, match="Set changed size during iteration"):
        visibility.ReadVisibility.capture()
    assert redaction.RedactionSnapshot.capture().current()


@pytest.mark.parametrize("operation", ["constructor", "property"])
def test_generic_snapshot_reentry_retains_stale_proof(ordered_registry, operation):
    if operation == "constructor":

        class RegisteringSnapshot(redaction.RedactionSnapshot):
            def __init__(self, secrets):
                redaction.register_secret("learned-in-constructor")
                super().__init__(secrets)

    else:

        class RegisteringSnapshot(redaction.RedactionSnapshot):
            def __getattribute__(self, name):
                if name == "_secrets":
                    redaction.register_secret("learned-in-property")
                return super().__getattribute__(name)

    assert not RegisteringSnapshot.capture().current()
    assert redaction.RedactionSnapshot.capture().current()


def test_generic_constructor_error_releases_both_locks(ordered_registry):
    class RefusingSnapshot(redaction.RedactionSnapshot):
        def __init__(self, _secrets):
            redaction.register_secret("duplicate-private")
            message = "owned constructor refusal"
            raise ValueError(message)

    with pytest.raises(ValueError, match="owned constructor refusal"):
        RefusingSnapshot.capture()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(redaction.register_secret, "safe-after-refusal").result(timeout=5)
    assert redaction.RedactionSnapshot.capture().current()


def test_registry_aliases_and_raw_tuple_identity_remain_coherent():
    original_set, data = redaction._registered, redaction._registry_lock
    redaction.register_secret("Owned-Private")
    captured = redaction.RedactionSnapshot.capture()
    redaction.register_secret("Owned-Private")
    assert captured.current()
    redaction.register_secret("owned-private")
    assert not captured.current()
    assert visibility.ReadVisibility.capture().literals == ("owned-private",)
    redaction.clear_registered_secrets()
    assert redaction._registered is original_set
    assert redaction._registry_lock is visibility._registry_lock is data
    assert not original_set
