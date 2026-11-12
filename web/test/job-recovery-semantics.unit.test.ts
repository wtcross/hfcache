/** Independent model examples; no generated IR is used as a validation oracle. */
import { createHash } from "node:crypto";
import { expect, test } from "vitest";
import {
    applyJobRecoverySemantic,
    jobRecoverySemanticIds,
} from "../src/wire/job-recovery-semantics";
import { sha256Utf8 } from "../src/wire/sha256";
import { WireError } from "../src/wire/json";

const PREFIX = "hfcache.job_recovery_models.",
    SCHEDULE = "hfcache.job_schedule_models.";
const ID = "a".repeat(32),
    ATTEMPT = "b".repeat(32),
    SHA = "c".repeat(40),
    DIGEST = "d".repeat(64);
const AT = "2026-11-12T12:00:00.000000Z",
    LATER = "2026-11-12T12:00:01.000000Z",
    LAST = "2026-11-12T12:00:02.000000Z";
function work(changes: Record<string, unknown> = {}) {
    return {
        schema_version: 1,
        command: "sync",
        selected_ordinals: [0],
        ...changes,
    };
}
function item(changes: Record<string, unknown> = {}) {
    return {
        ordinal: 0,
        state: "failed",
        commit_sha: SHA,
        publication_id: null,
        attempt_id: ATTEMPT,
        source: "original_attempt",
        evidence_digest: DIGEST,
        ...changes,
    };
}
function attempt(changes: Record<string, unknown> = {}) {
    return {
        attempt_id: ATTEMPT,
        attempt_number: 1,
        execution_id: "e".repeat(32),
        epoch: 1,
        domain_run_id: "f".repeat(32),
        config_fingerprint: DIGEST,
        state: "failed",
        work: work(),
        original_result_digest: DIGEST,
        report: null,
        ...changes,
    };
}
function aggregate(changes: Record<string, unknown> = {}) {
    return {
        schema_version: 1,
        job_id: ID,
        retry_of: null,
        command: "sync",
        state: "failed",
        completed_at: AT,
        original_availability: "whole_job",
        items: [item()],
        attempts: [attempt()],
        reconciliation_digest: null,
        ...changes,
    };
}
function calendar(changes: Record<string, unknown> = {}) {
    return {
        cadence: "weekly",
        local_time: "04:20",
        weekdays: [1, 3],
        timezone: "Etc/UTC",
        gap_policy: "skip",
        fold_policy: "first",
        misfire_policy: "latest",
        ...changes,
    };
}

test.each([
    ["", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"],
    ["abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"],
    [
        "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
        "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1",
    ],
    // Python hashlib.sha256(text.encode()).hexdigest(), independently recorded in owner evidence.
    [
        "\0e\u0301é𐀀中文\r\n",
        "4cef9a94289a66d51888258f3150d49bbdebd0bcc24b0257b3d054b7f16fd138",
    ],
    [
        "a".repeat(65536),
        "bf718b6f653bebc184e1479f1935b8da974d701b893afcf49e701f3e2f9f9c5a",
    ],
    [
        "🧪".repeat(65536),
        "5ecd83e0f1a3115416eb0972bfb64ac723d7ed2cad202baa423993ecbf84df4d",
    ],
])(
    "synchronous SHA-256 matches the independent known vector %#",
    (source, digest) => {
        expect(sha256Utf8(source)).toBe(digest);
    },
);
test.each([1, 55, 56, 63, 64, 65, 127, 128, 1025])(
    "SHA-256 block boundary %s agrees with Node's independent implementation",
    (length) => {
        const source = "a".repeat(length);
        expect(sha256Utf8(source)).toBe(
            createHash("sha256").update(source, "utf8").digest("hex"),
        );
    },
);
test.each(["\ud800", "\udc00", "a".repeat(65537), "🧪".repeat(65537)])(
    "SHA-256 refuses invalid or unbounded source %#",
    (source) => {
        expect(() => sha256Utf8(source)).toThrow(WireError);
    },
);

test("all eight new hook identities are explicit and unknown identities refuse", () => {
    expect(jobRecoverySemanticIds).toHaveLength(8);
    expect(new Set(jobRecoverySemanticIds).size).toBe(8);
    expect(() => {
        applyJobRecoverySemantic("hfcache.future.allow", {});
    }).toThrow(WireError);
});
test("attempt work keeps ordered exact selected ordinals and itemless command scope", () => {
    applyJobRecoverySemantic(PREFIX + "FrozenAttemptWork.selection", work());
    applyJobRecoverySemantic(
        PREFIX + "FrozenAttemptWork.selection",
        work({ command: "plan", selected_ordinals: null }),
    );
    for (const changes of [
        { selected_ordinals: [1, 0] },
        { selected_ordinals: [0, 0] },
        { selected_ordinals: null },
        { command: "verify" },
    ])
        expect(() => {
            applyJobRecoverySemantic(
                PREFIX + "FrozenAttemptWork.selection",
                work(changes),
            );
        }).toThrow(WireError);
});
test("aggregate item evidence never invents a publication or original owner", () => {
    const hook = PREFIX + "JobAggregateItem.provenance";
    applyJobRecoverySemantic(hook, item());
    applyJobRecoverySemantic(
        hook,
        item({ source: "unresolved", attempt_id: null, evidence_digest: null }),
    );
    applyJobRecoverySemantic(
        hook,
        item({ source: "exact_publication", publication_id: "1".repeat(32) }),
    );
    for (const changes of [
        { source: "unresolved" },
        { evidence_digest: null },
        { attempt_id: null },
        { source: "exact_publication" },
        { source: "no_publication", publication_id: "1".repeat(32) },
        { source: "unresolved", evidence_digest: null },
    ])
        expect(() => {
            applyJobRecoverySemantic(hook, item(changes));
        }).toThrow(WireError);
});
test("attempt report links require an exact original digest", () => {
    applyJobRecoverySemantic(
        PREFIX + "JobAggregateAttempt.original",
        attempt(),
    );
    expect(() => {
        applyJobRecoverySemantic(
            PREFIX + "JobAggregateAttempt.original",
            attempt({
                report: "reports/run.json",
                original_result_digest: null,
            }),
        );
    }).toThrow(WireError);
});
test("expired and partial aggregates retain original evidence without a whole-job claim", () => {
    const hook = PREFIX + "JobAggregateOutcome.scope";
    applyJobRecoverySemantic(hook, aggregate());
    applyJobRecoverySemantic(
        hook,
        aggregate({ original_availability: "expired" }),
    );
    applyJobRecoverySemantic(hook, aggregate({ retry_of: "1".repeat(32) }));
    applyJobRecoverySemantic(
        hook,
        aggregate({
            state: "cancelled",
            original_availability: "partial_only",
        }),
    );
});
test.each([
    { retry_of: ID },
    {
        command: "plan",
        retry_of: "1".repeat(32),
        items: [],
        attempts: [
            attempt({
                work: work({ command: "plan", selected_ordinals: null }),
            }),
        ],
    },
    { completed_at: null },
    { items: [item({ ordinal: 1 })] },
    { attempts: [attempt({ attempt_number: 2 })] },
    { attempts: [attempt(), attempt({ attempt_number: 2 })] },
    {
        attempts: [
            attempt({
                work: work({ command: "plan", selected_ordinals: null }),
            }),
        ],
    },
    { command: "verify" },
    { attempts: [attempt({ work: work({ selected_ordinals: [1] }) })] },
    { original_availability: "not_produced" },
    { original_availability: "partial_only", attempts: [] },
    { state: "running", completed_at: null },
    {
        items: [
            item({
                source: "exact_publication",
                publication_id: "1".repeat(32),
            }),
        ],
    },
    { items: [item({ attempt_id: "1".repeat(32) })] },
    {
        original_availability: "expired",
        attempts: [attempt({ original_result_digest: null })],
    },
])("aggregate scope rejects inconsistent ownership/evidence %#", (changes) => {
    expect(() => {
        applyJobRecoverySemantic(
            PREFIX + "JobAggregateOutcome.scope",
            aggregate(changes),
        );
    }).toThrow(WireError);
});

test("calendar pure validation retains unavailable IANA keys and denies ambient aliases", () => {
    const hook = SCHEDULE + "ScheduleCalendar.calendar";
    applyJobRecoverySemantic(hook, calendar());
    applyJobRecoverySemantic(
        hook,
        calendar({ timezone: "Future/Unavailable" }),
    );
    applyJobRecoverySemantic(
        hook,
        calendar({ cadence: "daily", weekdays: [] }),
    );
    for (const changes of [
        { local_time: "04:20\n" },
        { local_time: "4:20" },
        { local_time: "24:00" },
        { weekdays: [3, 1] },
        { weekdays: [1, 1] },
        { weekdays: [] },
        { cadence: "daily" },
        ...[
            "localtime",
            "LOCALTIME",
            "PosixRules",
            "posix/Etc/UTC",
            "RIGHT/UTC",
            "Etc/UTC\0",
            "../UTC",
            "Etc//UTC",
        ].map((timezone) => ({ timezone })),
    ])
        expect(() => {
            applyJobRecoverySemantic(hook, calendar(changes));
        }).toThrow(WireError);
});
test("imported source digest binds exact Unicode, NUL and newline bytes", () => {
    const source = "\0e\u0301é𐀀中文\r\n",
        digest =
            "4cef9a94289a66d51888258f3150d49bbdebd0bcc24b0257b3d054b7f16fd138";
    applyJobRecoverySemantic(SCHEDULE + "ImportedSchedule.digest", {
        raw_source: source,
        source_digest: digest,
    });
    expect(() => {
        applyJobRecoverySemantic(SCHEDULE + "ImportedSchedule.digest", {
            raw_source: source.trimEnd(),
            source_digest: digest,
        });
    }).toThrow(WireError);
});
test("schedule scope preserves chronology and disabled tombstones", () => {
    const hook = SCHEDULE + "JobSchedule.scope",
        value = {
            created_at: AT,
            updated_at: LATER,
            consumed_through: LAST,
            definition: { enabled: false },
            imported: null,
            deleted: true,
        };
    applyJobRecoverySemantic(hook, value);
    for (const changes of [
        { definition: null },
        { updated_at: AT, created_at: LATER },
        { consumed_through: AT },
        { definition: { enabled: true } },
    ])
        expect(() => {
            applyJobRecoverySemantic(hook, { ...value, ...changes });
        }).toThrow(WireError);
});
test("firing decisions cover a strict lower and inclusive upper interval with complete admission proof", () => {
    const hook = SCHEDULE + "ScheduleDecision.scope",
        value = {
            covered_from: AT,
            due_at: LATER,
            covered_through: LAST,
            kind: "admitted",
            job_id: ID,
            intent_digest: DIGEST,
        };
    applyJobRecoverySemantic(hook, value);
    applyJobRecoverySemantic(hook, { ...value, due_at: LAST });
    applyJobRecoverySemantic(hook, {
        ...value,
        kind: "skipped",
        job_id: null,
        intent_digest: null,
    });
    for (const changes of [
        { due_at: AT },
        { covered_through: AT },
        { job_id: null },
        { intent_digest: null },
        { kind: "skipped" },
    ])
        expect(() => {
            applyJobRecoverySemantic(hook, { ...value, ...changes });
        }).toThrow(WireError);
});
